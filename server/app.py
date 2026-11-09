#!/usr/bin/env python3
"""Start serveru: konfigurace → CameraWorker → Alpaca HTTP + Discovery.

  python -m server.app [--config cesta] [--backend sim|picam2] [--port 11111] [--connect]

``--backend sim`` spustí server bez kamery (vývoj, ConformU proti simulátoru).
"""
from __future__ import annotations

import argparse
import logging
import signal
import socketserver
import sys
import threading
from wsgiref.simple_server import ServerHandler, WSGIRequestHandler, WSGIServer, make_server

from camera.backend import PICAMERA2, SIM, BackendSpec
from camera.worker import CameraWorker

from . import config as config_mod
from . import settings as settings_mod
from .alpaca.camera import AscomCamera
from .alpaca.http import create_app
from .discovery import DiscoveryResponder

VERSION = "0.3.0"
log = logging.getLogger("rpihq")


class ThreadingWSGIServer(socketserver.ThreadingMixIn, WSGIServer):
    """Každý požadavek ve vlastním vlákně – stahování snímku neblokuje dotazy na stav."""
    daemon_threads = True
    allow_reuse_address = True


class CloseServerHandler(ServerHandler):
    """wsgiref zavírá spojení po každé odpovědi; řekne to klientovi hlavičkou.

    Bez ``Connection: close`` si klient (.NET HttpClient v ConformU / NINA) spojení
    ponechá v poolu a další požadavek pošle do zavřeného socketu.
    """

    def cleanup_headers(self):
        super().cleanup_headers()
        self.headers["Connection"] = "close"


class QuietHandler(WSGIRequestHandler):
    def log_message(self, fmt, *args):
        log.debug("%s %s", self.address_string(), fmt % args)

    def handle(self):
        # kopie WSGIRequestHandler.handle s vlastním ServerHandlerem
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
    """Uživatelský limit expozice z webu → LimitSet pro každý ověřený režim (zúžení, nikdy rozšíření)."""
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
        # simulátor nemá packed/buffer/náhled – volby profilu pro Picamera2 vynechat
        opts = {k: v for k, v in opts.items() if k not in ("packed", "buffer_count", "preview_size")}
    worker = CameraWorker(BackendSpec(target, opts), user_limits=user_limits_from(cfg),
                          allow_unverified=cfg.allow_unverified,
                          release_previous_on_start=cfg.release_previous_on_start)
    device = AscomCamera(worker, name=cfg.name, driver_version=VERSION, unique_id=cfg.unique_id)
    info = {"ServerName": "rpihq-alpaca", "Manufacturer": "rpihq-alpaca",
            "ManufacturerVersion": VERSION, "Location": cfg.location}
    return worker, device, create_app(device, info, cfg.port, cfg.json_block_bytes, cfg=cfg)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--backend", choices=["sim", "picam2"])
    ap.add_argument("--profile", help="pi4 | zero2 | zero | auto (výchozí podle desky)")
    ap.add_argument("--port", type=int)
    ap.add_argument("--no-discovery", action="store_true")
    ap.add_argument("--connect", action="store_true", help="připojit kameru hned po startu")
    ap.add_argument("--log-level", default="INFO")
    ap.add_argument("--set-password-stdin", action="store_true",
                    help="nastavit heslo webového nastavení (heslo na stdin) a skončit")
    a = ap.parse_args(argv)
    if a.set_password_stdin:
        path = config_mod.overlay_path_for(config_mod.find_config(a.config))
        settings_mod.set_password(path, sys.stdin.readline().rstrip("\n"))
        print(f"heslo uloženo do {path}")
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
    log.info("rpihq-alpaca %s: http://%s:%s/ backend=%s profil=%s (%s) uuid=%s config=%s", VERSION,
             cfg.bind or "0.0.0.0", cfg.port, cfg.backend, cfg.profile, cfg.board_model or "?",
             cfg.unique_id, cfg.path)
    if a.connect:
        threading.Thread(target=worker.connect, kwargs={"wait": False}, daemon=True).start()

    stop = threading.Event()

    def on_signal(signum, frame):
        stop.set()
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    try:
        httpd.serve_forever(poll_interval=0.5)
    finally:
        if disc:
            disc.close()
        worker.disconnect()
        httpd.server_close()
        log.info("ukončeno")
    return 0


if __name__ == "__main__":
    sys.exit(main())
