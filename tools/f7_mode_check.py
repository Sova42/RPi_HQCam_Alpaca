#!/usr/bin/env python3
"""F7: verification of the geometry and Bayer phase of the binned mode against the full mode (in the dark). JSON to stdout.

The IMX477 bins 2×2 pixels **of the same colour** (Bayer-aware). A hot pixel of the full mode at
(x, y) therefore lies in the binned mode at (⌊x/4⌋·2 + x mod 2, ⌊y/4⌋·2 + y mod 2) – the parity
(= colour) is preserved. Matching hot-pixel positions prove the geometry (crop, orientation,
padding) and the Bayer phase of the binned mode without a colour target. The lens cap must be on.

Also: black level, MaxADU (hot pixels up to saturation), stride/padding and a series of
exposures with a metadata check (through Picamera2Backend – the same path as the server).

  f7_mode_check.py [--mode 2028x1520_12bit] [--full 4056x3040_12bit] [--dark-us 20000000]
                   [--gain 16] [--exp-us 56,1000,1000000,10000000] [--threshold 600]
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402

from camera.backend import ExposureRequest  # noqa: E402
from camera.picam2 import Picamera2Backend  # noqa: E402
from camera.raw import Roi  # noqa: E402


def capture(be, mode, exp_us, gain, fid):
    req = ExposureRequest(fid, mode.id, exp_us, gain, Roi.full(mode.width, mode.height))
    holder = {}

    def alloc(shape):
        holder["a"] = np.empty(shape, np.uint16)
        return holder["a"]

    t = time.monotonic()
    meta = be.expose(req, alloc, lambda *a, **k: None)
    return holder["a"], meta, time.monotonic() - t


def hot(img, black, threshold):
    ys, xs = np.nonzero(img.astype(np.int32) - black > threshold)
    return set(zip(xs.tolist(), ys.tolist()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="2028x1520_12bit")
    ap.add_argument("--full", default="4056x3040_12bit")
    ap.add_argument("--dark-us", type=int, default=20_000_000)
    ap.add_argument("--gain", type=float, default=16.0)
    ap.add_argument("--threshold", type=int, default=600, help="ADU above black for a hot pixel (full mode)")
    ap.add_argument("--exp-us", default="56,1000,1000000,10000000")
    a = ap.parse_args()
    be = Picamera2Backend(include_probed=True)
    info = be.open()
    full, mode = info.sensor.mode(a.full), info.sensor.mode(a.mode)
    out = {"mode": mode.id, "full": full.id, "readout": mode.readout, "sensor_crop": mode.sensor_crop,
           "versions": info.versions}

    img_f, meta_f, _ = capture(be, full, a.dark_us, a.gain, 1)
    img_b, meta_b, _ = capture(be, mode, a.dark_us, a.gain, 2)
    hf = hot(img_f, full.black_level, a.threshold)
    # binned pixel = sum/mean of 4 pixels – a hot pixel gets "diluted"; lower threshold in the binned mode
    hb = hot(img_b, mode.black_level, a.threshold // 4)
    fx, fy = full.width // mode.width, full.height // mode.height
    predicted = {((x // (2 * fx)) * 2 + x % 2, (y // (2 * fy)) * 2 + y % 2) for x, y in hf}
    matched = predicted & hb
    # check of alternative phases: if the binned image were shifted by 1 px, the match would appear elsewhere
    alt = {}
    for dx in (0, 1):
        for dy in (0, 1):
            shifted = {((x // (2 * fx)) * 2 + (x + dx) % 2, (y // (2 * fy)) * 2 + (y + dy) % 2) for x, y in hf}
            alt[f"{dx}{dy}"] = len(shifted & hb)
    # sorting of strong hot pixels (full mode > 1500 ADU): at the predicted position / shifted / vanished
    strong = [(x, y) for x, y in hf if int(img_f[y, x]) - full.black_level > 1500]
    imb = img_b.astype(np.int32) - mode.black_level
    present = displaced = vanished = 0
    for x, y in strong:
        bx, by = (x // (2 * fx)) * 2 + x % 2, (y // (2 * fy)) * 2 + y % 2
        if imb[by, bx] > 300:
            present += 1
            continue
        nb = imb[max(0, by - 1):by + 2, max(0, bx - 1):bx + 2]
        if (nb > 300).any():
            displaced += 1
        else:
            vanished += 1   # defective pixel correction in the sensor (binned mode) – does not refute the phase
    parity_ok = all((bx % 2, by % 2) == (x % 2, y % 2) for x, y in hf
                    for bx, by in [((x // (2 * fx)) * 2 + x % 2, (y // (2 * fy)) * 2 + y % 2)]
                    if (bx, by) in hb)
    out["dark"] = {
        "exposure_us": a.dark_us, "gain": a.gain,
        "full": {"hot": len(hf), "black_mean": round(float(img_f.mean()), 2), "max": int(img_f.max()),
                 "metadata_exposure_us": meta_f.exposure_us, "temp_c": meta_f.sensor_temperature_c},
        "binned": {"hot": len(hb), "black_mean": round(float(img_b.mean()), 2), "max": int(img_b.max()),
                   "black_level_md": meta_b.black_level, "metadata_exposure_us": meta_b.exposure_us,
                   "stride": meta_b.timings.get("stride"), "temp_c": meta_b.sensor_temperature_c},
        "predicted_in_binned": len(predicted), "matched": len(matched),
        "match_ratio": round(len(matched) / max(1, len(predicted)), 3),
        "matches_by_phase_shift": alt, "parity_preserved": parity_ok,
        "examples": sorted(matched)[:10],
        "strong_hot": {"count": len(strong), "present": present, "displaced": displaced, "vanished": vanished},
        "phase_means_binned": {f"{y}{x}": round(float(img_b[y::2, x::2].mean()), 3) for y in (0, 1) for x in (0, 1)},
    }
    series = []
    for i, e in enumerate(int(x) for x in a.exp_us.split(",")):
        try:
            img, meta, dt = capture(be, mode, e, 1.0, 10 + i)
            series.append({"req_us": e, "md_us": meta.exposure_us, "diff_us": meta.exposure_us - e,
                           "stale": meta.stale_frames, "total_s": round(dt, 3),
                           "mean": round(float(img.mean()), 2), "max": int(img.max())})
        except Exception as ex:  # noqa: BLE001
            series.append({"req_us": e, "error": f"{type(ex).__name__}: {ex}"})
    out["exposures"] = series
    be.close()
    d = out["dark"]
    sh = d["strong_hot"]
    # F7: match only ~45–65 % (the sensor corrects some hot pixels in the binned mode); what decides
    # is that no strong hot pixel is shifted and phase 00 clearly has the most matches
    ok = (sh["count"] >= 10 and sh["displaced"] == 0 and sh["present"] >= sh["count"] // 2
          and d["matches_by_phase_shift"]["00"] > 2 * max(v for k, v in alt.items() if k != "00"))
    out["verdict"] = {
        "geometry_and_bayer_ok": ok,
        "bayer_pattern": mode.bayer_pattern if ok else None,
        "exposures_ok": all("error" not in s and s["stale"] == 0 for s in series),
    }
    json.dump(out, sys.stdout, indent=1, default=str)
    print()


if __name__ == "__main__":
    main()
