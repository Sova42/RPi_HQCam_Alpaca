"""Backend nad Picamera2 / libcamera (IMX477).

Postup jedné expozice (ověřený v F1):
1. ``configure`` se všemi ovládacími prvky už v konfiguraci (AE/AWB vypnuto,
   ExposureTime, AnalogueGain, FrameDurationLimits = expozice),
2. ``start`` → senzor začíná první snímek s požadovanými parametry (řízený start),
3. ``capture_request`` a kontrola metadat (ExposureTime ±max(60 µs, 1 %), gain);
   neodpovídající snímek se zahodí (pojistka, v F1 se nestalo),
4. dekódování RAW přímo z mapovaného bufferu do cílového pole (jedna kopie),
5. ``stop`` (po přijetí snímku je rychlý; během expozice by blokoval do jejího konce).

Orientace identity → BGGR (F1), RAW bez posunu bitů.
"""
from __future__ import annotations

import os
import time

os.environ.setdefault("LIBCAMERA_LOG_LEVELS", "*:WARN")

from .backend import (BackendError, CameraBackend, CameraInfo, CaptureMeta, ExposureRequest,  # noqa: E402
                      StaleFrameError, is_fresh)
from .modes import load_sensor  # noqa: E402
from .raw import Roi, decode_into  # noqa: E402

_SIMPLE = (int, float, str, bool)


