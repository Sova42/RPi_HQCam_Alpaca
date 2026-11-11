"""Camera backend interface and data types passed between processes.

The backend always runs inside the camera process (``camera.worker``) and is the
sole owner of the camera. One exposure = one blocking ``expose`` call.
Abort is not handled inside the backend: the worker terminates the camera process
and opens it again (F1: ``Picamera2.stop()`` does not interrupt a running exposure),
so the backend must not rely on cleanup at termination.
"""
from __future__ import annotations

import importlib
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from .modes import SensorDescription
from .raw import Roi


@dataclass(frozen=True)
class ExposureRequest:
    frame_id: int          # assigned by the worker, monotonically increasing
    mode_id: str
    exposure_us: int
    gain: float
    roi: Roi
    light: bool = True     # ASCOM StartExposure(Light) – only recorded


@dataclass(frozen=True)
class CaptureMeta:
    """Exposure result from the backend (without pixels – those are in the array from ``alloc``)."""
    exposure_us: int                 # actual exposure from metadata
    gain: float                      # actual AnalogueGain from metadata
    end_wallclock_ns: int            # FrameWallClock = end of exposure (F1)
    sensor_timestamp_ns: int | None
    sensor_temperature_c: float | None
    black_level: int
    stale_frames: int = 0            # how many frames were discarded by the metadata check
    timings: dict = field(default_factory=dict)   # overhead of individual steps [s]
    metadata: dict = field(default_factory=dict)  # selected raw metadata (simple types only)


@dataclass(frozen=True)
class CameraInfo:
    backend: str
    sensor: SensorDescription
    transform: str            # orientation ("identity")
    versions: dict
    has_temperature: bool
    temperature_c: float | None = None   # sensor temperature at open (before the first exposure)


Alloc = Callable[[tuple[int, int]], np.ndarray]
Phase = Callable[..., None]


class BackendError(RuntimeError):
    pass


class StaleFrameError(BackendError):
    """None of the received frames matched the request (exposure / gain)."""


class CameraBackend(ABC):
    name = "abstract"

    @abstractmethod
    def open(self) -> CameraInfo:
        """Open the camera; returns a description of the sensor and available modes."""

    @abstractmethod
    def close(self) -> None:
        """Release the camera (must be safe to call repeatedly)."""

    @abstractmethod
    def expose(self, req: ExposureRequest, alloc: Alloc, phase: Phase) -> CaptureMeta:
        """Perform an exposure. Writes the ROI pixels into ``alloc(roi.shape)`` (uint16).

        ``phase("exposing", wall_ns=...)`` right before the exposure starts,
        ``phase("reading")`` after the frame arrives, before decoding.
        """


def fresh_tolerance_us(exposure_us: int) -> float:
    """Freshness check tolerance: max(60 µs, 1 %) – F1 deviations up to 0.63 %."""
    return max(60.0, 0.01 * exposure_us)


def is_fresh(req: ExposureRequest, exposure_us: float, gain: float, expected_gain: float | None = None) -> bool:
    """Does the frame match the request? ``expected_gain`` = quantized gain (GainModel), else the requested one.

    Gain is quantized by the sensor register (IMX477 up to −1.5 % below 16×, more above 16×), so it is
    compared with the predicted quantized value and the tolerance is small (0.1 %).
    """
    g = req.gain if expected_gain is None else expected_gain
    return (abs(exposure_us - req.exposure_us) <= fresh_tolerance_us(req.exposure_us)
            and abs(gain - g) <= max(1e-3, 1e-3 * g))


@dataclass(frozen=True)
class BackendSpec:
    """Picklable backend description for creation inside the camera process."""
    target: str                      # "module:Class"
    kwargs: dict = field(default_factory=dict)

    def create(self) -> CameraBackend:
        mod, _, cls = self.target.partition(":")
        return getattr(importlib.import_module(mod), cls)(**self.kwargs)


SIM = "camera.sim:SimBackend"
PICAMERA2 = "camera.picam2:Picamera2Backend"
