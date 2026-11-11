#!/usr/bin/env python3
"""F0: environment check on the RPi. Prints JSON to stdout.

Exit code 0 = F0 criterion met (rpicam-hello sees the camera and Picamera2
can be imported and sees the camera), 1 = not met. Never opens the camera.
"""
import grp
import importlib.metadata as md
import json
import os
import platform
import re
import shutil
import subprocess
import sys


def run(cmd, timeout=20):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, str(e)


def read(path):
    try:
        with open(path, "rb") as f:
            return f.read().decode(errors="replace").strip("\x00\n ")
    except OSError:
        return None


def os_release():
    out = {}
    for line in (read("/etc/os-release") or "").splitlines():
        k, _, v = line.partition("=")
        out[k] = v.strip('"')
    return {k: out.get(k) for k in ("PRETTY_NAME", "VERSION_CODENAME")}


def meminfo():
    out = {}
    for line in (read("/proc/meminfo") or "").splitlines():
        k, _, v = line.partition(":")
        if k in ("MemTotal", "MemAvailable", "CmaTotal", "CmaFree"):
            out[k + "_kB"] = int(v.split()[0])
    return out


def deb_versions(pkgs):
    rc, out = run(["dpkg-query", "-W", "-f=${Package} ${Version} ${db:Status-Abbrev}\n", *pkgs])
    res = {p: None for p in pkgs}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2].startswith("ii"):
            res[parts[0]] = parts[1]
    return res


def py_versions():
    res = {}
    for name in ("picamera2", "numpy", "simplejpeg", "PiDNG"):
        try:
            res[name] = md.version(name)
        except md.PackageNotFoundError:
            res[name] = None
    return res


def rpicam_cameras():
    exe = shutil.which("rpicam-hello")
    if not exe:
        return {"ok": False, "error": "rpicam-hello not found"}
    rc, out = run([exe, "--list-cameras"])
    cams = re.findall(r"^\s*(\d+)\s*:\s*(\S+)\s*\[(\d+)x(\d+)\s+(\d+)-bit\s+(\w+)\]", out, re.M)
    return {
        "ok": rc == 0 and bool(cams),
        "cameras": [
            {"index": int(i), "sensor": s, "width": int(w), "height": int(h), "bits": int(b), "bayer": o}
            for i, s, w, h, b, o in cams
        ],
        "modes": sorted(set(re.findall(r"'(\w+)'\s*:", out))),
    }


def picamera2_info():
    os.environ.setdefault("LIBCAMERA_LOG_LEVELS", "*:WARN")
    try:
        from picamera2 import Picamera2  # noqa: the import checks availability
    except Exception as e:  # pragma: no cover - diagnostika
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    try:
        info = Picamera2.global_camera_info()
    except Exception as e:
        return {"ok": False, "error": f"global_camera_info: {type(e).__name__}: {e}"}
    return {"ok": bool(info), "cameras": [{k: str(v) for k, v in c.items()} for c in info]}


def throttled():
    rc, out = run(["vcgencmd", "get_throttled"])
    m = re.search(r"0x[0-9a-fA-F]+", out or "")
    if not m:
        return {"raw": out}
    v = int(m.group(0), 16)
    return {
        "raw": m.group(0),
        "undervoltage_now": bool(v & 0x1),
        "throttled_now": bool(v & 0x4),
        "undervoltage_since_boot": bool(v & 0x10000),
        "throttled_since_boot": bool(v & 0x40000),
    }


def time_sync():
    rc, out = run(["timedatectl", "show", "-p", "NTPSynchronized", "-p", "Timezone", "-p", "NTP"])
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def interfaces():
    rc, out = run(["ip", "-j", "-4", "addr"])
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return out
    return {
        i["ifname"]: {"state": i.get("operstate"), "ipv4": [a["local"] + "/" + str(a["prefixlen"]) for a in i.get("addr_info", [])]}
        for i in data
        if i["ifname"] != "lo"
    }


def main():
    groups = sorted(grp.getgrgid(g).gr_name for g in os.getgroups())
    rc, cpu_temp = run(["vcgencmd", "measure_temp"])
    report = {
        "hostname": platform.node(),
        "model": read("/proc/device-tree/model"),
        "os": os_release(),
        "kernel": platform.release(),
        "arch": platform.machine(),
        "python": {"version": platform.python_version(), "executable": sys.executable, "in_venv": sys.prefix != sys.base_prefix},
        "user": {"name": os.environ.get("USER"), "groups": groups, "in_video_group": "video" in groups},
        "memory": meminfo(),
        "deb": deb_versions(["libcamera0.7", "libcamera-ipa", "rpicam-apps-core", "python3-picamera2", "python3-numpy", "python3-libcamera"]),
        "py": py_versions(),
        "rpicam": rpicam_cameras(),
        "picamera2": picamera2_info(),
        "throttled": throttled(),
        "cpu_temp": cpu_temp,
        "time": time_sync(),
        "net": interfaces(),
    }
    report["f0_ok"] = bool(report["rpicam"]["ok"] and report["picamera2"]["ok"] and report["user"]["in_video_group"])
    json.dump(report, sys.stdout, indent=2, ensure_ascii=False)
    print()
    return 0 if report["f0_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
