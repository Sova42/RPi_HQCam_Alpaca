#!/usr/bin/env python3
"""F3: AnalogueGain transfer curve – requested → actual (metadata). JSON to stdout.

ConformU revealed that a request of 22.26 returns 16.0. The script steps through gain
(default 0.01 in the range 1–22.27) with a short exposure and a controlled start.

  f3_gain_sweep.py [--start 1.0] [--stop 22.27] [--step 0.01] [--exp-us 1000]
"""
import argparse
import json
import os
import sys

os.environ.setdefault("LIBCAMERA_LOG_LEVELS", "*:ERROR")
from libcamera import Transform  # noqa: E402
from picamera2 import Picamera2  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=float, default=1.0)
    ap.add_argument("--stop", type=float, default=22.27)
    ap.add_argument("--step", type=float, default=0.01)
    ap.add_argument("--exp-us", type=int, default=1000)
    a = ap.parse_args()
    cam = Picamera2()
    e = a.exp_us
    lo, hi = cam.camera_controls["AnalogueGain"][:2]
    out = []
    n = int(round((a.stop - a.start) / a.step)) + 1
    for i in range(n):
        g = round(a.start + i * a.step, 6)
        cam.configure(cam.create_still_configuration(
            main={"size": (640, 480)}, raw={"format": "SRGGB12", "size": (4056, 3040)},
            sensor={"output_size": (4056, 3040), "bit_depth": 12}, buffer_count=2, transform=Transform(),
            controls={"AeEnable": False, "AwbEnable": False, "ExposureTime": e, "AnalogueGain": g,
                      "FrameDurationLimits": (e, e)}))
        cam.start()
        md = cam.capture_metadata()
        cam.stop()
        out.append([g, md["AnalogueGain"]])
        print(json.dumps(out[-1]), file=sys.stderr, flush=True)
    cam.close()
    bad = [[g, r] for g, r in out if abs(r - g) > max(0.01, 0.005 * g)]
    json.dump({"control_range": [lo, hi], "exp_us": e, "points": out, "mismatch": bad,
               "mismatch_count": len(bad)}, sys.stdout)
    print()


if __name__ == "__main__":
    main()
