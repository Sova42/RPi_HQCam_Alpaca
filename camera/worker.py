"""CameraWorker – jediný vlastník kamery, kamera běží v samostatném procesu.

Rodičovský proces (server) drží ``CameraWorker``: stavový automat, frontu
příkazů a poslední ``FrameRecord``. Kamerový proces drží backend a provádí
expozice. Komunikace: ``multiprocessing.Pipe`` pro příkazy a události, pixely
přes soubor v ``/dev/shm`` (tmpfs): kamerový proces do něj dekóduje RAW přímo,
rodič ho namapuje jen pro čtení a hned smaže – paměť se uvolní, až zanikne
poslední odkaz na snímek, a po pádu nezůstane nic viset.

Stavy::

    DISCONNECTED → CONNECTING → IDLE → PREPARING → EXPOSING → READING → IDLE (+ImageReady)
                                  ↑__________ abort / chyba (ERROR) ____________|

Abort = SIGKILL kamerového procesu a nové otevření (F1: 64 ms + ~2 s). Po
abortu je stav ihned IDLE; ``start_exposure`` během znovuotevírání se přijme
a odešle, jakmile je kamera připravena (stav PREPARING).

HTTP vlákna volají jen veřejné metody; ``snapshot()`` vrací neměnný obraz stavu.
"""
from __future__ import annotations

import enum
import glob
import logging
import multiprocessing as mp
import multiprocessing.connection as mpc
import os
import secrets
import signal
import tempfile
import threading
import time
from dataclasses import dataclass, replace

import numpy as np

from .backend import PICAMERA2, BackendSpec, CameraInfo, ExposureRequest
from .frame import FrameRecord
from .limits import LimitLayers, LimitSet
from .raw import Roi

log = logging.getLogger("rpihq.camera")


