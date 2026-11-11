"""Board diagnostics: under-voltage/throttling, CPU and sensor temperatures, memory, network, versions, time.

All read-only and without root. ``vcgencmd get_throttled`` – bits (Raspberry Pi):
0 under-voltage now, 1 frequency capped now, 2 throttled now, 3 soft temperature limit now,
16–19 the same "since boot".
"""
from __future__ import annotations

import os
import platform
import shutil
import socket
import subprocess
import time

THROTTLE_BITS = {0: "under_voltage", 1: "arm_freq_capped", 2: "throttled", 3: "soft_temp_limit",
                 16: "under_voltage_occurred", 17: "arm_freq_capped_occurred", 18: "throttled_occurred",
                 19: "soft_temp_limit_occurred"}


def _run(cmd) -> str | None:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def throttled() -> dict | None:
    if not shutil.which("vcgencmd"):
        return None
    out = _run(["vcgencmd", "get_throttled"])
    if not out or "=" not in out:
        return None
    v = int(out.split("=", 1)[1], 16)
    return {"raw": hex(v), "flags": [n for b, n in THROTTLE_BITS.items() if v & (1 << b)]}


def cpu_temperature_c() -> float | None:
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return int(f.read().strip()) / 1000.0
    except (OSError, ValueError):
        return None


def meminfo() -> dict:
    out = {}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                if k in ("MemTotal", "MemAvailable", "CmaTotal", "CmaFree", "SwapFree"):
                    out[k] = int(v.split()[0])
    except OSError:
        pass
    return out


def rss_kb(pid: int | None) -> int | None:
    if pid is None:
        return None
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except OSError:
        return None


def interfaces() -> dict:
    """IPv4 addresses of interfaces (ip -j addr)."""
    import json
    out = _run(["ip", "-j", "-4", "addr"])
    res = {}
    if out:
        try:
            for it in json.loads(out):
                addrs = [a["local"] for a in it.get("addr_info", []) if a.get("family") == "inet"]
                res[it["ifname"]] = {"state": it.get("operstate"), "ipv4": addrs}
        except (ValueError, KeyError):
            pass
    return res


def collect(worker=None, timesync=None) -> dict:
    snap = worker.snapshot() if worker is not None else None
    with open("/proc/uptime") as f:
        uptime = float(f.read().split()[0])
    return {
        "hostname": socket.gethostname(), "platform": platform.platform(),
        "model": _read("/proc/device-tree/model"),
        "uptime_s": round(uptime, 1), "loadavg": os.getloadavg(),
        "throttled": throttled(), "cpu_temperature_c": cpu_temperature_c(),
        "sensor_temperature_c": snap.temperature_c if snap else None,
        "memory_kb": meminfo(),
        "rss_kb": {"server": rss_kb(os.getpid()), "camera": rss_kb(worker.child_pid()) if worker else None},
        "camera": None if snap is None else {
            "state": snap.state.value, "image_ready": snap.image_ready, "error": snap.error,
            "frames_completed": snap.frames_completed, "restarts": snap.restarts,
            "versions": snap.info.versions if snap.info else None},
        "network": interfaces(),
        "time": timesync.status() if timesync is not None else None,
        "monotonic_s": time.monotonic(),
    }


def _read(path: str) -> str | None:
    try:
        with open(path, "rb") as f:
            return f.read().rstrip(b"\x00").decode(errors="replace")
    except OSError:
        return None
