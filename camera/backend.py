"""Rozhraní kamerového backendu a datové typy předávané mezi procesy.

Backend běží vždy uvnitř kamerového procesu (``camera.worker``) a je jediným
vlastníkem kamery. Jedna expozice = jedno blokující volání ``expose``.
Abort se neřeší uvnitř backendu: worker kamerový proces ukončí a otevře znovu
(F1: ``Picamera2.stop()`` běžící expozici nepřeruší), backend proto nesmí
spoléhat na úklid při ukončení.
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
    frame_id: int          # přiděluje worker, monotónně roste
    mode_id: str
    exposure_us: int
    gain: float
    roi: Roi
    light: bool = True     # ASCOM StartExposure(Light) – jen se zaznamená


@dataclass(frozen=True)
class CaptureMeta:
    """Výsledek expozice z backendu (bez pixelů – ty jsou v poli z ``alloc``)."""
    exposure_us: int                 # skutečná expozice z metadat
    gain: float                      # skutečný AnalogueGain z metadat
    end_wallclock_ns: int            # FrameWallClock = konec expozice (F1)
    sensor_timestamp_ns: int | None
    sensor_temperature_c: float | None
    black_level: int
    stale_frames: int = 0            # kolik snímků bylo zahozeno kontrolou metadat
    timings: dict = field(default_factory=dict)   # režie jednotlivých kroků [s]
    metadata: dict = field(default_factory=dict)  # vybraná surová metadata (jen jednoduché typy)


@dataclass(frozen=True)
class CameraInfo:
    backend: str
    sensor: SensorDescription
    transform: str            # orientace ("identity")
    versions: dict
    has_temperature: bool
    temperature_c: float | None = None   # teplota senzoru při otevření (před první expozicí)


Alloc = Callable[[tuple[int, int]], np.ndarray]
Phase = Callable[..., None]


class BackendError(RuntimeError):
    pass


class StaleFrameError(BackendError):
    """Žádný z přijatých snímků neodpovídal požadavku (expozice / gain)."""


class CameraBackend(ABC):
    name = "abstract"

    @abstractmethod
    def open(self) -> CameraInfo:
        """Otevře kameru; vrací popis senzoru a dostupných režimů."""

    @abstractmethod
    def close(self) -> None:
        """Uvolní kameru (musí být bezpečné volat opakovaně)."""

    @abstractmethod
    def expose(self, req: ExposureRequest, alloc: Alloc, phase: Phase) -> CaptureMeta:
        """Provede expozici. Pixely ROI zapíše do ``alloc(roi.shape)`` (uint16).

        ``phase("exposing", wall_ns=...)`` těsně před začátkem expozice,
        ``phase("reading")`` po příchodu snímku, před dekódováním.
        """


def fresh_tolerance_us(exposure_us: int) -> float:
    """Tolerance kontroly čerstvosti: max(60 µs, 1 %) – F1 odchylky do 0,63 %."""
    return max(60.0, 0.01 * exposure_us)


def is_fresh(req: ExposureRequest, exposure_us: float, gain: float, expected_gain: float | None = None) -> bool:
    """Odpovídá snímek požadavku? ``expected_gain`` = kvantovaný gain (GainModel), jinak požadovaný.

    Gain se kvantuje registrem senzoru (IMX477 až −1,5 % pod 16×, víc nad 16×), proto se
    porovnává s předpovězenou kvantovanou hodnotou a tolerance je malá (0,1 %).
    """
    g = req.gain if expected_gain is None else expected_gain
    return (abs(exposure_us - req.exposure_us) <= fresh_tolerance_us(req.exposure_us)
            and abs(gain - g) <= max(1e-3, 1e-3 * g))


@dataclass(frozen=True)
class BackendSpec:
    """Picklovatelný popis backendu pro vytvoření v kamerovém procesu."""
    target: str                      # "modul:Třída"
    kwargs: dict = field(default_factory=dict)

    def create(self) -> CameraBackend:
        mod, _, cls = self.target.partition(":")
        return getattr(importlib.import_module(mod), cls)(**self.kwargs)


SIM = "camera.sim:SimBackend"
PICAMERA2 = "camera.picam2:Picamera2Backend"
