"""Minimal systemd notify (READY / WATCHDOG / STOPPING / STATUS) without external dependencies.

Outside systemd (no ``NOTIFY_SOCKET``) everything is a no-op. The watchdog sends ``WATCHDOG=1``
only when ``healthy()`` returns True – a hung server is then restarted by systemd
(``WatchdogSec`` in ``system/rpihq-alpaca.service``).
"""
from __future__ import annotations

import logging
import os
import socket
import threading

log = logging.getLogger("rpihq.systemd")


def notify(msg: str) -> bool:
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return False
    if addr[0] == "@":
        addr = "\0" + addr[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(addr)
            s.sendall(msg.encode())
        return True
    except OSError as e:
        log.debug("sd_notify failed: %s", e)
        return False


def watchdog_interval_s() -> float | None:
    usec = os.environ.get("WATCHDOG_USEC")
    pid = os.environ.get("WATCHDOG_PID")
    if not usec or (pid and int(pid) != os.getpid()):
        return None
    return int(usec) / 1e6


def under_systemd() -> bool:
    return bool(os.environ.get("INVOCATION_ID") or os.environ.get("NOTIFY_SOCKET"))


class Watchdog(threading.Thread):
    def __init__(self, healthy, interval_s: float):
        super().__init__(name="systemd-watchdog", daemon=True)
        self.healthy = healthy
        self.period = max(1.0, interval_s / 2)
        self.stop = threading.Event()

    def run(self):
        while not self.stop.wait(self.period):
            try:
                ok, why = self.healthy()
            except Exception as e:  # noqa: BLE001
                ok, why = False, f"check failed: {e}"
            if ok:
                notify("WATCHDOG=1")
            else:
                log.error("watchdog: server is not healthy (%s) – WATCHDOG not sent", why)
