"""UTC time for LastExposureStartTime: synchronization state and a manual correction from the client.

The RPi has no RTC; in the field (USB gadget, hotspot) there may be no NTP. Source order:

1. system NTP (systemd-timesyncd or chrony – the source may also be the client PC),
   if the kernel is synchronized (``NTPSynchronized=yes`` / chrony "Leap status Normal"),
2. otherwise a **correction from the client**: the client (the /setup page, ``tools/f5_time.py``) measures
   the offset of its clock against the server over HTTP with RTT compensation and sends it to the server;
   the server adds it to frame times. The system clock is not changed (no root needed).

The correction is not applied when the system is NTP-synchronized (the clock is correct then);
it stays stored and is visible in the status.
"""
from __future__ import annotations

import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

MAX_OFFSET_S = 10 * 365 * 86400   # guard against nonsense (after boot the RPi may even be years behind)


@dataclass(frozen=True)
class ClockOffset:
    offset_s: float           # client clock − server clock
    rtt_s: float              # best measured RTT (uncertainty ≈ rtt/2)
    set_at_server: float      # server time.time() when set
    source: str               # who set it (e.g. "setup-page 10.42.0.1")


class TimeSync:
    def __init__(self, cache_s: float = 10.0, runner=None):
        self._lock = threading.Lock()
        self._offset: ClockOffset | None = None
        self._cache_s = cache_s
        self._cached: tuple[float, dict] | None = None
        self._run = runner or _run

    # ---------------------------------------------- system NTP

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

    # ---------------------------------------------- correction from the client

    def set_offset(self, offset_s: float, rtt_s: float, source: str) -> ClockOffset:
        if not (abs(offset_s) <= MAX_OFFSET_S) or not (0 <= rtt_s < 60):
            raise ValueError(f"unacceptable correction {offset_s} s / RTT {rtt_s} s")
        off = ClockOffset(float(offset_s), float(rtt_s), time.time(), source)
        with self._lock:
            self._offset = off
        return off

    def clear_offset(self) -> None:
        with self._lock:
            self._offset = None

    def active_offset_s(self) -> float:
        """The correction currently being added (0 with synchronized NTP or without a correction)."""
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
