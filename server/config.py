"""Server configuration (TOML) and the persistent device UUID.

Search order: ``--config``, ``$RPIHQ_CONFIG``, ``/etc/rpihq-alpaca/config.toml``,
``~/.config/rpihq-alpaca/config.toml``. Missing file = default values.
The UUID is generated on first start and stored in ``uuid`` next to the configuration
(or in ``~/.config/rpihq-alpaca/`` if the directory is not writable).
"""
from __future__ import annotations

import os
import tomllib
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from camera.limits import LimitSet, Range

CANDIDATES = (Path("/etc/rpihq-alpaca/config.toml"), Path.home() / ".config/rpihq-alpaca/config.toml")
USER_DIR = Path.home() / ".config/rpihq-alpaca"
# systemd service: StateDirectory → RPIHQ_STATE_DIR=/var/lib/rpihq-alpaca (uuid, web.toml)
STATE_ENV = "RPIHQ_STATE_DIR"
PROFILES_DIR = Path(__file__).resolve().parent.parent / "profiles"


@dataclass
class Config:
    port: int = 11111
    bind: str = ""
    discovery: bool = True
    backend: str = "picam2"              # picam2 | sim
    backend_options: dict = field(default_factory=dict)
    allow_unverified: bool = False
    name: str = "RPi HQ Camera"
    location: str = ""
    user_limits: dict = field(default_factory=dict)   # mode_id → LimitSet
    json_block_bytes: int = 1 << 20
    release_previous_on_start: bool = False
    start_method: str = "spawn"
    keep_open: bool = False
    profile: str = ""
    profile_description: str = ""
    board_model: str = ""
    max_exposure_s: float = 0.0          # user limit from the web (0 = verified mode limit)
    password_hash: str = ""              # [setup] password ve web.toml
    overlay_path: Path | None = None     # web.toml
    unique_id: str = ""
    path: Path | None = None


def _limits(d: dict) -> dict:
    out = {}
    for mode_id, v in d.items():
        out[mode_id] = LimitSet(Range(int(v["exposure_us"][0]), int(v["exposure_us"][1])),
                                Range(float(v["gain"][0]), float(v["gain"][1])))
    return out


def find_config(explicit: str | None) -> Path | None:
    if explicit:
        return Path(explicit)
    env = os.environ.get("RPIHQ_CONFIG")
    if env:
        return Path(env)
    for c in CANDIDATES:
        if c.exists():
            return c
    return None


def board_model() -> str:
    try:
        return Path("/proc/device-tree/model").read_bytes().rstrip(b"\x00").decode(errors="replace")
    except OSError:
        return ""


def load_profile(name: str) -> dict:
    p = PROFILES_DIR / f"{name}.toml"
    if not p.exists():
        raise ValueError(f"unknown profile {name!r} (available: "
                         f"{', '.join(sorted(x.stem for x in PROFILES_DIR.glob('*.toml')))})")
    return tomllib.loads(p.read_text())


def detect_profile(model: str) -> str:
    """Profile by board model (match field in profiles/*.toml); unknown board → pi4."""
    best, best_len = "pi4", 0
    for p in sorted(PROFILES_DIR.glob("*.toml")):
        for m in tomllib.loads(p.read_text()).get("profile", {}).get("match", []):
            if m in model and len(m) > best_len:      # longest match ("Zero 2" before "Zero")
                best, best_len = p.stem, len(m)
    return best


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load(explicit: str | None = None, profile: str | None = None) -> Config:
    """Configuration = board profile (defaults) overridden by the configuration file."""
    path = find_config(explicit)
    user = {}
    if path is not None and path.exists():
        user = tomllib.loads(path.read_text())
    overlay_path = overlay_path_for(path)
    if overlay_path.exists():
        user = _merge(user, tomllib.loads(overlay_path.read_text()))   # changes from the web take precedence
    model = board_model()
    name = profile or user.get("server", {}).get("profile", "auto")
    if name == "auto":
        name = detect_profile(model)
    prof = load_profile(name)
    data = _merge({k: v for k, v in prof.items() if k != "profile"}, user)
    srv, cam, wrk = data.get("server", {}), data.get("camera", {}), data.get("worker", {})
    cfg = Config(
        port=int(srv.get("port", 11111)), bind=str(srv.get("bind", "")),
        discovery=bool(srv.get("discovery", True)), name=str(srv.get("name", "RPi HQ Camera")),
        location=str(srv.get("location", "")), json_block_bytes=int(srv.get("json_block_bytes", 1 << 20)),
        backend=str(cam.get("backend", "picam2")), backend_options=dict(cam.get("options", {})),
        allow_unverified=bool(cam.get("allow_unverified", False)),
        user_limits=_limits(cam.get("limits", {})),
        release_previous_on_start=bool(wrk.get("release_previous_on_start", False)),
        start_method=str(wrk.get("start_method", "spawn")),
        keep_open=bool(wrk.get("keep_open", False)),
        profile=name, profile_description=str(prof.get("profile", {}).get("description", "")),
        board_model=model, path=path, overlay_path=overlay_path,
        max_exposure_s=float(cam.get("max_exposure_s", 0.0)),
        password_hash=str(data.get("setup", {}).get("password", "")))
    if "preview_size" in cfg.backend_options:
        cfg.backend_options["preview_size"] = tuple(cfg.backend_options["preview_size"])
    cfg.unique_id = _unique_id(path)
    return cfg


def overlay_path_for(path: Path | None) -> Path:
    """web.toml: $RPIHQ_STATE_DIR, else next to the configuration (if writable), else ~/.config/rpihq-alpaca."""
    if os.environ.get(STATE_ENV):
        return Path(os.environ[STATE_ENV]) / "web.toml"
    if path is not None and os.access(path.parent, os.W_OK):
        return path.parent / "web.toml"
    return USER_DIR / "web.toml"


def profile_names() -> list[str]:
    return sorted(p.stem for p in PROFILES_DIR.glob("*.toml"))


def _unique_id(path: Path | None) -> str:
    dirs = ([Path(os.environ[STATE_ENV])] if os.environ.get(STATE_ENV) else []) + \
        ([path.parent] if path is not None else []) + [USER_DIR]
    for d in dirs:
        f = d / "uuid"
        if f.exists():
            v = f.read_text().strip()
            if v:
                return v
    new = str(uuid.uuid4())
    for d in dirs:
        try:
            d.mkdir(parents=True, exist_ok=True)
            (d / "uuid").write_text(new + "\n")
            return new
        except OSError:
            continue
    return new
