"""Konfigurace serveru (TOML) a trvalé UUID zařízení.

Pořadí hledání: ``--config``, ``$RPIHQ_CONFIG``, ``/etc/rpihq-alpaca/config.toml``,
``~/.config/rpihq-alpaca/config.toml``. Chybějící soubor = výchozí hodnoty.
UUID se vygeneruje při prvním spuštění a uloží do ``uuid`` vedle konfigurace
(nebo do ``~/.config/rpihq-alpaca/``, není-li adresář zapisovatelný).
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


def load(explicit: str | None = None) -> Config:
    path = find_config(explicit)
    data = {}
    if path is not None and path.exists():
        data = tomllib.loads(path.read_text())
    srv, cam = data.get("server", {}), data.get("camera", {})
    cfg = Config(
        port=int(srv.get("port", 11111)), bind=str(srv.get("bind", "")),
        discovery=bool(srv.get("discovery", True)), name=str(srv.get("name", "RPi HQ Camera")),
        location=str(srv.get("location", "")), json_block_bytes=int(srv.get("json_block_bytes", 1 << 20)),
        backend=str(cam.get("backend", "picam2")), backend_options=dict(cam.get("options", {})),
        allow_unverified=bool(cam.get("allow_unverified", False)),
        user_limits=_limits(cam.get("limits", {})), path=path)
    cfg.unique_id = _unique_id(path)
    return cfg


def _unique_id(path: Path | None) -> str:
    dirs = ([path.parent] if path is not None else []) + [USER_DIR]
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
