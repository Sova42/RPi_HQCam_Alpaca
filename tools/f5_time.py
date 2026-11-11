#!/usr/bin/env python3
"""F5: server time vs. the clock of this PC and verification of LastExposureStartTime. JSON to stdout.

1. Clock offset: N× GET /api/rpihq/time, the sample with the smallest RTT,
   offset = midpoint of the PC interval − server time (uncertainty ±RTT/2).
2. ``--set``: sends the offset to the server as a correction (applied only without NTP).
3. Exposure: PC time when sending StartExposure vs. LastExposureStartTime from the server
   (already corrected) – difference = controlled-start overhead (F1: 0.2–0.8 s) + clock error.
   The end of the exposure (start + LastExposureDuration) must not be later than the moment
   the PC sees ImageReady.

  f5_time.py --host Pi4-HQCam.local [--samples 20] [--set] [--exp 1.0 --repeat 3]
"""
import argparse
import json
import socket
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="Pi4-HQCam.local")
    ap.add_argument("--port", type=int, default=11111)
    ap.add_argument("--samples", type=int, default=20)
    ap.add_argument("--set", action="store_true", help="set the correction on the server")
    ap.add_argument("--exp", type=float, default=1.0)
    ap.add_argument("--repeat", type=int, default=3)
    a = ap.parse_args()
    host = f"http://{socket.gethostbyname(a.host)}:{a.port}"

    def get(path):
        with urllib.request.urlopen(host + path, timeout=60) as r:
            return json.loads(r.read())

    def put(path, **form):
        req = urllib.request.Request(host + path, data=urllib.parse.urlencode(form).encode(), method="PUT")
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.loads(r.read())

    samples = []
    for _ in range(a.samples):
        t0 = time.time()
        d = get("/api/rpihq/time")
        t1 = time.time()
        samples.append({"rtt_s": t1 - t0, "offset_s": (t0 + t1) / 2 - d["server_time_unix"]})
    best = min(samples, key=lambda s: s["rtt_s"])
    before = get("/api/rpihq/time")
    res = {"host": host, "clock": {"offset_pc_minus_server_s": round(best["offset_s"], 4),
                                   "uncertainty_s": round(best["rtt_s"] / 2, 4),
                                   "rtt_min_ms": round(best["rtt_s"] * 1000, 2),
                                   "rtt_median_ms": round(sorted(s["rtt_s"] for s in samples)[len(samples) // 2] * 1000, 2)},
           "server_time_mode_before": before["mode"], "server_system": before["system"]}
    if a.set:
        st = put("/api/rpihq/time", offset_s=best["offset_s"], rtt_s=best["rtt_s"], source="f5_time.py")
        res["server_time_mode_after"] = st["mode"]
        res["applied_offset_s"] = st["applied_offset_s"]

    base = "/api/v1/camera/0/"
    put(base + "connected", Connected="true")
    runs = []
    for i in range(a.repeat):
        t_send = time.time()
        put(base + "startexposure", Duration=a.exp, Light="true")
        while not get(base + "imageready")["Value"]:
            time.sleep(0.01)
        t_ready = time.time()
        st = get(base + "lastexposurestarttime")["Value"]
        dur = get(base + "lastexposureduration")["Value"]
        start = datetime.strptime(st, "%Y-%m-%dT%H:%M:%S.%f").replace(tzinfo=timezone.utc).timestamp()
        runs.append({"i": i, "LastExposureStartTime": st, "LastExposureDuration": dur,
                     "start_minus_pc_send_s": round(start - t_send, 4),
                     "pc_ready_minus_end_s": round(t_ready - (start + dur), 4)})
    put(base + "connected", Connected="false")
    res["exposures"] = runs
    res["ok"] = all(-0.05 <= r["start_minus_pc_send_s"] <= 1.5 and r["pc_ready_minus_end_s"] >= -0.05 for r in runs)
    json.dump(res, sys.stdout, indent=1, ensure_ascii=False)
    print()


if __name__ == "__main__":
    main()
