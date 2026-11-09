"""Simulační backend se syntetickým nesouměrným obrazem.

Obraz je deterministický: hodnota pixelu závisí jen na (x, y) v souřadnicích
režimu, na frame_id, seed a parametrech expozice – výřez ROI je proto přesně
výřezem plného snímku a test může očekávaný obraz kdykoli spočítat znovu.

Obsah (12bit stupnice, pro 8/10 bit posunuto):
* černá úroveň režimu + šum (hash souřadnic → přibližně normální rozdělení),
* signál ∝ expozice × gain × barevný kanál (Bayer BGGR: R nejjasnější, B nejtmavší)
  × gradient (zleva doprava 0,5 → 1,5, shora dolů 1 → 1,25),
* značky v rozích různé velikosti (vlevo nahoře 64 px, vpravo nahoře 32 px,
  vlevo dole 16 px, vpravo dole nic) → odhalí převrácení i záměnu os,
* horké pixely na pevných souřadnicích.
"""
from __future__ import annotations

import os
import time

import numpy as np

from .backend import BackendError, CameraBackend, CameraInfo, CaptureMeta, ExposureRequest
from .modes import ModeInfo, load_sensor
from .raw import Roi

_CHANNEL_GAIN = {"R": 2.6, "G": 1.0, "B": 0.35}
MARKERS = (  # (roh, velikost, hodnota ve 12 bit)
    ("tl", 64, 3000), ("tr", 32, 2000), ("bl", 16, 1000))
FLUX_ADU_S = 100.0  # G kanál uprostřed, gain 1, 12 bit


def _hash32(ys: np.ndarray, xs: np.ndarray, key: int) -> np.ndarray:
    with np.errstate(over="ignore"):
        k = (ys * np.uint32(0x9E3779B1)) ^ (xs * np.uint32(0x85EBCA77)) ^ np.uint32(key & 0xFFFFFFFF)
        k ^= k >> np.uint32(16)
        k *= np.uint32(0x7FEB352D)
        k ^= k >> np.uint32(15)
        k *= np.uint32(0x846CA68B)
        k ^= k >> np.uint32(16)
    return k


def hot_pixels(mode: ModeInfo, seed: int, count: int = 16) -> list[tuple[int, int]]:
    rng = np.random.default_rng(seed)
    xs = rng.integers(80, mode.width - 80, count)
    ys = rng.integers(80, mode.height - 80, count)
    return [(int(x), int(y)) for x, y in zip(xs, ys)]


def synth_image(mode: ModeInfo, roi: Roi, exposure_us: int, gain: float, frame_id: int,
                seed: int = 477, out: np.ndarray | None = None) -> np.ndarray:
    roi.validate(mode.width, mode.height)
    ys = np.arange(roi.y, roi.y + roi.height, dtype=np.uint32)[:, None]
    xs = np.arange(roi.x, roi.x + roi.width, dtype=np.uint32)[None, :]
    k = _hash32(ys, xs, frame_id * 0xC2B2AE3D + seed)
    m8 = np.uint32(0xFF)
    n = ((k & m8) + ((k >> np.uint32(8)) & m8) + ((k >> np.uint32(16)) & m8) + (k >> np.uint32(24))).astype(np.float32)
    n -= 510.0
    n *= 1.0 / 147.8  # Irwin–Hall(4) → ~N(0, 1)

    p = mode.bayer_pattern
    table = np.array([[_CHANNEL_GAIN[p[0]], _CHANNEL_GAIN[p[1]]],
                      [_CHANNEL_GAIN[p[2]], _CHANNEL_GAIN[p[3]]]], np.float32)
    chan = table[(ys % 2).astype(np.intp), (xs % 2).astype(np.intp)]
    grad = (0.5 + xs.astype(np.float32) / mode.width) * (1.0 + 0.25 * ys.astype(np.float32) / mode.height)
    t = exposure_us / 1e6
    signal = (FLUX_ADU_S * t * gain) * chan * grad
    sigma = np.sqrt(2.25 + 0.5 * signal)
    val = signal + n * sigma
    val += 256.0

    W, H = mode.width, mode.height
    for corner, size, value in MARKERS:
        x0 = 0 if corner[1] == "l" else W - size
        y0 = 0 if corner[0] == "t" else H - size
        ix0, ix1 = max(x0, roi.x), min(x0 + size, roi.x + roi.width)
        iy0, iy1 = max(y0, roi.y), min(y0 + size, roi.y + roi.height)
        if ix0 < ix1 and iy0 < iy1:
            val[iy0 - roi.y: iy1 - roi.y, ix0 - roi.x: ix1 - roi.x] = value
    hot = min(4095.0, 256.0 + 300.0 + 400.0 * t * gain)
    for x, y in hot_pixels(mode, seed):
        if roi.x <= x < roi.x + roi.width and roi.y <= y < roi.y + roi.height:
            val[y - roi.y, x - roi.x] = hot

    if mode.bit_depth != 12:
        val *= 2.0 ** (mode.bit_depth - 12)
    np.clip(np.rint(val), 0, mode.max_adu, out=val)
    if out is None:
        out = np.empty(roi.shape, np.uint16)
    out[...] = val
    return out