class State(enum.Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    IDLE = "idle"
    PREPARING = "preparing"
    EXPOSING = "exposing"
    READING = "reading"
    ERROR = "error"


BUSY = (State.PREPARING, State.EXPOSING, State.READING)


class NotConnectedError(RuntimeError):
    """ASCOM NotConnected (0x407)."""


class InvalidOperationError(RuntimeError):
    """ASCOM InvalidOperation (0x40B)."""


@dataclass(frozen=True)
class Snapshot:
    state: State
    image_ready: bool
    last_frame: FrameRecord | None
    current_frame_id: int | None        # snímek, který se právě pořizuje
    current_request: ExposureRequest | None
    exposure_started_wall_ns: int | None
    exposure_started_monotonic: float | None
    error: str | None
    info: CameraInfo | None
    restarting: bool
    frames_completed: int
    restarts: int

    @property
    def temperature_c(self) -> float | None:
        """Teplota senzoru z posledního snímku, jinak z otevření kamery."""
        if self.last_frame is not None and self.last_frame.sensor_temperature_c is not None:
            return self.last_frame.sensor_temperature_c
        return self.info.temperature_c if self.info is not None else None

    @property
    def connected(self) -> bool:
        return self.state not in (State.DISCONNECTED, State.CONNECTING)

    @property
    def percent_completed(self) -> int | None:
        if self.state == State.PREPARING:
            return 0
        if self.state == State.READING:
            return 100
        if self.state != State.EXPOSING or self.exposure_started_monotonic is None:
            return None
        dt = time.monotonic() - self.exposure_started_monotonic
        return max(0, min(99, int(100 * dt * 1e6 / max(1, self.current_request.exposure_us))))


def shm_dir() -> str:
    return "/dev/shm" if os.path.isdir("/dev/shm") else tempfile.gettempdir()


def _shm_path(directory: str, prefix: str, frame_id: int) -> str:
    return os.path.join(directory, f"{prefix}-{frame_id}.raw")


def _cleanup_stale_shm(directory: str) -> int:
    """Smaže soubory snímků po procesech, které už neběží."""
    n = 0
    for p in glob.glob(os.path.join(directory, "rpihq-*-*-*.raw")):
        try:
            pid = int(os.path.basename(p).split("-")[1])
        except (IndexError, ValueError):
            continue
        try:
            os.kill(pid, 0)
            alive = True
        except ProcessLookupError:
            alive = False
        except PermissionError:
            alive = True
        if not alive:
            try:
                os.unlink(p)
                n += 1
            except FileNotFoundError:
                pass
    return n


# ---------------------------------------------------------------- kamerový proces

def _set_pdeathsig() -> None:
    """Při smrti rodiče kamerový proces skončí (nesmí držet kameru)."""
    try:
        import ctypes
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
    except Exception:
        pass


def _child_main(conn, spec: BackendSpec, directory: str, prefix: str, parent_pid: int) -> None:
    _set_pdeathsig()
    if parent_pid is not None and os.getppid() != parent_pid:
        os._exit(1)  # rodič zemřel dřív, než se nastavil PDEATHSIG
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        backend = spec.create()
        info = backend.open()
    except Exception as e:  # noqa: BLE001 – vše se hlásí rodiči
        conn.send(("error", None, type(e).__name__, str(e)))
        return
    conn.send(("ready", info))
    try:
        while True:
            try:
                cmd = conn.recv()
            except (EOFError, OSError):
                break
            if cmd[0] == "close":
                break
            if cmd[0] != "expose":
                conn.send(("error", None, "ValueError", f"neznámý příkaz {cmd[0]!r}"))
                continue
            req: ExposureRequest = cmd[1]
            path = _shm_path(directory, prefix, req.frame_id)
            holder = {}

            def alloc(shape):
                mm = np.memmap(path, dtype=np.uint16, mode="w+", shape=tuple(shape))
                holder["mm"] = mm
                return mm

            def phase(name, **kw):
                conn.send(("phase", req.frame_id, name, kw))

            try:
                meta = backend.expose(req, alloc, phase)
                mm = holder.pop("mm", None)
                if mm is None:
                    raise RuntimeError("backend nezapsal pixely")
                shape = tuple(mm.shape)
                mm.flush()
                del mm
                conn.send(("frame", req.frame_id, meta, path, shape))
            except Exception as e:  # noqa: BLE001
                holder.clear()
                try:
                    os.unlink(path)
                except FileNotFoundError:
                    pass
                conn.send(("error", req.frame_id, type(e).__name__, str(e)))
    finally:
        try:
            backend.close()
        finally:
            try:
                conn.send(("closed",))
            except (BrokenPipeError, OSError):
                pass


# ---------------------------------------------------------------- rodič

class CameraWorker:
    def __init__(self, spec: BackendSpec, *, user_limits: dict[str, LimitSet] | None = None,
                 allow_unverified: bool = False, mp_context: str = "spawn",
                 ready_timeout: float = 60.0, max_crash_restarts: int = 3,
                 release_previous_on_start: bool = False, exposure_grace_s: float = 60.0,
                 keep_open: bool = False):
        self.spec = spec
        # pomalé desky (Zero W, otevření kamery ~6 s): kamerový proces zůstává po odpojení klienta
        # otevřený v záloze (senzor nestreamuje), takže další připojení je okamžité – klienti
        # s krátkým limitem připojení (SharpCap) jinak hlásí timeout. Úplné zavření: shutdown().
        self.keep_open = keep_open
        # watchdog expozice: když snímek nedorazí do expozice + grace, kamerový proces se zabije
        # a otevře znovu (zaseknutá libcamera) – expozice skončí chybou, ne věčným čekáním
        self.exposure_grace_s = exposure_grace_s
        # úsporné profily (Zero): předchozí snímek se uvolní hned při StartExposure – ASCOM ho po
        # StartExposure stejně nevydá (ImageReady=False), šetří to jeden plný snímek v RAM
        self.release_previous_on_start = release_previous_on_start
        self.user_limits = dict(user_limits or {})
        self.allow_unverified = allow_unverified
        self.ctx = mp.get_context(mp_context)
        if mp_context == "forkserver":
            # Pomalé desky (Zero W): import numpy + picamera2 trvá ~5 s z ~9 s připojení. Forkserver
            # si moduly načte jednou předem a kamerový proces vznikne forkem (připojení ~3 s).
            # Chybějící modul (simulátor bez picamera2) forkserver tiše přeskočí.
            preload = ["numpy", spec.target.split(":")[0]]
            if spec.target == PICAMERA2:
                preload += ["picamera2", "libcamera"]
            self.ctx.set_forkserver_preload(preload)
            from multiprocessing import forkserver
            forkserver.ensure_running()
        self.ready_timeout = ready_timeout
        self.max_crash_restarts = max_crash_restarts
        self.dir = shm_dir()
        self.prefix = f"rpihq-{os.getpid()}-{secrets.token_hex(3)}"

        self._cv = threading.Condition()
        self._state = State.DISCONNECTED     # stav kamerového procesu (i v záloze)
        self._attached = False               # klient je připojen (connect … disconnect)
        self._image_ready = False
        self._last: FrameRecord | None = None
        self._error: str | None = None
        self._info: CameraInfo | None = None
        self._current: ExposureRequest | None = None
        self._sent = False
        self._exp_wall_ns: int | None = None
        self._exp_mono: float | None = None
        self._next_id = 1
        self._frames = 0
        self._restarts = 0
        self._crashes = 0

        self._proc = None
        self._conn = None
        self._child_ready = False
        self._spawn_at: float | None = None
        self._killed = set()          # procesy ukončené záměrně (abort)
        self._closing = False
        self._need_spawn = False
        self._thread: threading.Thread | None = None
        self._gen = 0
        self._life = threading.Lock()
        self._wake_r, self._wake_w = mp.Pipe(duplex=False)

    # -------------------------------------------------- veřejné API

    def connect(self, wait: bool = True, timeout: float | None = None) -> None:
        self._open(attach=True)
        if wait:
            with self._cv:
                self._wait_connected(timeout)

    def prewarm(self) -> None:
        """Otevře kameru do zálohy bez připojení klienta (jen s ``keep_open``)."""
        if self.keep_open:
            self._open(attach=False)

    def _open(self, attach: bool) -> None:
        with self._life:   # connect/disconnect se nesmí překrývat
            old = self._thread
            if old is not None and old.is_alive() and self._closing:
                old.join(15)   # dobíhající odpojení – jinak by běžely dva supervisory
            with self._cv:
                if self._state == State.DISCONNECTED:
                    _cleanup_stale_shm(self.dir)
                    self._state = State.CONNECTING
                    self._last = None          # nová relace: LastExposure* do 1. expozice chybou
                    self._image_ready = False
                    self._error = None
                    self._closing = False
                    self._crashes = 0
                    self._need_spawn = True
                    self._gen += 1
                    self._thread = threading.Thread(target=self._run, args=(self._gen,),
                                                    name="camera-supervisor", daemon=True)
                    self._thread.start()
                elif attach and not self._attached:
                    # převzetí procesu ze zálohy: nová relace bez čekání na otevření kamery
                    self._last = None
                    self._image_ready = False
                    self._crashes = 0
                    if self._state != State.CONNECTING:
                        self._error = None
                if attach:
                    self._attached = True
                self._cv.notify_all()

    def _wait_connected(self, timeout):
        deadline = None if timeout is None else time.monotonic() + timeout
        while self._state == State.CONNECTING:
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                raise TimeoutError("připojení kamery nedoběhlo včas")
            self._cv.wait(left)
        if self._state == State.DISCONNECTED:
            self._attached = False
            raise NotConnectedError(self._error or "kameru se nepodařilo otevřít")

    def disconnect(self, timeout: float = 10.0) -> None:
        """Odpojí klienta; s ``keep_open`` zůstane kamerový proces otevřený v záloze."""
        with self._life:
            if self.keep_open:
                self._detach()
            else:
                self._disconnect(timeout)

    def shutdown(self, timeout: float = 10.0) -> None:
        """Odpojí klienta a vždy ukončí kamerový proces (konec serveru)."""
        with self._life:
            self._disconnect(timeout)

    def _detach(self) -> None:
        with self._cv:
            if not self._attached:
                return
            self.abort_exposure()        # běžící expozice: zabití procesu, supervisor otevře nový
            self._attached = False
            self._current = None
            self._image_ready = False
            self._last = None            # uvolní snímek v RAM
            if self._state == State.ERROR:
                self._state = State.IDLE
            self._cv.notify_all()

    def _disconnect(self, timeout: float) -> None:
        with self._cv:
            self._attached = False
            if self._state == State.DISCONNECTED and self._thread is None:
                return
            self._closing = True
            proc, conn, busy = self._proc, self._conn, self._state in BUSY
            self._current = None
            self._image_ready = False
            if proc is not None:
                if busy or not self._child_ready:
                    self._killed.add(proc.pid)
                    proc.kill()
                else:
                    try:
                        conn.send(("close",))
                    except (BrokenPipeError, OSError):
                        proc.kill()
            self._wake()
            thread = self._thread
        if thread is not None:
            thread.join(timeout)
            if thread.is_alive():
                with self._cv:
                    if self._proc is not None:
                        self._proc.kill()
                    self._wake()
                thread.join(5)
        with self._cv:
            self._thread = None
            self._gen += 1     # případný opožděný supervisor skončí
            self._state = State.DISCONNECTED
            self._cv.notify_all()

    def limits(self, mode_id: str | None = None) -> LimitLayers:
        info = self._require_info()
        mode = info.sensor.mode(mode_id or info.sensor.default_mode_id)
        return LimitLayers.for_mode(mode, self.user_limits.get(mode.id), self.allow_unverified)

    def start_exposure(self, exposure_us: int, gain: float, *, mode_id: str | None = None,
                       roi: Roi | None = None, light: bool = True) -> int:
        """Neblokující start expozice; vrací frame_id. Neplatné hodnoty odmítne (LimitError/ValueError)."""
        with self._cv:
            if not self._connected():
                raise NotConnectedError("kamera není připojena")
            if self._state in BUSY:
                raise InvalidOperationError("expozice už probíhá")
            info = self._info
            mode = info.sensor.mode(mode_id or info.sensor.default_mode_id)
            exposure_us = int(exposure_us)
            gain = float(gain)
            LimitLayers.for_mode(mode, self.user_limits.get(mode.id), self.allow_unverified).check(exposure_us, gain)
            roi = roi or Roi.full(mode.width, mode.height)
            roi.validate(mode.width, mode.height)
            req = ExposureRequest(frame_id=self._next_id, mode_id=mode.id, exposure_us=exposure_us,
                                  gain=gain, roi=roi, light=bool(light))
            self._next_id += 1
            self._current = req
            self._sent = False
            self._image_ready = False
            if self.release_previous_on_start:
                self._last = None
            self._error = None
            self._exp_wall_ns = None
            self._exp_mono = None
            self._state = State.PREPARING
            self._send_pending()
            self._cv.notify_all()
            return req.frame_id

    def abort_exposure(self) -> bool:
        """Přeruší probíhající expozici. Vrací True, pokud něco přerušil."""
        with self._cv:
            if self._state not in BUSY:
                return False
            req, sent, proc = self._current, self._sent, self._proc
            self._current = None
            self._image_ready = False
            self._state = State.IDLE
            log.info("abort snímku %s (odesláno=%s, proces %s)", req.frame_id if req else None, sent,
                     proc.pid if proc else None)
            if sent and proc is not None:
                self._killed.add(proc.pid)
                self._child_ready = False
                proc.kill()
                self._unlink(req.frame_id)
                self._wake()
            self._cv.notify_all()
            return True

    def snapshot(self) -> Snapshot:
        with self._cv:
            if not self._attached:       # odpojeno (kamerový proces může běžet v záloze)
                return Snapshot(
                    state=State.DISCONNECTED, image_ready=False, last_frame=None, current_frame_id=None,
                    current_request=None, exposure_started_wall_ns=None, exposure_started_monotonic=None,
                    error=self._error if self._state == State.DISCONNECTED else None, info=self._info,
                    restarting=False, frames_completed=self._frames, restarts=self._restarts)
            return Snapshot(
                state=self._state, image_ready=self._image_ready, last_frame=self._last,
                current_frame_id=self._current.frame_id if self._current else None,
                current_request=self._current, exposure_started_wall_ns=self._exp_wall_ns,
                exposure_started_monotonic=self._exp_mono, error=self._error, info=self._info,
                restarting=self._connected() and not self._child_ready, frames_completed=self._frames,
                restarts=self._restarts)

    def wait_frame(self, frame_id: int, timeout: float | None = None) -> FrameRecord:
        """Počká na snímek ``frame_id`` (pro nástroje a testy; server jen čte snapshot)."""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cv:
            while True:
                if self._last is not None and self._last.frame_id == frame_id and self._image_ready:
                    return self._last
                cur = self._current.frame_id if self._current else None
                if cur != frame_id:
                    if self._state == State.ERROR:
                        raise RuntimeError(self._error)
                    if self._last is not None and self._last.frame_id == frame_id:
                        return self._last
                    raise RuntimeError(f"snímek {frame_id} nebude dokončen (stav {self._state.value})")
                left = None if deadline is None else deadline - time.monotonic()
                if left is not None and left <= 0:
                    raise TimeoutError(f"snímek {frame_id} nedorazil včas")
                self._cv.wait(left)

    def wait_state(self, predicate, timeout: float | None = None) -> Snapshot:
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cv:
            while True:
                snap = self.snapshot()
                if predicate(snap):
                    return snap
                left = None if deadline is None else deadline - time.monotonic()
                if left is not None and left <= 0:
                    raise TimeoutError(f"stav {snap.state.value} nesplňuje podmínku")
                self._cv.wait(left)

    def child_pid(self) -> int | None:
        with self._cv:
            return self._proc.pid if self._proc is not None else None

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *exc):
        self.shutdown()

    # -------------------------------------------------- interní

    def _connected(self) -> bool:
        return self._attached and self._state not in (State.DISCONNECTED, State.CONNECTING)

    def _require_info(self) -> CameraInfo:
        with self._cv:
            if self._info is None:
                raise NotConnectedError("kamera nebyla připojena")
            return self._info

    def _wake(self) -> None:
        try:
            self._wake_w.send_bytes(b"x")
        except OSError:
            pass

    def _unlink(self, frame_id: int) -> None:
        try:
            os.unlink(_shm_path(self.dir, self.prefix, frame_id))
        except FileNotFoundError:
            pass

    def _send_pending(self) -> None:
        """(pod zámkem) odešle aktuální požadavek, je-li kamerový proces připraven."""
        if self._current is None or self._sent or not self._child_ready:
            return
        try:
            self._conn.send(("expose", self._current))
            self._sent = True
        except (BrokenPipeError, OSError) as e:
            log.warning("odeslání expozice selhalo: %s", e)

    def _spawn_locked(self) -> None:
        """(pod zámkem) spustí kamerový proces a hned ho zaregistruje.

        Spuštění i registrace probíhají v jednom kroku se zámkem, aby souběžný
        ``disconnect``/``abort`` nikdy neviděl proces, který už běží, ale ještě
        není v ``self._proc`` (fork+exec trvá jednotky ms).
        """
        parent, child = self.ctx.Pipe(duplex=True)
        proc = self.ctx.Process(target=_child_main, name="camera-process",
                                args=(child, self.spec, self.dir, self.prefix,
                                      None if self.ctx.get_start_method() == "forkserver" else os.getpid()),
                                daemon=True)
        proc.start()
        child.close()
        self._proc, self._conn = proc, parent
        self._child_ready = False
        self._spawn_at = time.monotonic()
        log.info("kamerový proces %s spuštěn", proc.pid)

    def _run(self, gen: int) -> None:
        try:
            while True:
                with self._cv:
                    if gen != self._gen:
                        return
                    if self._need_spawn and not self._closing and self._proc is None:
                        self._need_spawn = False
                        try:
                            self._spawn_locked()
                        except Exception as e:  # noqa: BLE001
                            self._error = f"spuštění kamerového procesu selhalo: {e}"
                            self._state = State.DISCONNECTED
                            self._cv.notify_all()
                            return
                with self._cv:
                    proc, conn = self._proc, self._conn
                    if proc is None and (self._closing or self._state == State.DISCONNECTED):
                        self._state = State.DISCONNECTED
                        self._cv.notify_all()
                        return
                    # limit otevření jen pro proces, který se ještě nepřipravil (ne při zavírání)
                    spawn_at = self._spawn_at if not self._child_ready and not self._closing else None
                objs = [self._wake_r] + ([conn, proc.sentinel] if proc is not None else [])
                ready = mpc.wait(objs, timeout=1.0)
                if self._wake_r in ready:
                    while self._wake_r.poll():
                        self._wake_r.recv_bytes()
                if proc is None:
                    continue
                if conn in ready:
                    self._drain(proc, conn)
                if proc.sentinel in ready or not proc.is_alive():
                    self._drain(proc, conn)
                    proc.join(1)
                    self._on_exit(proc)
                elif spawn_at is not None and time.monotonic() - spawn_at > self.ready_timeout:
                    log.error("kamerový proces se neotevřel do %s s", self.ready_timeout)
                    with self._cv:
                        self._error = "otevření kamery vypršelo"
                        self._spawn_at = float("inf")   # zalogovat a zabít jen jednou
                    proc.kill()
                else:
                    self._check_exposure_timeout(proc)
        except Exception:  # pragma: no cover – supervisor nesmí tiše zemřít
            log.exception("supervisor kamery selhal")
            with self._cv:
                self._error = "interní chyba supervisoru kamery"
                self._state = State.DISCONNECTED
                self._cv.notify_all()

    def _check_exposure_timeout(self, proc) -> None:
        with self._cv:
            req, sent, t0 = self._current, self._sent, self._exp_mono
            if req is None or not sent or t0 is None or proc is not self._proc:
                return
            limit = req.exposure_us / 1e6 + self.exposure_grace_s
            if time.monotonic() - t0 <= limit:
                return
            log.error("snímek %s nedorazil do %.0f s (expozice %.1f s) – restart kamerového procesu",
                      req.frame_id, limit, req.exposure_us / 1e6)
            self._fail(f"snímek nedorazil do {limit:.0f} s – kamera restartována")
            self._killed.add(proc.pid)      # záměrné ukončení: nepočítá se jako pád
            self._child_ready = False
            self._unlink(req.frame_id)
        proc.kill()

    def _drain(self, proc, conn) -> None:
        try:
            while conn.poll():
                msg = conn.recv()
                self._on_message(proc, msg)
        except (EOFError, OSError):
            pass

    def _on_message(self, proc, msg) -> None:
        kind = msg[0]
        with self._cv:
            if proc is not self._proc or proc.pid in self._killed:
                if kind == "frame":
                    _unlink_path(msg[3])
                return
            if kind == "ready":
                log.info("kamerový proces %s připraven", proc.pid)
                self._spawn_at = None      # limit otevření už neplatí
                self._info = msg[1]
                self._child_ready = True
                self._crashes = 0
                if self._state == State.CONNECTING:
                    self._state = State.IDLE
                self._send_pending()
            elif kind == "phase":
                _, fid, name, kw = msg
                if self._current is not None and self._current.frame_id == fid:
                    if name == "exposing":
                        self._state = State.EXPOSING
                        self._exp_wall_ns = kw.get("wall_ns")
                        self._exp_mono = time.monotonic()
                    elif name == "reading":
                        self._state = State.READING
            elif kind == "frame":
                _, fid, meta, path, shape = msg
                if self._current is None or self._current.frame_id != fid:
                    _unlink_path(path)
                else:
                    req = self._current
                    try:
                        rec = self._map_frame(req, meta, path, shape)
                    except Exception as e:  # noqa: BLE001
                        self._fail(f"převzetí snímku selhalo: {e}")
                    else:
                        self._last = rec
                        self._image_ready = True
                        self._frames += 1
                        self._current = None
                        self._state = State.IDLE
            elif kind == "error":
                _, fid, etype, text = msg
                if fid is None:
                    self._error = f"{etype}: {text}"
                    if self._state == State.CONNECTING:
                        self._closing = True   # otevření selhalo – bez dalších pokusů
                elif self._current is not None and self._current.frame_id == fid:
                    self._fail(f"{etype}: {text}")
            elif kind == "closed":
                log.info("kamerový proces %s zavřel kameru", proc.pid)
                self._child_ready = False
            self._cv.notify_all()

    def _map_frame(self, req: ExposureRequest, meta, path: str, shape) -> FrameRecord:
        try:
            mm = np.memmap(path, dtype=np.uint16, mode="r", shape=tuple(shape))
        finally:
            _unlink_path(path)
        pixels = mm.view(np.ndarray)
        mode = self._info.sensor.mode(req.mode_id)
        return FrameRecord.build(req, meta, pixels, mode)

    def _fail(self, text: str) -> None:
        self._error = text
        self._current = None
        self._image_ready = False
        self._state = State.ERROR
        log.error("expozice selhala: %s", text)

    def _on_exit(self, proc) -> None:
        with self._cv:
            if proc is not self._proc:
                return
            intentional = proc.pid in self._killed
            self._killed.discard(proc.pid)
            log.info("kamerový proces %s skončil (kód %s, záměrně=%s)", proc.pid, proc.exitcode, intentional)
            if self._current is not None:
                self._unlink(self._current.frame_id)
            try:
                self._conn.close()
            except OSError:
                pass
            self._proc = self._conn = None
            self._child_ready = False
            if self._closing:
                self._state = State.DISCONNECTED
                self._current = None
            elif self._state == State.CONNECTING:
                self._error = self._error or f"kamerový proces skončil při otevírání (kód {proc.exitcode})"
                self._state = State.DISCONNECTED
                self._closing = True
            else:
                if not intentional:
                    self._crashes += 1
                    log.error("kamerový proces skončil neočekávaně (kód %s)", proc.exitcode)
                    if self._current is not None:
                        self._fail(f"kamerový proces skončil během expozice (kód {proc.exitcode})")
                    if self._crashes > self.max_crash_restarts:
                        self._error = f"kamerový proces opakovaně padá ({self._crashes}×)"
                        self._state = State.DISCONNECTED
                        self._closing = True
                        self._cv.notify_all()
                        return
                elif self._current is not None:
                    # nový požadavek přijatý po abortu se odešle novému procesu
                    self._sent = False
                self._restarts += 1
                self._need_spawn = True
            self._cv.notify_all()


def _unlink_path(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
