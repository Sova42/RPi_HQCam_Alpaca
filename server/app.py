#!/usr/bin/env python3
"""Server start: configuration → CameraWorker → Alpaca HTTP + Discovery.

  python -m server.app [--config path] [--backend sim|picam2] [--port 11111] [--connect]

``--backend sim`` starts the server without a camera (development, ConformU against the simulator).
"""
from __future__ import annotations

import argparse
import logging
import signal
import socketserver
import sys
import threading
import time
from wsgiref.simple_server import ServerHandler, WSGIRequestHandler, WSGIServer, make_server

from camera.backend import PICAMERA2, SIM, BackendSpec
from camera.worker import CameraWorker

from . import config as config_mod
from . import settings as settings_mod
from .alpaca.camera import AscomCamera
from .alpaca.http import create_app
from .discovery import DiscoveryResponder
from . import sdnotify

EXIT_RESTART = 75     # systemd: RestartForceExitStatus=75 → restart (e.g. after a profile change)

VERSION = "0.3.0"
log = logging.getLogger("rpihq")


class ThreadingWSGIServer(socketserver.ThreadingMixIn, WSGIServer):
    """Each request in its own thread – downloading a frame does not block state queries.

    The number of concurrently served requests is limited (``max_concurrent``); others wait
    in the kernel connection queue – flooding by clients does not exhaust the board's memory or threads.
    """
    daemon_threads = True
    allow_reuse_address = True
    max_concurrent = 16
    request_queue_size = 32

    def server_activate(self):
        self._slots = threading.BoundedSemaphore(self.max_concurrent)
        self.heartbeat = time.monotonic()
        super().server_activate()

    def service_actions(self):
        self.heartbeat = time.monotonic()

    def all_busy(self) -> bool:
        if self._slots.acquire(blocking=False):
            self._slots.release()
            return False
        return True

    def process_request(self, request, client_address):
        self._slots.acquire()
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


class CloseServerHandler(ServerHandler):
    """wsgiref closes the connection after each response; tell the client so with a header.

    Without ``Connection: close`` the client (.NET HttpClient in ConformU / NINA) keeps the
    connection in its pool and sends the next request into a closed socket.
    """

    def cleanup_headers(self):
        super().cleanup_headers()
        self.headers["Connection"] = "close"


class QuietHandler(WSGIRequestHandler):
    def log_message(self, fmt, *args):
        log.debug("%s %s", self.address_string(), fmt % args)

    def handle(self):
        # copy of WSGIRequestHandler.handle with our own ServerHandler
        self.raw_requestline = self.rfile.readline(65537)
        if len(self.raw_requestline) > 65536:
            self.requestline = self.request_version = self.command = ""
            self.send_error(414)
            return
        if not self.parse_request():
            return
        handler = CloseServerHandler(self.rfile, self.wfile, self.get_stderr(), self.get_environ(),
                                     multithread=True)
        handler.request_handler = self
        handler.run(self.server.get_app())


def user_limits_from(cfg: config_mod.Config) -> dict:
    """User exposure limit from the web → LimitSet for each verified mode (narrowing, never widening)."""
    limits = dict(cfg.user_limits)
    if cfg.max_exposure_s > 0:
        from camera.limits import LimitSet, Range
        from camera.modes import load_sensor
        for m in load_sensor().modes:
            v = m.verified_limits or (m.backend_limits if cfg.allow_unverified else None)
            if v is None or m.id in limits:
                continue
            hi = min(v.exposure_us.hi, int(cfg.max_exposure_s * 1e6))
            if hi >= v.exposure_us.lo:
                limits[m.id] = LimitSet(Range(v.exposure_us.lo, hi), v.gain)
    return limits