class SimBackend(CameraBackend):
    name = "sim"

    def __init__(self, modes_path: str | None = None, include_probed: bool = False,
                 time_scale: float = 1.0, seed: int = 477, open_s: float = 0.1, read_s: float = 0.05,
                 temperature_c: float | None = 23.0, faults: dict | None = None):
        self.sensor = load_sensor(modes_path).filtered(include_probed)
        self.time_scale = time_scale
        self.seed = seed
        self.open_s = open_s
        self.read_s = read_s
        self.temperature_c = temperature_c
        self.faults = {k: set(v) for k, v in (faults or {}).items()}
        self.is_open = False

    def open(self) -> CameraInfo:
        time.sleep(self.open_s)
        if "open_error" in self.faults:
            raise BackendError("simulovaná chyba otevření")
        self.is_open = True
        return CameraInfo(backend=self.name, sensor=self.sensor, transform="identity",
                          versions={"sim": "1"}, has_temperature=self.temperature_c is not None,
                          temperature_c=self.temperature_c)

    def close(self) -> None:
        self.is_open = False

    def actual_exposure_us(self, mode: ModeInfo, exposure_us: int) -> int:
        """Kvantizace na dobu řádku jako u skutečného senzoru (skutečná ≤ požadovaná)."""
        line_us = 1e6 / (self._fps(mode) * mode.height)
        q = int(exposure_us // line_us * line_us)
        return max(q, int(mode.backend_limits.exposure_us.lo))

    @staticmethod
    def _fps(mode: ModeInfo) -> float:
        return 10.0 * 3040 / mode.height

    def _sleep(self, seconds: float, frame_id: int) -> None:
        end = time.monotonic() + seconds * self.time_scale
        while True:
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, 0.05))

    def expose(self, req: ExposureRequest, alloc, phase) -> CaptureMeta:
        if not self.is_open:
            raise BackendError("kamera není otevřená")
        mode = self.sensor.mode(req.mode_id)
        req.roi.validate(mode.width, mode.height)
        t0 = time.monotonic()
        actual = self.actual_exposure_us(mode, req.exposure_us)
        phase("exposing", wall_ns=time.time_ns())
        if req.frame_id in self.faults.get("error_on", ()):
            raise BackendError(f"simulovaná chyba expozice (snímek {req.frame_id})")
        if req.frame_id in self.faults.get("hang_on", ()):
            time.sleep(3600)        # zaseknutá kamera (test watchdogu workeru)
        if req.frame_id in self.faults.get("crash_on", ()):
            self._sleep(actual / 2e6, req.frame_id)
            os._exit(17)
        self._sleep(actual / 1e6, req.frame_id)
        end_ns = time.time_ns()
        t_exp = time.monotonic()
        phase("reading")
        self._sleep(self.read_s, req.frame_id)
        out = alloc(req.roi.shape)
        gain = self.sensor.gain_model.quantize(req.gain)
        synth_image(mode, req.roi, actual, gain, req.frame_id, self.seed, out=out)
        t_end = time.monotonic()
        return CaptureMeta(
            exposure_us=actual, gain=float(gain), end_wallclock_ns=end_ns,
            sensor_timestamp_ns=time.monotonic_ns(), sensor_temperature_c=self.temperature_c,
            black_level=mode.black_level, stale_frames=0,
            timings={"exposure_s": round(t_exp - t0, 4), "decode_s": round(t_end - t_exp, 4)},
            metadata={"ExposureTime": actual, "AnalogueGain": float(gain), "backend": "sim"})
