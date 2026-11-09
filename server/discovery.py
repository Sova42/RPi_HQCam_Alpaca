"""Alpaca Discovery: UDP 32227, odpověď ``{"AlpacaPort": port}`` na ``alpacadiscovery1``.

Naslouchá na všech IPv4 rozhraních (eth0, wlan0, usb0) se sdíleným socketem
(SO_REUSEADDR / SO_REUSEPORT), aby mohl běžet souběžně s jinými Alpaca servery.
IPv6 (multicast ff12::a1:9aa3) zatím není – doplnit v F5, pokud to klienti potřebují.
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
        log.info("discovery na UDP %s → AlpacaPort %s", self.port, self.alpaca_port)
        return self

    def _run(self) -> None:
        while not self._stop:
            try:
                data, addr = self.sock.recvfrom(1024)
            except OSError:
                if self._stop:
                    return
                continue
            # Alpaca: dotaz začíná "alpacadiscovery" + verze; odpovídáme na verzi 1
            if data[:len(QUERY)] == QUERY:
                try:
                    self.sock.sendto(self.reply, addr)
                except OSError as e:
                    log.warning("odpověď discovery na %s selhala: %s", addr, e)

    def close(self) -> None:
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass
