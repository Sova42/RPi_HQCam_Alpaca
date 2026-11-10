"""Deskriptory režimů senzoru (z ``modes/imx477.json``, F1) a Bayerova fáze.

Všechny souřadnice jsou v pixelech režimu (po binningu senzoru), počátek vlevo
nahoře, řádek = y, sloupec = x. Vzor Bayer je zapsán jako čtyři písmena v pořadí
(0,0) (0,1) (1,0) (1,1), tj. ``BGGR`` = modrá v (x=0, y=0), červená v (x=1, y=1).
"""
from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass, field
from pathlib import Path

from .limits import LimitSet, Range

DEFAULT_MODES_PATH = Path(__file__).resolve().parent.parent / "modes" / "imx477.json"

BAYER_PATTERNS = ("RGGB", "GRBG", "GBRG", "BGGR")


def bayer_for_roi(pattern: str, x: int, y: int) -> str:
    """Vzor Bayer výřezu začínajícího na (x, y) v souřadnicích režimu."""
    if pattern not in BAYER_PATTERNS:
        raise ValueError(f"neznámý vzor Bayer {pattern!r}")
    grid = [[pattern[0], pattern[1]], [pattern[2], pattern[3]]]
    return "".join(grid[(y + dy) % 2][(x + dx) % 2] for dy in (0, 1) for dx in (0, 1))


def ascom_bayer_offsets(pattern: str) -> tuple[int, int]:
    """(BayerOffsetX, BayerOffsetY) pro ASCOM ``SensorType=RGGB``: poloha červeného pixelu."""
    i = pattern.index("R")
    return i % 2, i // 2


@dataclass(frozen=True)
class RawFormat:
    format: str          # např. SBGGR12 / SBGGR12_CSI2P
    stride: int          # bajtů na řádek včetně paddingu
    frame_size: int
    packed: bool


@dataclass(frozen=True)
class ModeInfo:
    id: str
    width: int
    height: int
    bit_depth: int
    max_adu: int
    black_level: int
    readout: str
    sensor_crop: tuple[int, int, int, int]
    bayer_pattern: str            # vzor celého snímku při výchozí orientaci (identity)
    status: str                   # probed | verified
    backend_limits: LimitSet      # limity, které hlásí libcamera / režim
    verified_limits: LimitSet | None   # rozsah doložený měřením (F1); None = neověřeno
    formats: dict = field(default_factory=dict, compare=False, hash=False)

    @property
    def bin_factor(self) -> int:
        """Binning senzoru (readout „2x2 bin…“ → 2), jinak 1."""
        r = self.readout.lower()
        return 2 if "2x2 bin" in r else 1

    @property
    def verified(self) -> bool:
        return self.status == "verified" and self.verified_limits is not None

    def raw_format(self, packed: bool) -> RawFormat:
        return self.formats["packed" if packed else "unpacked"]


@dataclass(frozen=True)
class GainModel:
    """Kvantizace analogového gainu registrem senzoru (IMX477: code = int(1024 − 1024/g))."""
    base: int = 0              # 0 = bez kvantizace
    max_code: int = 0

    def quantize(self, gain: float) -> float:
        if not self.base:
            return float(gain)
        code = min(int(self.base - self.base / gain + 1e-6), self.max_code)
        return self.base / (self.base - max(code, 0))

    def request_value(self, gain: float) -> float:
        """Hodnota AnalogueGain posílaná senzoru: střed kroku registru místo jeho dolní hrany.

        Přesná hodnota kroku (např. 1024/586 = 1,7474) leží na hraně; ovladač senzoru počítá
        kód ve float32 a hranu zaokrouhlí o krok níž (1,7445) → snímek by neodpovídal požadavku.
        Střed kroku dá vždy stejný kód jako ``quantize``. Poslední krok se posouvá jen nepatrně (strop rozsahu)."""
        if not self.base:
            return float(gain)
        code = max(min(int(self.base - self.base / gain + 1e-6), self.max_code), 0)
        if code >= self.max_code:
            return self.base / (self.base - code) * (1 + 1e-5)
        return self.base / (self.base - (code + 0.5))


@dataclass(frozen=True)
class SensorDescription:
    sensor: str
    pixel_size_um: tuple[float, float]
    rotation: int
    modes: tuple[ModeInfo, ...]
    default_mode_id: str
    source: str
    gain_model: GainModel = GainModel()
    gain_targets: tuple[float, ...] = ()

    def gain_steps(self, lo: float, hi: float) -> tuple[float, ...]:
        """Skutečné (kvantované) hodnoty gainu pro ASCOM ``Gains`` v rozsahu lo–hi, bez duplicit."""
        out = []
        for t in self.gain_targets or (1.0,):
            g = self.gain_model.quantize(t)
            if lo - 1e-9 <= g <= hi + 1e-9 and (not out or abs(g - out[-1]) > 1e-9):
                out.append(g)
        return tuple(out)

    def mode(self, mode_id: str) -> ModeInfo:
        for m in self.modes:
            if m.id == mode_id:
                return m
        raise KeyError(mode_id)

    def filtered(self, include_probed: bool) -> "SensorDescription":
        modes = tuple(m for m in self.modes if include_probed or m.verified)
        return dataclasses.replace(self, modes=modes)


def load_sensor(path: str | Path | None = None) -> SensorDescription:
    data = json.loads(Path(path or DEFAULT_MODES_PATH).read_text())
    black12 = int(data["black_level_12bit"])
    gain = data["controls"]["AnalogueGain"]
    gain_range = Range(float(gain[0]), float(gain[1]))
    modes = []
    for m in data["modes"]:
        bits = int(m["bit_depth"])
        lo, hi = m["exposure_limits_us"]
        backend = LimitSet(Range(int(lo), int(hi)), gain_range)
        ver = m.get("verified_limits")
        verified = None
        if ver:
            verified = LimitSet(Range(int(ver["exposure_us"][0]), int(ver["exposure_us"][1])),
                                Range(float(ver["gain"][0]), float(ver["gain"][1])))
        fmts = {k: RawFormat(v["format"], int(v["stride"]), int(v["frame_size"]), k == "packed")
                for k, v in m["formats"].items()}
        modes.append(ModeInfo(
            id=m["id"], width=int(m["width"]), height=int(m["height"]), bit_depth=bits,
            max_adu=int(m["max_adu"]), black_level=black12 >> (12 - bits), readout=m["readout"],
            sensor_crop=tuple(m["sensor_crop"]), bayer_pattern=m["bayer_identity_transform"],
            status=m["status"], backend_limits=backend, verified_limits=verified, formats=fmts))
    props = data["camera_properties"]
    cell = props.get("UnitCellSize", [1550, 1550])
    default = data.get("default_mode", "4056x3040_12bit")
    gm = data.get("gain_model") or {}
    gain_model = GainModel(int(gm["base"]), int(gm["max_code"])) if gm.get("type") == "code_reciprocal" else GainModel()
    return SensorDescription(
        sensor=data["sensor"], pixel_size_um=(cell[0] / 1000.0, cell[1] / 1000.0),
        rotation=int(props.get("Rotation", 0)), modes=tuple(modes), default_mode_id=default,
        source=str(path or DEFAULT_MODES_PATH), gain_model=gain_model,
        gain_targets=tuple(float(t) for t in (data.get("gain_steps") or {}).get("targets", ())))
