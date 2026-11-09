"""Čas UTC pro LastExposureStartTime: stav synchronizace a ruční korekce z klienta.

RPi nemá RTC; v terénu (USB gadget, hotspot) nemusí být NTP. Pořadí zdrojů:

1. systémové NTP (systemd-timesyncd nebo chrony – zdrojem může být i klientské PC),
   pokud je jádro synchronizováno (``NTPSynchronized=yes`` / chrony „Leap status Normal“),
2. jinak **korekce z klienta**: klient (stránka /setup, ``tools/f5_time.py``) změří
   odchylku svých hodin proti serveru přes HTTP s kompenzací RTT a pošle ji serveru;
   server ji připočte k časům snímků. Systémové hodiny se nemění (nepotřebuje root).

Korekce se nepoužije, když je systém synchronizován NTP (hodiny jsou pak správné);
zůstává uložená a ve stavu je vidět.
"""
from __future__ import annotations

import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

MAX_OFFSET_S = 10 * 365 * 86400   # ochrana proti nesmyslům (RPi po startu může být i roky pozadu)


@dataclass(frozen=True)
class ClockOffset:
    offset_s: float           # hodiny klienta − hodiny serveru
    rtt_s: float              # nejlepší naměřené RTT (nejistota ≈ rtt/2)
    set_at_server: float      # time.time() serveru při nastavení
    source: str               # kdo nastavil (např. "setup-page 10.42.0.1")


class TimeSync:
    def __init__(self, cache_s: float = 10.0, runner=None):
        self._lock = threading.Lock()
        self._offset: ClockOffset | None = None
        self._cache_s = cache_s
        self._cached: tuple[float, dict] | None = None
        self._run = runner or _run

    # ---------------------------------------------- systémové NTP

    def system_status(self) -> dict:
        now = time.monotonic()
        with self._lock:
            if self._cached and now - self._cached[0] < self._cache_s:
                return self._cached[1]
        st = self._query_system()
        with self._lock:
            self._cached = (now, st)
        return st

    def _query_system(self) -> dict:
        st = {"service": None, "synchronized": False, "detail": {}}
        if shutil.which("chronyc"):
            out = self._run(["chronyc", "-n", "tracking"])
            if out:
                d = {}
                for line in out.splitlines():
                    k, _, v = line.partition(":")
                    d[k.strip()] = v.strip()
                st.update(service="chrony", detail=d,
                          synchronized=d.get("Leap status", "").lower() == "normal")
                return st
        out = self._run(["timedatectl", "show"])
        if out:
            d = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
            st.update(service="timedatectl", synchronized=d.get("NTPSynchronized") == "yes",
                      detail={k: d.get(k) for k in ("NTP", "NTPSynchronized", "CanNTP")})
            ts = self._run(["timedatectl", "timesync-status"])
            if ts:
                for line in ts.splitlines():
                    k, _, v = line.partition(":")
                    if k.strip() in ("Server", "Offset", "Delay", "Stratum", "Poll interval"):
                        st["detail"][k.strip()] = v.strip()
        return st

    # ---------------------------------------------- korekce z klienta

    def set_offset(self, offset_s: float, rtt_s: float, source: str) -> ClockOffset:
        if not (abs(offset_s) <= MAX_OFFSET_S) or not (0 <= rtt_s < 60):
            raise ValueError(f"nepřijatelná korekce {offset_s} s / RTT {rtt_s} s")
        off = ClockOffset(float(offset_s), float(rtt_s), time.time(), source)
        with self._lock:
            self._offset = off
        return off

    def clear_offset(self) -> None:
        with self._lock:
            self._offset = None

    def active_offset_s(self) -> float:
        """Korekce, která se právě připočítává (0 při synchronizovaném NTP nebo bez korekce)."""
        with self._lock:
            off = self._offset
        if off is None or self.system_status()["synchronized"]:
            return 0.0
        return off.offset_s

    def correct(self, dt: datetime) -> datetime:
        return dt + timedelta(seconds=self.active_offset_s())

    def now_utc(self) -> datetime:
        return self.correct(datetime.now(timezone.utc))

    def status(self) -> dict:
        sysst = self.system_status()
        with self._lock:
            off = self._offset
        active = 0.0 if (off is None or sysst["synchronized"]) else off.offset_s
        if sysst["synchronized"]:
            mode = "ntp"
        elif off is not None:
            mode = "client-offset"
        else:
            mode = "unsynchronized"
        return {
            "mode": mode,                         # ntp | client-offset | unsynchronized
            "system": sysst,
            "client_offset": None if off is None else {
                "offset_s": off.offset_s, "uncertainty_s": off.rtt_s / 2, "source": off.source,
                "set_utc": datetime.fromtimestamp(off.set_at_server, timezone.utc).isoformat(),
                "age_s": round(time.time() - off.set_at_server, 1)},
            "applied_offset_s": active,
            "server_utc": datetime.now(timezone.utc).isoformat(),
            "corrected_utc": (datetime.now(timezone.utc) + timedelta(seconds=active)).isoformat(),
        }


def _run(cmd) -> str | None:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
        return r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None