class Picamera2Backend(CameraBackend):
    name = "picamera2"

    def __init__(self, modes_path: str | None = None, include_probed: bool = False, packed: bool = False,
                 buffer_count: int = 2, max_frames: int = 3, camera_num: int = 0,
                 preview_size: tuple[int, int] = (640, 480)):
        self.sensor_all = load_sensor(modes_path)
        self.include_probed = include_probed
        self.packed = packed
        self.buffer_count = buffer_count
        self.max_frames = max_frames
        self.camera_num = camera_num
        self.preview_size = tuple(preview_size)
        self.cam = None
        self.sensor = None

    def open(self) -> CameraInfo:
        from picamera2 import Picamera2
        import libcamera

        self.cam = Picamera2(self.camera_num)
        props = self.cam.camera_properties
        model = props.get("Model", "")
        if self.sensor_all.sensor not in model:
            raise BackendError(f"kamera {model!r} neodpovídá deskriptoru {self.sensor_all.sensor!r}")
        available = {(m["size"][0], m["size"][1], m["bit_depth"]) for m in self.cam.sensor_modes}
        sensor = self.sensor_all.filtered(self.include_probed)
        modes = tuple(m for m in sensor.modes if (m.width, m.height, m.bit_depth) in available)
        if not modes:
            raise BackendError("žádný z popsaných režimů kamera nenabízí")
        self.sensor = type(sensor)(sensor.sensor, sensor.pixel_size_um, sensor.rotation, modes,
                                   sensor.default_mode_id, sensor.source)
        import picamera2
        versions = {"picamera2": getattr(picamera2, "__version__", None) or _pkg_version("picamera2"),
                    "libcamera": getattr(libcamera, "__version__", None) or _dpkg_version("libcamera0.*"),
                    "model": model}
        return CameraInfo(backend=self.name, sensor=self.sensor, transform="identity",
                          versions=versions, has_temperature=True, temperature_c=self._warmup())

    def _warmup(self) -> float | None:
        """Zahřívací snímek 1 ms po otevření kamery – povinný.

        F3: úplně první snímek po otevření (před prvním ``configure``) má gain oříznutý
        na 16,0 (výchozí limity libcamera); po prvním configure platí plný rozsah do 22,26.
        Zároveň dává SensorTemperature pro ASCOM CCDTemperature před první expozicí.
        """
        mode = self.sensor.mode(self.sensor.default_mode_id) if any(
            m.id == self.sensor.default_mode_id for m in self.sensor.modes) else self.sensor.modes[0]
        req = ExposureRequest(0, mode.id, max(1000, int(mode.backend_limits.exposure_us.lo)), 1.0,
                              Roi.full(mode.width, mode.height))
        try:
            self.cam.configure(self._config(mode, req))
            self.cam.start()
            try:
                md = self.cam.capture_metadata()
            finally:
                self.cam.stop()
            t = md.get("SensorTemperature")
            return None if t is None else float(t)
        except Exception:
            return None

    def close(self) -> None:
        cam, self.cam = self.cam, None
        if cam is not None:
            try:
                cam.stop()
            except Exception:
                pass
            cam.close()

    def _config(self, mode, req):
        from libcamera import Transform
        bits = mode.bit_depth
        fmt = f"SRGGB{bits}" + ("_CSI2P" if self.packed and bits != 8 else "")
        e = int(req.exposure_us)
        return self.cam.create_still_configuration(
            main={"size": self.preview_size},
            raw={"format": fmt, "size": (mode.width, mode.height)},
            sensor={"output_size": (mode.width, mode.height), "bit_depth": bits},
            buffer_count=self.buffer_count,
            transform=Transform(),
            controls={"AeEnable": False, "AwbEnable": False, "ExposureTime": e,
                      "AnalogueGain": float(req.gain), "FrameDurationLimits": (e, e)})

    def expose(self, req: ExposureRequest, alloc, phase) -> CaptureMeta:
        from picamera2 import MappedArray

        if self.cam is None:
            raise BackendError("kamera není otevřená")
        mode = self.sensor.mode(req.mode_id)
        req.roi.validate(mode.width, mode.height)
        t0 = time.monotonic()
        self.cam.configure(self._config(mode, req))
        sc = self.cam.stream_map["raw"].configuration
        stride = sc.stride
        packed = "CSI2P" in str(sc.pixel_format)
        t_cfg = time.monotonic()
        phase("exposing", wall_ns=time.time_ns())
        self.cam.start()
        stale = 0
        last_md = {}
        try:
            for _ in range(self.max_frames):
                request = self.cam.capture_request()
                try:
                    md = request.get_metadata()
                    if not is_fresh(req, md.get("ExposureTime", -1), md.get("AnalogueGain", -1),
                                    self.sensor.gain_model.quantize(req.gain)):
                        last_md = md
                        stale += 1
                        continue
                    t_arr = time.monotonic()
                    phase("reading")
                    out = alloc(req.roi.shape)
                    with MappedArray(request, "raw", reshape=False, write=False) as m:
                        decode_into(out, m.array, width=mode.width, height=mode.height, stride=stride,
                                    bits=mode.bit_depth, packed=packed, roi=req.roi)
                    t_dec = time.monotonic()
                    break
                finally:
                    request.release()
            else:
                raise StaleFrameError(
                    f"{self.max_frames} snímků neodpovídalo požadavku {req.exposure_us} µs / gain {req.gain} "
                    f"(očekáván {self.sensor.gain_model.quantize(req.gain):.4f}); poslední: "
                    f"{last_md.get('ExposureTime')} µs / gain {last_md.get('AnalogueGain')}")
        finally:
            self.cam.stop()
        t_stop = time.monotonic()
        black = mode.black_level
        sbl = md.get("SensorBlackLevels")
        if sbl:
            black = int(round(sbl[0] / 2 ** (16 - mode.bit_depth)))
        wall = md.get("FrameWallClock") or time.time_ns()
        temp = md.get("SensorTemperature")
        return CaptureMeta(
            exposure_us=int(md["ExposureTime"]), gain=float(md["AnalogueGain"]),
            end_wallclock_ns=int(wall), sensor_timestamp_ns=md.get("SensorTimestamp"),
            sensor_temperature_c=None if temp is None else float(temp), black_level=black,
            stale_frames=stale,
            timings={"configure_s": round(t_cfg - t0, 4), "start_to_frame_s": round(t_arr - t_cfg, 4),
                     "decode_s": round(t_dec - t_arr, 4), "stop_s": round(t_stop - t_dec, 4),
                     "stride": stride, "packed": packed},
            metadata={k: v for k, v in md.items() if isinstance(v, _SIMPLE)})


def _pkg_version(name: str):
    try:
        from importlib.metadata import version
        return version(name)
    except Exception:
        return None


def _dpkg_version(pattern: str):
    """Verze balíčku z dpkg (libcamera nemá __version__ v Python modulu)."""
    import subprocess
    try:
        out = subprocess.run(["dpkg-query", "-W", "-f=${Package} ${Version}\\n", pattern],
                             capture_output=True, text=True, timeout=5).stdout.split()
        return out[1] if len(out) >= 2 else None
    except Exception:
        return None
