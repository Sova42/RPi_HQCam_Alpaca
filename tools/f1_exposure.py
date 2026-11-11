#!/usr/bin/env python3
"""F1: a series of exposures with a controlled start. Writes JSON Lines continuously.

For each exposure: configure (controls passed already in the configuration) -> start ->
capture_request until the metadata match the request (max --max-frames) ->
stop. For each received frame it records metadata, arrival time and image statistics
(subsampled), so a "stale" frame and dark current growth are visible too.

  f1_exposure.py --exp-us 100,1000000,10000000 [--gain 1.0] [--out out/f1_exp.jsonl]
"""
import argparse
import json
import os
import sys
import time

os.environ.setdefault("LIBCAMERA_LOG_LEVELS", "*:WARN")

import numpy as np  # noqa: E402
from libcamera import Transform  # noqa: E402
from picamera2 import Picamera2  # noqa: E402

W, H = 4056, 3040


def frame_stats(req, stride):
    buf = req.make_buffer("raw")
    img = buf.reshape(H, stride)[:, : W * 2].view(np.uint16)
    sub = img[::8, ::8]
    return {"mean": round(float(sub.mean()), 3), "std": round(float(sub.std()), 3),
            "max": int(img.max()), "min": int(img.min())}


def run_one(cam, exp_us, gain, max_frames):
    cfg = cam.create_still_configuration(
        main={"size": (640, 480)},
        raw={"format": "SRGGB12", "size": (W, H)},
        sensor={"output_size": (W, H), "bit_depth": 12},
        buffer_count=2,
        transform=Transform(),
        controls={"AeEnable": False, "AwbEnable": False, "ExposureTime": exp_us,
                  "AnalogueGain": gain, "FrameDurationLimits": (exp_us, exp_us)},
    )
    cam.configure(cfg)
    stride = cam.stream_map["raw"].configuration.stride
    t_start = time.monotonic()
    wall_start = time.time()
    cam.start()
    frames = []
    matched = False
    for i in range(max_frames):
        req = cam.capture_request()
        t = time.monotonic() - t_start
        md = req.get_metadata()
        ok = abs(md["ExposureTime"] - exp_us) <= max(60, 0.01 * exp_us) and abs(md["AnalogueGain"] - gain) < 0.05
        f = {"i": i, "t_arrival_s": round(t, 3), "ok": ok,
             "ExposureTime": md.get("ExposureTime"), "FrameDuration": md.get("FrameDuration"),
             "AnalogueGain": round(md.get("AnalogueGain", 0), 4), "DigitalGain": round(md.get("DigitalGain", 0), 4),
             "SensorTemperature": md.get("SensorTemperature"), "SensorTimestamp": md.get("SensorTimestamp"),
             "FrameWallClock": md.get("FrameWallClock")}
        f.update(frame_stats(req, stride))
        req.release()
        frames.append(f)
        if ok:
            matched = True
            break
    t_total = time.monotonic() - t_start
    cam.stop()
    return {"exp_us": exp_us, "gain": gain, "wall_start": wall_start, "matched": matched,
            "frames_received": len(frames), "total_s": round(t_total, 3),
            "overhead_s": round(t_total - exp_us / 1e6, 3), "frames": frames}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exp-us", required=True)
    ap.add_argument("--gain", type=float, default=1.0)
    ap.add_argument("--max-frames", type=int, default=3)
    ap.add_argument("--out", default="out/f1_exp.jsonl")
    args = ap.parse_args()
    cam = Picamera2()
    with open(args.out, "a") as fo:
        for e in [int(x) for x in args.exp_us.split(",")]:
            try:
                r = run_one(cam, e, args.gain, args.max_frames)
            except Exception as ex:
                r = {"exp_us": e, "error": f"{type(ex).__name__}: {ex}"}
                try:
                    cam.stop()
                except Exception:
                    pass
            fo.write(json.dumps(r) + "\n")
            fo.flush()
            print(json.dumps({k: r.get(k) for k in ("exp_us", "matched", "frames_received", "total_s", "overhead_s", "error")}), flush=True)
    cam.close()


if __name__ == "__main__":
    main()
