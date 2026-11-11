"""Immutable frame record – the only thing the HTTP layer reads.

Pixels are a read-only array (``writeable=False``), the record does not change
after creation and reading does not consume it: repeated downloads return the same data.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import MappingProxyType

import numpy as np

from .backend import CaptureMeta, ExposureRequest
from .modes import ModeInfo, ascom_bayer_offsets, bayer_for_roi
from .raw import Roi


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def ns_to_utc(ns: int) -> datetime:
    """Unix time in ns → UTC datetime (exact to µs, no rounding through float)."""
    return _EPOCH + timedelta(microseconds=int(ns) // 1000)


@dataclass(frozen=True, eq=False)
class FrameRecord:
    frame_id: int
    pixels: np.ndarray            # uint16, shape (height, width), read-only
    mode_id: str
    roi: Roi                      # in mode coordinates
    bit_depth: int
    max_adu: int
    black_level: int
    bayer_pattern: str            # pattern of this crop (pixel (0,0) of the image)
    sensor_bayer_pattern: str     # pattern of the whole mode
    requested_exposure_us: int
    requested_gain: float
    exposure_us: int              # actual (from metadata)
    gain: float                   # actual (from metadata)
    light: bool
    start_utc: datetime           # FrameWallClock − ExposureTime
    end_utc: datetime             # FrameWallClock
    sensor_temperature_c: float | None
    sensor_timestamp_ns: int | None
    stale_frames: int
    timings: MappingProxyType
    metadata: MappingProxyType

    @property
    def width(self) -> int:
        return self.roi.width

    @property
    def height(self) -> int:
        return self.roi.height

    @property
    def bayer_offsets(self) -> tuple[int, int]:
        """ASCOM (BayerOffsetX, BayerOffsetY) relative to RGGB for the whole sensor (independent of ROI)."""
        return ascom_bayer_offsets(self.sensor_bayer_pattern)

    @classmethod
    def build(cls, req: ExposureRequest, meta: CaptureMeta, pixels: np.ndarray, mode: ModeInfo) -> "FrameRecord":
        if pixels.shape != req.roi.shape or pixels.dtype != np.uint16:
            raise ValueError(f"pixels {pixels.shape}/{pixels.dtype} do not match ROI {req.roi}")
        pixels.flags.writeable = False
        end = ns_to_utc(meta.end_wallclock_ns)
        start = ns_to_utc(meta.end_wallclock_ns - meta.exposure_us * 1000)
        return cls(
            frame_id=req.frame_id, pixels=pixels, mode_id=mode.id, roi=req.roi,
            bit_depth=mode.bit_depth, max_adu=mode.max_adu, black_level=meta.black_level,
            bayer_pattern=bayer_for_roi(mode.bayer_pattern, req.roi.x, req.roi.y),
            sensor_bayer_pattern=mode.bayer_pattern,
            requested_exposure_us=req.exposure_us, requested_gain=req.gain,
            exposure_us=meta.exposure_us, gain=meta.gain, light=req.light,
            start_utc=start, end_utc=end, sensor_temperature_c=meta.sensor_temperature_c,
            sensor_timestamp_ns=meta.sensor_timestamp_ns, stale_frames=meta.stale_frames,
            timings=MappingProxyType(dict(meta.timings)), metadata=MappingProxyType(dict(meta.metadata)))

    def summary(self) -> dict:
        """Metadata without pixels (for JSON / diagnostics)."""
        return {
            "frame_id": self.frame_id, "mode_id": self.mode_id,
            "roi": [self.roi.x, self.roi.y, self.roi.width, self.roi.height],
            "bit_depth": self.bit_depth, "max_adu": self.max_adu, "black_level": self.black_level,
            "bayer_pattern": self.bayer_pattern, "bayer_offsets": list(self.bayer_offsets),
            "requested_exposure_us": self.requested_exposure_us, "exposure_us": self.exposure_us,
            "requested_gain": self.requested_gain, "gain": self.gain, "light": self.light,
            "start_utc": self.start_utc.isoformat(), "end_utc": self.end_utc.isoformat(),
            "sensor_temperature_c": self.sensor_temperature_c, "stale_frames": self.stale_frames,
            "timings": dict(self.timings),
        }
