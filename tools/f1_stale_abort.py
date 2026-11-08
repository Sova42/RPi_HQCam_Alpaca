#!/usr/bin/env python3
"""F1: test starého snímku a abortu. JSON na stdout.

stale: senzor běží průběžně, ovládání se mění přes set_controls(); pro každý
  přechod se zaznamenají všechny přijaté snímky, dokud metadata neodpovídají.
  Ukazuje, kolik "starých" snímků přijde a zda je pozná metadata.
abort: řízený start dlouhé expozice, po --abort-after s stop(); měří dobu
  stop(), a hned potom krátkou expozici (zda kamera ihned funguje a zda
  nepřijde zbytek přerušeného snímku).

  f1_stale_abort.py [--long-us 5000000] [--abort-long-us 60000000] [--abort-after 5]
"""
import argparse
import json
import os
import sys
import threading
import time

os.environ.setdefault("LIBCAMERA_LOG_LEVELS", "*:WARN")

import numpy as np  # noqa: E402
from libcamera import Transform  # noqa: E402
from picamera2 import Picamera2  # noqa: E402

W, H = 4056, 3040


def config(cam, exp_us, gain):
    return cam.create_still_configuration(
        main={"size": (640, 480)}, raw={"format": "SRGGB12", "size": (W, H)},
        sensor={"output_size": (W, H), "bit_depth": 12}, buffer_count=2, transform=Transform(),
        controls={"AeEnable": False, "AwbEnable": False, "ExposureTime": exp_us,
                  "AnalogueGain": gain, "FrameDurationLimits": (exp_us, exp_us)})


def matches(md, exp_us, gain):
    return abs(md["ExposureTime"] - exp_us) <= max(60, 0.01 * exp_us) and abs(md["AnalogueGain"] - gain) < 0.05


def grab(cam, t0, stride):
    req = cam.capture_request()
    md = req.get_metadata()
    img = req.make_buffer("raw").reshape(H, stride)[:, : W * 2].view(np.uint16)[::8, ::8]
    f = {"t_s": round(time.monotonic() - t0, 3), "ExposureTime": md["ExposureTime"],
         "AnalogueGain": round(md["AnalogueGain"], 3), "FrameDuration": md.get("FrameDuration"),
         "SensorTimestamp": md.get("SensorTimestamp"), "mean": round(float(img.mean()), 2)}
    req.release()
    return f, md


def stale_test(cam, long_us):
    steps = [("start short", 10000, 1.0), ("short->long", long_us, 1.0), ("long->short", 10000, 1.0),
             ("gain 1->8", 10000, 8.0), ("gain+exp change", long_us, 2.0)]
    cam.configure(config(cam, steps[0][1], steps[0][2]))
    stride = cam.stream_map["raw"].configuration.stride
    cam.start()
    res = []
    for name, e, g in steps:
        t0 = time.monotonic()
        if name != "start short":
            cam.set_controls({"ExposureTime": e, "AnalogueGain": g, "FrameDurationLimits": (e, e)})
        frames = []
        for _ in range(8):
            f, md = grab(cam, t0, stride)
            f["ok"] = matches(md, e, g)
            frames.append(f)
            if f["ok"]:
                break
        res.append({"step": name, "exp_us": e, "gain": g, "stale_frames": len(frames) - 1,
                    "time_to_fresh_s": frames[-1]["t_s"], "matched": frames[-1]["ok"], "frames": frames})
    cam.stop()
    return res


def abort_test(cam, long_us, after_s):
    cam.configure(config(cam, long_us, 1.0))
    stride = cam.stream_map["raw"].configuration.stride
    t0 = time.monotonic()
    cam.start()
    got = {}

    def waiter():
        # capture_request blokuje; po stop() má skončit (výjimkou nebo návratem)
        try:
            f, _ = grab(cam, t0, stride)
            got["frame"] = f
        except Exception as e:
            got["error"] = f"{type(e).__name__}: {e}"
        got["t_return_s"] = round(time.monotonic() - t0, 3)

    th = threading.Thread(target=waiter, daemon=True)
    th.start()
    time.sleep(after_s)
    ts = time.monotonic()
    cam.stop()
    stop_s = time.monotonic() - ts
    th.join(timeout=10)
    out = {"long_us": long_us, "abort_after_s": after_s, "stop_duration_s": round(stop_s, 3),
           "waiter_alive_after_stop": th.is_alive(), "waiter": got}
    # ihned další krátká expozice
    t1 = time.monotonic()
    cam.configure(config(cam, 1000000, 1.0))
    stride = cam.stream_map["raw"].configuration.stride
    cam.start()
    f, md = grab(cam, t1, stride)
    f["ok"] = matches(md, 1000000, 1.0)
    cam.stop()
    out["next_exposure"] = f
    out["next_total_s"] = round(time.monotonic() - t1, 3)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--long-us", type=int, default=5000000)
    ap.add_argument("--abort-long-us", type=int, default=60000000)
    ap.add_argument("--abort-after", type=float, default=5.0)
    ap.add_argument("--skip-stale", action="store_true")
    ap.add_argument("--skip-abort", action="store_true")
    args = ap.parse_args()
    cam = Picamera2()
    out = {}
    if not args.skip_stale:
        out["stale"] = stale_test(cam, args.long_us)
    if not args.skip_abort:
        out["abort"] = abort_test(cam, args.abort_long_us, args.abort_after)
    cam.close()
    json.dump(out, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
