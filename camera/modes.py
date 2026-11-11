"""Sensor mode descriptors (from ``modes/imx477.json``, F1) and the Bayer phase.

All coordinates are in mode pixels (after sensor binning), origin at the top
left, row = y, column = x. The Bayer pattern is written as four letters in the order
(0,0) (0,1) (1,0) (1,1), i.e. ``BGGR`` = blue at (x=0, y=0), red at (x=1, y=1).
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
    """Bayer pattern of a crop starting at (x, y) in mode coordinates."""
    if pattern not in BAYER_PATTERNS:
        raise ValueError(f"unknown Bayer pattern {pattern!r}")
    grid = [[pattern[0], pattern[1]], [pattern[2], pattern[3]]]
    return "".join(grid[(y + dy) % 2][(x + dx) % 2] for dy in (0, 1) for dx in (0, 1))


def ascom_bayer_offsets(pattern: str) -> tuple[int, int]:
    """(BayerOffsetX, BayerOffsetY) for ASCOM ``SensorType=RGGB``: position of the red pixel."""
    i = pattern.index("R")
    return i % 2, i // 2


@dataclass(frozen=True)
class RawFormat:
    format: str          # e.g. SBGGR12 / SBGGR12_CSI2P
    stride: int          # bytes per row including padding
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
    bayer_pattern: str            # pattern of the whole frame in the default orientation (identity)
    status: str                   # probed | verified
    backend_limits: LimitSet      # limits reported by libcamera / the mode
    verified_limits: LimitSet | None   # range backed by measurement (F1); None = unverified
    formats: dict = field(default_factory=dict, compare=False, hash=False)

    @property
    def bin_factor(self) -> int:
        """Sensor binning (readout "2x2 bin…" → 2), otherwise 1."""
        r = self.readout.lower()
        return 2 if "2x2 bin" in r else 1

    @property
    def verified(self) -> bool:
        return self.status == "verified" and self.verified_limits is not None

    def raw_format(self, packed: bool) -> RawFormat:
        return self.formats["packed" if packed else "unpacked"]


@dataclass(frozen=True)
class GainModel:
    """Analogue gain quantization by the sensor register (IMX477: code = int(1024 − 1024/g))."""
    base: int = 0              # 0 = no quantization
    max_code: int = 0

    def quantize(self, gain: float) -> float:
        if not self.base:
            return float(gain)
        code = min(int(self.base - self.base / gain + 1e-6), self.max_code)
        return self.base / (self.base - max(code, 0))

    def request_value(self, gain: float) -> float:
        """AnalogueGain value sent to the sensor: the middle of the register step instead of its lower edge.

        The exact step value (e.g. 1024/586 = 1.7474) lies on the edge; the sensor driver computes
        the code in float32 and rounds the edge one step lower (1.7445) → the frame would not match the request.
        The middle of the step always gives the same code as ``quantize``. The last step is shifted only slightly (range ceiling)."""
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
        """Actual (quantized) gain values for ASCOM ``Gains`` in the range lo–hi, without duplicates."""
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
