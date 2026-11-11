"""Alpaca Discovery: UDP 32227, reply ``{"AlpacaPort": port}`` to ``alpacadiscovery1``.

Listens on all IPv4 interfaces (eth0, wlan0, usb0) with a shared socket
(SO_REUSEADDR / SO_REUSEPORT) so it can run alongside other Alpaca servers.
IPv6 (multicast ff12::a1:9aa3) is not implemented yet – add in F5 if clients need it.
"""
from __future__ import annotations

import json
import logging
import socket
import threading

DISCOVERY_PORT = 32227
QUERY = b"alpacadiscovery1"

log = logging.getLogger("rpihq.discovery")


class DiscoveryResponder:
    def __init__(self, alpaca_port: int, bind: str = "", port: int = DISCOVERY_PORT):
        self.alpaca_port = alpaca_port
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            try:
                self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except OSError:
                pass
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.sock.bind((bind, port))
        self.port = self.sock.getsockname()[1]
        self.reply = json.dumps({"AlpacaPort": alpaca_port}).encode()
        self._thread = threading.Thread(target=self._run, name="alpaca-discovery", daemon=True)
        self._stop = False

    def start(self) -> "DiscoveryResponder":
        self._thread.start()
        log.info("discovery on UDP %s → AlpacaPort %s", self.port, self.alpaca_port)
        return self

    def _run(self) -> None:
        while not self._stop:
            try:
                data, addr = self.sock.recvfrom(1024)
            except OSError:
                if self._stop:
                    return
                continue
            # Alpaca: the query starts with "alpacadiscovery" + version; we answer version 1
            if data[:len(QUERY)] == QUERY:
                try:
                    self.sock.sendto(self.reply, addr)
                except OSError as e:
                    log.warning("discovery reply to %s failed: %s", addr, e)

    def close(self) -> None:
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass
