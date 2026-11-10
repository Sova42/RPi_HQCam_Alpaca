"""Webové nastavení: heslo (PBKDF2), uložení změn do ``web.toml``, ovládání WiFi profilů.

* Heslo: ``[setup] password = "pbkdf2_sha256$<iter>$<salt hex>$<hash hex>"`` v ``web.toml``
  (nastavení: ``python -m server.app --set-password-stdin`` – heslo na stdin, neinteraktivně).
  Bez hesla je nastavení jen pro čtení; s heslem vyžadují změny (i korekce času) HTTP Basic.
* Změny z webu jdou do ``web.toml`` vedle konfigurace (nebo ``~/.config/rpihq-alpaca/``);
  ``config.load`` ho načte jako poslední vrstvu (profil → config.toml → web.toml).
* WiFi: jen existující profily NetworkManageru (``nmcli con up/down <jméno>``) – žádné
  libovolné příkazy. Vyžaduje oprávnění NM (pravidlo polkit z ``system/install-f5.sh``).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import subprocess
from pathlib import Path

PBKDF2_ITER = 200_000
EDITABLE = {  # klíč formuláře → (sekce, klíč, typ, popis, vyžaduje restart)
    "name": ("server", "name", str, "Jméno zařízení", True),
    "location": ("server", "location", str, "Umístění", True),
    "profile": ("server", "profile", str, "Profil desky (auto / pi4 / zero2 / zero)", True),
    "discovery": ("server", "discovery", bool, "Alpaca discovery (UDP 32227)", True),
    "max_exposure_s": ("camera", "max_exposure_s", float, "Uživatelský limit expozice [s] (0 = ověřený)", True),
}


def hash_password(password: str, salt: bytes | None = None, iterations: int = PBKDF2_ITER) -> str:
    salt = salt or os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, it, salt, dk = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        calc = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(it))
        return hmac.compare_digest(calc.hex(), dk)
    except (ValueError, TypeError):
        return False


def check_basic_auth(header: str | None, stored: str | None) -> bool:
    """True = povoleno. Bez nastaveného hesla nic nepovolí (volající rozhodne, co je jen pro čtení)."""
    if not stored or not header or not header.lower().startswith("basic "):
        return False
    try:
        user, _, pw = base64.b64decode(header[6:].strip()).decode("utf-8").partition(":")
    except (ValueError, UnicodeDecodeError):
        return False
    return verify_password(pw, stored)


# ------------------------------------------------------------------ web.toml

def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    s = str(v).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{s}"'


def write_overlay(path: Path, data: dict) -> None:
    """Jednoduchý zápis TOML (dvě úrovně: sekce → hodnoty) – atomicky přes dočasný soubor."""
    lines = ["# rpihq-alpaca – změny z webového nastavení (/setup); přepisuje config.toml", ""]
    for sec, vals in data.items():
        lines.append(f"[{sec}]")
        for k, v in vals.items():
            lines.append(f"{k} = {_toml_value(v)}")
        lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines))
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def read_overlay(path: Path) -> dict:
    import tomllib
    if path.exists():
        return tomllib.loads(path.read_text())
    return {}


def apply_form(overlay: dict, form: dict, profiles: list[str]) -> tuple[dict, list[str]]:
    """Validuje a aplikuje formulář na overlay; vrací (nový overlay, seznam chyb)."""
    out = {s: dict(v) for s, v in overlay.items()}
    errors = []
    for key, (sec, k, typ, _, _) in EDITABLE.items():
        if key not in form:
            if typ is bool and "_submitted" in form:
                out.setdefault(sec, {})[k] = False   # nezaškrtnutý checkbox
            continue
        raw = str(form[key]).strip()
        try:
            if typ is bool:
                val = raw.lower() in ("1", "true", "on", "yes")
            elif typ is float:
                val = float(raw.replace(",", "."))
                if not 0 <= val <= 3600:
                    raise ValueError("mimo 0–3600 s")
            else:
                val = raw
                if len(val) > 80 or any(ord(c) < 32 for c in val):
                    raise ValueError("příliš dlouhé nebo řídicí znaky")
                if key == "profile" and val not in ["auto", *profiles]:
                    raise ValueError(f"neznámý profil (auto, {', '.join(profiles)})")
        except ValueError as e:
            errors.append(f"{key}: {e}")
            continue
        out.setdefault(sec, {})[k] = val
    return out, errors


def set_password(path: Path, password: str) -> None:
    if len(password) < 8:
        raise ValueError("heslo musí mít aspoň 8 znaků")
    ov = read_overlay(path)
    ov.setdefault("setup", {})["password"] = hash_password(password)
    write_overlay(path, ov)


_overlay_seen: dict[str, int] = {}


def refresh_password(cfg) -> None:
    """Heslo nastavené za běhu (``--set-password-stdin``) platí hned – bez restartu služby.

    ``web.toml`` se znovu čte jen při změně času úpravy; nečitelný soubor nechá stávající stav."""
    path = getattr(cfg, "overlay_path", None)
    if path is None:
        return
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return
    if _overlay_seen.get(str(path)) == mtime:
        return
    try:
        pw = str(read_overlay(path).get("setup", {}).get("password", ""))
    except (OSError, ValueError):
        return
    _overlay_seen[str(path)] = mtime
    if pw:
        cfg.password_hash = pw


# ------------------------------------------------------------------ WiFi (NetworkManager)

_NAME_OK = re.compile(r"^[\w .\-()]{1,64}$")


def _nmcli(args, timeout=30):
    try:
        r = subprocess.run(["nmcli", *args], capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def wifi_profiles() -> list[dict]:
    rc, out = _nmcli(["-t", "-f", "NAME,TYPE,DEVICE,ACTIVE", "con", "show"], timeout=5)
    res = []
    if rc == 0:
        for line in out.splitlines():
            parts = line.replace("\\:", "\x00").split(":")
            if len(parts) >= 4 and parts[1] == "802-11-wireless":
                res.append({"name": parts[0].replace("\x00", ":"), "active": parts[3] == "yes"})
    return res


def wifi_action(action: str, name: str) -> tuple[bool, str]:
    """``up`` / ``down`` pro existující WiFi profil (allowlist = aktuální profily NM)."""
    if action not in ("up", "down"):
        return False, "neplatná akce"
    names = {p["name"] for p in wifi_profiles()}
    if name not in names or not _NAME_OK.match(name):
        return False, f"neznámý WiFi profil {name!r}"
    rc, out = _nmcli(["con", action, name])
    return rc == 0, out[-300:]
