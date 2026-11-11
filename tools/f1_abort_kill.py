#!/usr/bin/env python3
"""F1: abort by killing an isolated camera process. JSON to stdout.

A subprocess starts a long exposure; after --abort-after s it receives SIGKILL (or
SIGTERM). Measured: time until it exits, time until the camera is reopened in a new
process, and the result of a following short exposure (correct metadata, fresh image).

  f1_abort_kill.py [--long-us 60000000] [--abort-after 5] [--signal KILL|TERM] [--repeat 3]
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import time

CHILD = r"""
import os, sys, time
os.environ.setdefault("LIBCAMERA_LOG_LEVELS", "*:ERROR")
from libcamera import Transform
from picamera2 import Picamera2
exp = int(sys.argv[1])
cam = Picamera2()
cam.configure(cam.create_still_configuration(
    main={"size": (640, 480)}, raw={"format": "SRGGB12", "size": (4056, 3040)},
    sensor={"output_size": (4056, 3040), "bit_depth": 12}, buffer_count=2, transform=Transform(),
    controls={"AeEnable": False, "AwbEnable": False, "ExposureTime": exp, "AnalogueGain": 1.0,
              "FrameDurationLimits": (exp, exp)}))
t0 = time.monotonic()
cam.start()
print("STARTED", round(time.monotonic() - t0, 3), flush=True)
req = cam.capture_request()
md = req.get_metadata()
req.release()
cam.stop(); cam.close()
print("DONE", round(time.monotonic() - t0, 3), md["ExposureTime"], md["AnalogueGain"], flush=True)
"""


def child(exp_us):
    return subprocess.Popen([sys.executable, "-c", CHILD, str(exp_us)], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)


def one(long_us, after, sig):
    p = child(long_us)
    line = p.stdout.readline().split()
    started = float(line[1]) if line and line[0] == "STARTED" else None
    time.sleep(after)
    tk = time.monotonic()
    p.send_signal(sig)
    p.wait(timeout=120)
    kill_s = time.monotonic() - tk
    t1 = time.monotonic()
    q = child(1000000)
    out, err = q.communicate(timeout=120)
    next_s = time.monotonic() - t1
    done = [l for l in out.splitlines() if l.startswith("DONE")]
    res = {"start_s": started, "kill_wait_s": round(kill_s, 3), "returncode": p.returncode,
           "next_total_s": round(next_s, 3), "next_rc": q.returncode}
    if done:
        _, t, e, g = done[0].split()
        res.update({"next_exposure_us": int(e), "next_gain": float(g), "next_ok": abs(int(e) - 1000000) < 1000})
    else:
        res.update({"next_ok": False, "next_stderr": err[-800:]})
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--long-us", type=int, default=60000000)
    ap.add_argument("--abort-after", type=float, default=5.0)
    ap.add_argument("--signal", default="KILL", choices=["KILL", "TERM"])
    ap.add_argument("--repeat", type=int, default=3)
    a = ap.parse_args()
    sig = signal.SIGKILL if a.signal == "KILL" else signal.SIGTERM
    runs = [one(a.long_us, a.abort_after, sig) for _ in range(a.repeat)]
    json.dump({"args": vars(a), "runs": runs, "all_ok": all(r["next_ok"] for r in runs)}, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
