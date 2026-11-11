#!/usr/bin/env python3
"""F6: memory footprint of a profile – RAM, CMA and RSS peaks with a full frame. JSON to stdout.

Starts CameraWorker with the profile options (profiles/<profile>.toml), takes --count full-frame
exposures and after each one serializes the frame as over HTTP (ImageBytes and occasionally JSON,
in the profile's blocks). Measures:
  * system MemAvailable and CmaFree: before connect, after connect, minimum during the run,
  * VmHWM (RSS peak) of the server and the camera process, VmRSS at the end,
  * estimate of the total need = (MemAvailable before − minimum during) and CMA = (CmaFree before − min).

  f6_memory.py --profile pi4|zero2|zero [--count 10] [--exp-us 1000] [--json-every 5]
"""
import argparse
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camera.backend import PICAMERA2, BackendSpec  # noqa: E402
from camera.worker import CameraWorker  # noqa: E402
from server import config as cfgmod  # noqa: E402
from server.imagebytes import image_response  # noqa: E402
from server.jsonimage import imagearray_json  # noqa: E402


def meminfo():
    d = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":", 1)
            d[k] = int(v.split()[0])
    return d


def status(pid, key):
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith(key + ":"):
                    return int(line.split()[1])
    except (OSError, TypeError):
        return None


class Sampler(threading.Thread):
    """Every 50 ms: minimum MemAvailable / CmaFree and maximum RSS of the camera process."""

    def __init__(self, worker):
        super().__init__(daemon=True)
        self.worker = worker
        self.stop = threading.Event()
        self.min_avail = self.min_cma = None
        self.max_child_rss = 0

    def run(self):
        while not self.stop.is_set():
            m = meminfo()
            a, c = m.get("MemAvailable"), m.get("CmaFree")
            self.min_avail = a if self.min_avail is None else min(self.min_avail, a)
            if c is not None:
                self.min_cma = c if self.min_cma is None else min(self.min_cma, c)
            r = status(self.worker.child_pid(), "VmRSS") or 0
            self.max_child_rss = max(self.max_child_rss, r)
            time.sleep(0.05)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="pi4")
    ap.add_argument("--count", type=int, default=10)
    ap.add_argument("--exp-us", type=int, default=1000)
    ap.add_argument("--json-every", type=int, default=5, help="every N-th frame also over JSON (0 = never)")
    a = ap.parse_args()
    prof = cfgmod.load_profile(a.profile)
    opts = dict(prof.get("camera", {}).get("options", {}))
    if "preview_size" in opts:
        opts["preview_size"] = tuple(opts["preview_size"])
    block = int(prof.get("server", {}).get("json_block_bytes", 1 << 20))
    release = bool(prof.get("worker", {}).get("release_previous_on_start", False))

    m0 = meminfo()
    w = CameraWorker(BackendSpec(PICAMERA2, opts), release_previous_on_start=release,
                     mp_context=str(prof.get("worker", {}).get("start_method", "spawn")))
    t = time.monotonic()
    w.connect(timeout=120)
    connect_s = time.monotonic() - t
    m1 = meminfo()
    child = w.child_pid()
    s = Sampler(w)
    s.start()
    cycles, ser_ib, ser_js = [], [], []
    for i in range(a.count):
        t = time.monotonic()
        rec = w.wait_frame(w.start_exposure(a.exp_us, 1.0), 120)
        cycles.append(time.monotonic() - t)
        t = time.monotonic()
        n, it = image_response(rec.pixels, 1, 1, block)
        assert sum(len(b) for b in it) == n
        ser_ib.append(time.monotonic() - t)
        if a.json_every and i % a.json_every == 0:
            t = time.monotonic()
            sum(len(b) for b in imagearray_json(rec.pixels, {"ClientTransactionID": 1}, block))
            ser_js.append(time.monotonic() - t)
        del rec, it
    s.stop.set()
    s.join()
    out = {
        "profile": a.profile, "options": opts, "json_block_bytes": block, "release_previous_on_start": release,
        "board": cfgmod.board_model(), "connect_s": round(connect_s, 2),
        "timings_s": {"cycle_median": round(sorted(cycles)[len(cycles) // 2], 3),
                      "imagebytes_serialize_median": round(sorted(ser_ib)[len(ser_ib) // 2], 3),
                      "json_serialize_median": round(sorted(ser_js)[len(ser_js) // 2], 3) if ser_js else None},
        "decode_s_last": w.snapshot().last_frame.timings.get("decode_s") if w.snapshot().last_frame else None,
        "mem_kb": {"MemTotal": m0["MemTotal"], "CmaTotal": m0.get("CmaTotal"),
                   "avail_before": m0["MemAvailable"], "avail_after_connect": m1["MemAvailable"],
                   "avail_min_running": s.min_avail, "cma_free_before": m0.get("CmaFree"),
                   "cma_free_min_running": s.min_cma},
        "rss_kb": {"server_hwm": status(os.getpid(), "VmHWM"), "server_end": status(os.getpid(), "VmRSS"),
                   "camera_hwm": status(child, "VmHWM"), "camera_max_sampled": s.max_child_rss},
    }
    mk = out["mem_kb"]
    out["estimate_mb"] = {
        "ram_used_total": round((mk["avail_before"] - mk["avail_min_running"]) / 1024, 1),
        "cma_used": round((mk["cma_free_before"] - mk["cma_free_min_running"]) / 1024, 1)
        if mk["cma_free_before"] is not None else None}
    w.disconnect()
    json.dump(out, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
