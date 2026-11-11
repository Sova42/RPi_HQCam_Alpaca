#!/usr/bin/env python3
"""F1: colour test of the Bayer phase and saturation. JSON to stdout.

For a series of exposures (controlled start, full RAW12, identity transform) computes for
each position of the 2×2 grid (y,x) the mean above the black level and the fraction of pixels at
MaxADU. For a red homogeneous surface the highest channel must be R; for BGGR R is
at position (1,1). The longest exposure shows saturation.

  f1_color.py [--exp-us 1000,10000,100000,1000000] [--gain 1.0] [--black 256]
"""
import argparse
import json
import os
import sys

os.environ.setdefault("LIBCAMERA_LOG_LEVELS", "*:WARN")

import numpy as np  # noqa: E402
from libcamera import Transform  # noqa: E402
from picamera2 import Picamera2  # noqa: E402

W, H = 4056, 3040
BAYER_AT = {"BGGR": {"00": "B", "01": "G", "10": "G", "11": "R"},
            "RGGB": {"00": "R", "01": "G", "10": "G", "11": "B"}}


def shot(cam, exp_us, gain):
    cam.configure(cam.create_still_configuration(
        main={"size": (640, 480)}, raw={"format": "SRGGB12", "size": (W, H)},
        sensor={"output_size": (W, H), "bit_depth": 12}, buffer_count=2, transform=Transform(),
        controls={"AeEnable": False, "AwbEnable": False, "ExposureTime": exp_us, "AnalogueGain": gain,
                  "FrameDurationLimits": (exp_us, exp_us)}))
    stride = cam.stream_map["raw"].configuration.stride
    fmt = str(cam.camera_config["raw"]["format"])
    cam.start()
    req = cam.capture_request()
    md = req.get_metadata()
    img = req.make_buffer("raw").reshape(H, stride)[:, : W * 2].view(np.uint16).copy()
    req.release()
    cam.stop()
    return fmt, md, img


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exp-us", default="1000,10000,100000,1000000")
    ap.add_argument("--gain", type=float, default=1.0)
    ap.add_argument("--black", type=int, default=256)
    a = ap.parse_args()
    cam = Picamera2()
    runs = []
    for e in [int(x) for x in a.exp_us.split(",")]:
        fmt, md, img = shot(cam, e, a.gain)
        # frame centre (the surface may not cover the edges)
        c = img[H // 4: 3 * H // 4, W // 4: 3 * W // 4]
        bayer = fmt[1:5]
        phases = {}
        for y in (0, 1):
            for x in (0, 1):
                p = c[y::2, x::2].astype(np.float64)
                phases[f"{y}{x}"] = {"channel": BAYER_AT.get(bayer, {}).get(f"{y}{x}"),
                                     "mean_minus_black": round(float(p.mean()) - a.black, 2),
                                     "std": round(float(p.std()), 2),
                                     "frac_at_4095": round(float((p >= 4095).mean()), 5)}
        top = max(phases, key=lambda k: phases[k]["mean_minus_black"])
        runs.append({"exp_us": e, "ExposureTime": md["ExposureTime"], "format": fmt, "phases": phases,
                     "brightest_pos": top, "brightest_channel": phases[top]["channel"],
                     "full_frame_max": int(img.max()), "full_frame_frac_4095": round(float((img >= 4095).mean()), 5)})
    cam.close()
    unsat = [r for r in runs if all(p["frac_at_4095"] < 0.01 for p in r["phases"].values())
             and r["phases"][r["brightest_pos"]]["mean_minus_black"] > 100]
    verdict = {"red_channel_is_brightest": bool(unsat) and all(r["brightest_channel"] == "R" for r in unsat),
               "evaluated_runs": [r["exp_us"] for r in unsat],
               "saturates_to_4095": any(r["full_frame_max"] == 4095 and r["full_frame_frac_4095"] > 0.5 for r in runs)}
    json.dump({"args": vars(a), "runs": runs, "verdict": verdict}, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
