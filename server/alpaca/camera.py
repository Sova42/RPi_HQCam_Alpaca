"""ASCOM Camera V4 nad ``CameraWorker`` – logika členů nezávislá na HTTP.

Každý člen rozhraní = metoda ``get_<člen>(params)`` / ``put_<člen>(params)``
(jméno malými písmeny jako v URL). Vrací hodnotu ``Value`` nebo ``None``;
chyby zařízení jako ``AlpacaError``. ``imagearray`` vrací ``ImagePayload``,
který HTTP vrstva serializuje po blocích.

Konzervativní příznaky (Plan.md): CanStopExposure=False, CanAbortExposure=True
(ověřeno F1/F2), offset ani chlazení nepodporovány, binning jen 1×1 se SW ROI.

Gain (rozhodnutí 9. 11. 2026): režim seznamu – ``Gains`` = skutečné kroky registru
IMX477 (``modes/imx477.json`` → ``gain_steps``), ``Gain`` = index; GainMin/GainMax
→ NotImplemented. Každá položka je přesně hodnota, kterou senzor nastaví.
"""
from __future__ import annotations

import json
import queue
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from camera.frame import FrameRecord
from camera.limits import LimitError
from camera.raw import Roi
from camera.worker import BUSY, CameraWorker, InvalidOperationError, NotConnectedError, State

from .common import (ActionNotImplemented, AlpacaError, DriverError, InvalidOperation, InvalidValue,
                     NotConnected, NotImplementedAlpaca, Params)

INTERFACE_VERSION = 4
SENSOR_TYPE_RGGB = 2

# ASCOM CameraStates
CAM_IDLE, CAM_WAITING, CAM_EXPOSING, CAM_READING, CAM_DOWNLOAD, CAM_ERROR = range(6)
_STATE_MAP = {State.IDLE: CAM_IDLE, State.PREPARING: CAM_WAITING, State.EXPOSING: CAM_EXPOSING,
              State.READING: CAM_READING, State.ERROR: CAM_ERROR}

# členy, které fungují i bez připojení
_STATIC = {"description", "driverinfo", "driverversion", "interfaceversion", "name", "supportedactions",
           "connected", "connecting", "connect", "disconnect", "action"}

# Typovaná rozšíření (Action) – jen tato jména, parametry JSON s povolenými klíči.
SUPPORTED_ACTIONS = ("rpi.get_capabilities", "rpi.get_sensor_modes", "rpi.get_last_frame_metadata",
                     "rpi.get_diagnostics", "rpi.get_time", "rpi.set_time", "rpi.clear_time",
                     "rpi.apply_profile")


@dataclass(frozen=True)
class ImagePayload:
    frame: FrameRecord