def build(cfg: config_mod.Config):
    target = SIM if cfg.backend == "sim" else PICAMERA2
    opts = dict(cfg.backend_options)
    if cfg.backend == "sim":
        opts.setdefault("include_probed", cfg.allow_unverified)
        # the simulator has no packed/buffer/preview – skip the Picamera2 profile options
        opts = {k: v for k, v in opts.items() if k not in ("packed", "buffer_count", "preview_size")}
    worker = CameraWorker(BackendSpec(target, opts), user_limits=user_limits_from(cfg),
                          allow_unverified=cfg.allow_unverified,
                          release_previous_on_start=cfg.release_previous_on_start,
                          mp_context=cfg.start_method, keep_open=cfg.keep_open)
    device = AscomCamera(worker, name=cfg.name, driver_version=VERSION, unique_id=cfg.unique_id)
    device.overlay_path = cfg.overlay_path
    info = {"ServerName": "rpihq-alpaca", "Manufacturer": "rpihq-alpaca",
            "ManufacturerVersion": VERSION, "Location": cfg.location}
    return worker, device, create_app(device, info, cfg.port, cfg.json_block_bytes, cfg=cfg)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--backend", choices=["sim", "picam2"])
    ap.add_argument("--profile", help="pi4 | zero2 | zero | auto (default by board)")
    ap.add_argument("--port", type=int)
    ap.add_argument("--no-discovery", action="store_true")
    ap.add_argument("--connect", action="store_true", help="connect the camera right after start")
    ap.add_argument("--log-level", default="INFO")
    ap.add_argument("--set-password-stdin", action="store_true",
                    help="set the web settings password (password on stdin) and exit")
    a = ap.parse_args(argv)
    if a.set_password_stdin:
        path = config_mod.overlay_path_for(config_mod.find_config(a.config))
        settings_mod.set_password(path, sys.stdin.readline().rstrip("\n"))
        print(f"password saved to {path}")
        return 0
    logging.basicConfig(level=a.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    cfg = config_mod.load(a.config, a.profile)
    if a.backend:
        cfg.backend = a.backend
    if a.port:
        cfg.port = a.port
    if a.no_discovery:
        cfg.discovery = False
    worker, device, app = build(cfg)

    httpd = make_server(cfg.bind, cfg.port, app, server_class=ThreadingWSGIServer, handler_class=QuietHandler)
    disc = DiscoveryResponder(cfg.port).start() if cfg.discovery else None
    log.info("rpihq-alpaca %s: http://%s:%s/ backend=%s profile=%s (%s) uuid=%s config=%s", VERSION,
             cfg.bind or "0.0.0.0", cfg.port, cfg.backend, cfg.profile, cfg.board_model or "?",
             cfg.unique_id, cfg.path)
    if a.connect:
        threading.Thread(target=worker.connect, kwargs={"wait": False}, daemon=True).start()
    elif cfg.keep_open:
        threading.Thread(target=worker.prewarm, daemon=True).start()   # camera opened in advance in standby

    stop = threading.Event()

    def on_signal(signum, frame):
        stop.set()
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    # rpi.apply_profile: after sending the response exit the server with code 75 (systemd restarts it)
    device.request_restart = lambda why: (setattr(device, "restart_requested", why),
                                          threading.Timer(0.5, httpd.shutdown).start())

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    wd = None
    interval = sdnotify.watchdog_interval_s()
    if interval:
        def healthy():
            age = time.monotonic() - httpd.heartbeat
            if age > interval * 0.8 and not httpd.all_busy():
                return False, f"HTTP loop not responding for {age:.0f} s"
            t = worker._thread
            if worker.snapshot().connected and (t is None or not t.is_alive()):
                return False, "camera supervisor is not running"
            return True, ""
        wd = sdnotify.Watchdog(healthy, interval)
        wd.start()
    sdnotify.notify(f"READY=1\nSTATUS=port {cfg.port}, profile {cfg.profile}")
    try:
        httpd.serve_forever(poll_interval=0.5)
    finally:
        sdnotify.notify("STOPPING=1")
        if wd:
            wd.stop.set()
        if disc:
            disc.close()
        worker.shutdown()
        httpd.server_close()
        log.info("stopped")
    if device.restart_requested:
        log.info("restart requested (%s) – code %s", device.restart_requested, EXIT_RESTART)
        return EXIT_RESTART
    return 0


if __name__ == "__main__":
    sys.exit(main())