def fits_time(dt: datetime) -> str:
    """FITS / ASCOM formát UTC: yyyy-mm-ddThh:mm:ss.fff (bez zóny)."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}"


class AscomCamera:
    def __init__(self, worker: CameraWorker, *, name: str = "RPi HQ Camera", description: str | None = None,
                 driver_version: str = "0.3.0", unique_id: str = "", timesync=None):
        from server.timesync import TimeSync
        self.worker = worker
        self.timesync = timesync or TimeSync()
        self.name = name
        self.description = description or "Raspberry Pi HQ Camera (IMX477), RAW Bayer 12 bit, Alpaca Camera V4"
        self.driver_version = driver_version
        self.unique_id = unique_id
        self._lock = threading.RLock()
        self._mode_index = 0
        self._start_x = 0
        self._start_y = 0
        self._num_x: int | None = None   # None = celý režim (doplní se po připojení)
        self._num_y: int | None = None
        self._gain_index = 0
        self._last_duration_s: float | None = None
        self.overlay_path = None          # web.toml (nastaví app.build)
        self.request_restart = None       # callable(důvod) – nastaví app.main
        self.restart_requested = None
        # Connect/Disconnect (asynchronní, Platform 7) se provádějí v jednom vlákně v pořadí
        # příchodu – opakované a střídané volání tak nikdy neběží souběžně.
        self._life_q: queue.Queue = queue.Queue()
        self._life_pending = 0
        self._life_thread = threading.Thread(target=self._life_loop, name="ascom-lifecycle", daemon=True)
        self._life_thread.start()

    def _life_loop(self):
        while True:
            op = self._life_q.get()
            try:
                if op == "connect":
                    self.worker.connect(wait=True, timeout=120)
                else:
                    self.worker.disconnect()
            except Exception as e:  # noqa: BLE001 – stav a chyba jsou ve snapshotu workeru
                import logging
                logging.getLogger("rpihq.alpaca").warning("%s selhalo: %s", op, e)
            finally:
                with self._lock:
                    self._life_pending -= 1

    def _life_submit(self, op: str) -> None:
        with self._lock:
            self._life_pending += 1
        self._life_q.put(op)

    def _life_busy(self) -> bool:
        with self._lock:
            return self._life_pending > 0

    # -------------------------------------------------- pomocné

    def dispatch(self, method: str, member: str, params: Params):
        fn = getattr(self, f"{method.lower()}_{member}", None)
        if fn is None:
            return None, False
        if member not in _STATIC and not self.worker.snapshot().connected:
            raise NotConnected()
        try:
            return fn(params), True
        except NotConnectedError as e:
            raise NotConnected(str(e)) from None
        except InvalidOperationError as e:
            raise InvalidOperation(str(e)) from None
        except LimitError as e:
            raise InvalidValue(str(e)) from None

    def members(self) -> set[str]:
        return {n.split("_", 1)[1] for n in dir(self) if n.startswith(("get_", "put_"))}

    def _snap(self):
        return self.worker.snapshot()

    def _modes(self):
        """Režimy pro ReadoutModes: výchozí (plný) režim jako index 0, ostatní v pořadí deskriptoru."""
        info = self._snap().info
        if info is None:
            raise NotConnected()
        modes = info.sensor.modes
        default = info.sensor.default_mode_id
        return tuple(sorted(modes, key=lambda m: m.id != default))

    def _mode(self):
        return self._modes()[self._mode_index]

    def _limits(self):
        return self.worker.limits(self._mode().id).effective

    # -------------------------------------------------- společné členy zařízení

    def get_description(self, p):
        return self.description

    def get_driverinfo(self, p):
        return "rpihq-alpaca – ASCOM Alpaca server pro RPi HQ kameru (Picamera2/libcamera)"

    def get_driverversion(self, p):
        return self.driver_version

    def get_interfaceversion(self, p):
        return INTERFACE_VERSION

    def get_name(self, p):
        return self.name

    def get_supportedactions(self, p):
        return list(SUPPORTED_ACTIONS)

    def put_action(self, p):
        """ASCOM Action: jméno bez ohledu na velikost písmen, Parameters = JSON objekt (nebo prázdné)."""
        name = p.str("Action").strip().lower()
        if name not in SUPPORTED_ACTIONS:
            raise ActionNotImplemented(p.str("Action"))
        raw = (p.raw("Parameters") or "").strip()
        try:
            args = json.loads(raw) if raw else {}
        except ValueError:
            raise InvalidValue(f"Parameters není JSON: {raw[:80]!r}") from None
        if not isinstance(args, dict):
            raise InvalidValue("Parameters musí být JSON objekt")
        allowed = {"rpi.set_time": {"offset_s", "rtt_s", "source"},
                   "rpi.apply_profile": {"profile"}}.get(name, set())
        extra = set(args) - allowed
        if extra:
            raise InvalidValue(f"{name}: nepovolené parametry {sorted(extra)}")
        result = getattr(self, "_action_" + name.split(".", 1)[1])(args)
        return json.dumps(result, ensure_ascii=False, default=str)

    def _need_info(self):
        info = self._snap().info
        if info is None:
            raise NotConnected("údaje o kameře jsou k dispozici po prvním připojení")
        return info

    def _action_get_capabilities(self, args):
        info = self._need_info()
        mode = self._mode()
        lim = self._limits()
        return {"backend": info.backend, "sensor": info.sensor.sensor, "transform": info.transform,
                "mode": mode.id, "bayer_pattern": mode.bayer_pattern, "bin_factor": mode.bin_factor,
                "max_adu": mode.max_adu, "black_level": mode.black_level,
                "exposure_us": [lim.exposure_us.lo, lim.exposure_us.hi],
                "gains": [round(g, 6) for g in self._gains()], "has_temperature": info.has_temperature,
                "can_abort": True, "image_transfer": ["imagebytes", "json"], "versions": info.versions}

    def _action_get_sensor_modes(self, args):
        self._need_info()
        return [{"readout_mode": i, "id": m.id, "width": m.width, "height": m.height, "bit_depth": m.bit_depth,
                 "readout": m.readout, "bin_factor": m.bin_factor, "sensor_crop": list(m.sensor_crop),
                 "bayer_pattern": m.bayer_pattern, "status": m.status,
                 "exposure_us_backend": [m.backend_limits.exposure_us.lo, m.backend_limits.exposure_us.hi],
                 "exposure_us_verified": None if m.verified_limits is None else
                 [m.verified_limits.exposure_us.lo, m.verified_limits.exposure_us.hi]}
                for i, m in enumerate(self._modes())]   # index = ASCOM ReadoutMode

    def _action_get_last_frame_metadata(self, args):
        f = self._snap().last_frame
        if f is None:
            raise InvalidOperation("zatím nebyla pořízena žádná expozice")
        d = f.summary()
        d["start_utc_corrected"] = self.timesync.correct(f.start_utc).isoformat()
        d["metadata"] = dict(f.metadata)
        return d

    def _action_get_diagnostics(self, args):
        from server import diagnostics
        return diagnostics.collect(self.worker, self.timesync)

    def _action_get_time(self, args):
        return self.timesync.status()

    def _action_set_time(self, args):
        try:
            self.timesync.set_offset(float(args["offset_s"]), float(args.get("rtt_s", 0.0)),
                                     "action " + str(args.get("source", ""))[:40])
        except (KeyError, TypeError, ValueError) as e:
            raise InvalidValue(f"rpi.set_time: {e}") from None
        return self.timesync.status()

    def _action_apply_profile(self, args):
        """Uloží profil do web.toml a restartuje server (jen pod systemd – jinak by jen skončil)."""
        from server import config as config_mod
        from server import sdnotify
        from server import settings as settings_mod
        prof = str(args.get("profile", ""))
        if prof not in ["auto", *config_mod.profile_names()]:
            raise InvalidValue(f"neznámý profil {prof!r}")
        if self.overlay_path is None or self.request_restart is None:
            raise InvalidOperation("změna profilu není v tomto spuštění k dispozici")
        if not sdnotify.under_systemd():
            raise InvalidOperation("restart je možný jen ve službě systemd (rpihq-alpaca.service)")
        if self._snap().state in BUSY:
            raise InvalidOperation("nelze během expozice")
        ov = settings_mod.read_overlay(self.overlay_path)
        ov.setdefault("server", {})["profile"] = prof
        settings_mod.write_overlay(self.overlay_path, ov)
        self.request_restart(f"profil {prof}")
        return {"profile": prof, "restart": True}

    def _action_clear_time(self, args):
        self.timesync.clear_offset()
        return self.timesync.status()

    def put_commandblind(self, p):
        raise NotImplementedAlpaca("CommandBlind")

    def put_commandbool(self, p):
        raise NotImplementedAlpaca("CommandBool")

    def put_commandstring(self, p):
        raise NotImplementedAlpaca("CommandString")

    def get_connected(self, p):
        return self._snap().connected

    def put_connected(self, p):
        if p.bool("Connected"):
            self._connect_sync()
        else:
            self._disconnect_sync()

    def get_connecting(self, p):
        return self._snap().state == State.CONNECTING or self._life_busy()

    def put_connect(self, p):
        self._life_submit("connect")

    def put_disconnect(self, p):
        self._life_submit("disconnect")

    def _wait_life_idle(self, timeout=150):
        deadline = time.monotonic() + timeout
        while self._life_busy():
            if time.monotonic() > deadline:
                raise DriverError("připojení / odpojení nedoběhlo včas")
            time.sleep(0.01)

    def _connect_sync(self):
        self._wait_life_idle()
        try:
            self.worker.connect(wait=True, timeout=120)
        except (NotConnectedError, TimeoutError) as e:
            raise DriverError(f"připojení selhalo: {e}") from None
        with self._lock:
            if self._mode_index >= len(self._modes()):
                self._mode_index = 0

    def _disconnect_sync(self):
        self._wait_life_idle()
        self.worker.disconnect()

    def get_devicestate(self, p):
        s = self._snap()
        items = [("CameraState", self._camera_state(s)), ("ImageReady", s.image_ready)]
        t = s.temperature_c
        if t is not None:
            items.append(("CCDTemperature", t))
        pc = self._percent(s)
        if pc is not None:
            items.append(("PercentCompleted", pc))
        items.append(("TimeStamp", self.timesync.now_utc().strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3]))
        return [{"Name": n, "Value": v} for n, v in items]

    # -------------------------------------------------- geometrie a senzor

    def get_bayeroffsetx(self, p):
        return self._bayer()[0]

    def get_bayeroffsety(self, p):
        return self._bayer()[1]

    def _bayer(self):
        from camera.modes import ascom_bayer_offsets
        return ascom_bayer_offsets(self._mode().bayer_pattern)

    def get_sensortype(self, p):
        return SENSOR_TYPE_RGGB

    def get_sensorname(self, p):
        return self._snap().info.sensor.sensor.upper()

    def get_cameraxsize(self, p):
        return self._mode().width

    def get_cameraysize(self, p):
        return self._mode().height

    def get_pixelsizex(self, p):
        # binned režim senzoru: efektivní pixel = binning × fyzický pixel (2028×1520 → 3,1 µm)
        return round(self._snap().info.sensor.pixel_size_um[0] * self._mode().bin_factor, 6)

    def get_pixelsizey(self, p):
        return round(self._snap().info.sensor.pixel_size_um[1] * self._mode().bin_factor, 6)

    def get_maxadu(self, p):
        return self._mode().max_adu

    def get_binx(self, p):
        return 1

    def get_biny(self, p):
        return 1

    def put_binx(self, p):
        self._set_bin(p.int("BinX"))

    def put_biny(self, p):
        self._set_bin(p.int("BinY"))

    def _set_bin(self, v):
        if v != 1:
            raise InvalidValue(f"binning {v} není podporován (jen 1)")

    def get_maxbinx(self, p):
        return 1

    def get_maxbiny(self, p):
        return 1

    def get_canasymmetricbin(self, p):
        return False

    def get_startx(self, p):
        return self._start_x

    def get_starty(self, p):
        return self._start_y

    def put_startx(self, p):
        self._start_x = p.int("StartX")

    def put_starty(self, p):
        self._start_y = p.int("StartY")

    def get_numx(self, p):
        return self._mode().width if self._num_x is None else self._num_x

    def get_numy(self, p):
        return self._mode().height if self._num_y is None else self._num_y

    def put_numx(self, p):
        self._num_x = p.int("NumX")

    def put_numy(self, p):
        self._num_y = p.int("NumY")

    def get_readoutmode(self, p):
        return self._mode_index

    def put_readoutmode(self, p):
        i = p.int("ReadoutMode")
        modes = self._modes()
        if not 0 <= i < len(modes):
            raise InvalidValue(f"ReadoutMode {i} mimo 0–{len(modes) - 1}")
        if self._snap().state in BUSY:
            raise InvalidOperation("nelze měnit režim během expozice")
        with self._lock:
            if i != self._mode_index:
                self._mode_index = i
                self._start_x = self._start_y = 0
                self._num_x = self._num_y = None

    def get_readoutmodes(self, p):
        return [f"{m.width}x{m.height} RAW{m.bit_depth}" + (f" (bin {m.bin_factor}x{m.bin_factor})"
                                                          if m.bin_factor > 1 else "") for m in self._modes()]

    def get_canfastreadout(self, p):
        return False

    def get_fastreadout(self, p):
        raise NotImplementedAlpaca("FastReadout")

    def put_fastreadout(self, p):
        raise NotImplementedAlpaca("FastReadout")

    # -------------------------------------------------- expozice

    def get_exposuremin(self, p):
        return self._limits().exposure_us.lo / 1e6

    def get_exposuremax(self, p):
        return self._limits().exposure_us.hi / 1e6

    def get_exposureresolution(self, p):
        return 1e-6

    def get_canabortexposure(self, p):
        return True

    def get_canstopexposure(self, p):
        return False

    def get_canpulseguide(self, p):
        return False

    def get_ispulseguiding(self, p):
        raise NotImplementedAlpaca("IsPulseGuiding")

    def put_pulseguide(self, p):
        raise NotImplementedAlpaca("PulseGuide")

    def get_hasshutter(self, p):
        return False

    def put_startexposure(self, p):
        duration = p.float("Duration")
        light = p.bool("Light")
        mode = self._mode()
        lim = self._limits()
        if duration < 0:
            raise InvalidValue(f"Duration {duration} je záporná")
        exposure_us = int(round(duration * 1e6))
        if not lim.exposure_us.contains(exposure_us):
            raise InvalidValue(f"Duration {duration} s mimo {lim.exposure_us.lo / 1e6}–{lim.exposure_us.hi / 1e6} s")
        nx = mode.width if self._num_x is None else self._num_x
        ny = mode.height if self._num_y is None else self._num_y
        sx, sy = self._start_x, self._start_y
        if nx < 1 or ny < 1 or sx < 0 or sy < 0 or sx + nx > mode.width or sy + ny > mode.height:
            raise InvalidValue(f"subframe StartX={sx} StartY={sy} NumX={nx} NumY={ny} "
                               f"přesahuje {mode.width}×{mode.height}")
        if self._snap().state in BUSY:
            raise InvalidOperation("expozice už probíhá")
        gains = self._gains()
        if not 0 <= self._gain_index < len(gains):
            raise InvalidValue(f"Gain {self._gain_index} mimo 0–{len(gains) - 1}")
        self.worker.start_exposure(exposure_us, gains[self._gain_index], mode_id=mode.id,
                                   roi=Roi(sx, sy, nx, ny), light=light)
        self._last_duration_s = duration

    def put_abortexposure(self, p):
        self.worker.abort_exposure()

    def put_stopexposure(self, p):
        raise NotImplementedAlpaca("StopExposure")

    def _camera_state(self, s):
        return _STATE_MAP.get(s.state, CAM_ERROR)

    def get_camerastate(self, p):
        return self._camera_state(self._snap())

    def _percent(self, s):
        if s.state in BUSY:
            return s.percent_completed
        if s.state == State.IDLE:
            return 100 if s.image_ready else 0
        return None

    def get_percentcompleted(self, p):
        s = self._snap()
        pc = self._percent(s)
        if pc is None:
            raise InvalidOperation(f"PercentCompleted není k dispozici (stav {s.state.value})")
        return pc

    def get_imageready(self, p):
        s = self._snap()
        if s.state == State.ERROR:
            raise DriverError(f"expozice selhala: {s.error}")
        return s.image_ready

    def _frame(self) -> FrameRecord:
        s = self._snap()
        if not s.image_ready or s.last_frame is None:
            raise InvalidOperation("žádný snímek není připraven")
        return s.last_frame

    def get_imagearray(self, p):
        return ImagePayload(self._frame())

    def get_imagearrayvariant(self, p):
        return ImagePayload(self._frame())

    def _last(self) -> FrameRecord:
        f = self._snap().last_frame
        if f is None:
            raise InvalidOperation("zatím nebyla pořízena žádná expozice")
        return f

    def get_lastexposureduration(self, p):
        return self._last().exposure_us / 1e6

    def get_lastexposurestarttime(self, p):
        # korekce času z klienta, pokud systém nemá NTP (server/timesync.py)
        return fits_time(self.timesync.correct(self._last().start_utc))

    def get_subexposureduration(self, p):
        raise NotImplementedAlpaca("SubExposureDuration")

    def put_subexposureduration(self, p):
        raise NotImplementedAlpaca("SubExposureDuration")

    # -------------------------------------------------- gain / offset

    def _gains(self) -> tuple[float, ...]:
        g = self._limits().gain
        return self._snap().info.sensor.gain_steps(g.lo, g.hi)

    def get_gain(self, p):
        return self._gain_index

    def put_gain(self, p):
        v = p.int("Gain")
        n = len(self._gains())
        if not 0 <= v < n:
            raise InvalidValue(f"Gain {v} mimo index 0–{n - 1} (viz Gains)")
        self._gain_index = v

    def get_gainmin(self, p):
        raise NotImplementedAlpaca("GainMin (gain je v režimu seznamu Gains)")

    def get_gainmax(self, p):
        raise NotImplementedAlpaca("GainMax (gain je v režimu seznamu Gains)")

    def get_gains(self, p):
        return [f"{g:.2f}x" for g in self._gains()]

    def get_offset(self, p):
        raise NotImplementedAlpaca("Offset")

    def put_offset(self, p):
        raise NotImplementedAlpaca("Offset")

    def get_offsetmin(self, p):
        raise NotImplementedAlpaca("OffsetMin")

    def get_offsetmax(self, p):
        raise NotImplementedAlpaca("OffsetMax")

    def get_offsets(self, p):
        raise NotImplementedAlpaca("Offsets")

    # -------------------------------------------------- teplota a chlazení

    def get_ccdtemperature(self, p):
        s = self._snap()
        if not s.info.has_temperature:
            raise NotImplementedAlpaca("CCDTemperature")
        t = s.temperature_c
        if t is None:
            raise InvalidOperation("teplota senzoru zatím není známa")
        return t

    def get_cansetccdtemperature(self, p):
        return False

    def get_setccdtemperature(self, p):
        raise NotImplementedAlpaca("SetCCDTemperature")

    def put_setccdtemperature(self, p):
        raise NotImplementedAlpaca("SetCCDTemperature")

    def get_cangetcoolerpower(self, p):
        return False

    def get_cooleron(self, p):
        raise NotImplementedAlpaca("CoolerOn")

    def put_cooleron(self, p):
        raise NotImplementedAlpaca("CoolerOn")

    def get_coolerpower(self, p):
        raise NotImplementedAlpaca("CoolerPower")

    def get_heatsinktemperature(self, p):
        raise NotImplementedAlpaca("HeatSinkTemperature")

    def get_electronsperadu(self, p):
        raise NotImplementedAlpaca("ElectronsPerADU (neměřeno)")

    def get_fullwellcapacity(self, p):
        raise NotImplementedAlpaca("FullWellCapacity (neměřeno)")


__all__ = ["AscomCamera", "ImagePayload", "fits_time", "AlpacaError"]
