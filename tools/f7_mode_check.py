#!/usr/bin/env python3
"""F7: ověření geometrie a Bayerovy fáze binned režimu proti plnému režimu (ve tmě). JSON na stdout.

IMX477 binuje 2×2 pixely **stejné barvy** (Bayer-aware). Horký pixel plného režimu na
(x, y) proto v binned režimu leží na (⌊x/4⌋·2 + x mod 2, ⌊y/4⌋·2 + y mod 2) – parita
(= barva) zůstává. Shoda pozic horkých pixelů dokládá geometrii (ořez, orientace,
padding) i Bayerovu fázi binned režimu bez barevného terče. Krytka musí být nasazená.

Dále: černá úroveň, MaxADU (horké pixely až do saturace), stride/padding a řada
expozic s kontrolou metadat (přes Picamera2Backend – stejná cesta jako server).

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
    ap.add_argument("--threshold", type=int, default=600, help="ADU nad černou pro horký pixel (plný režim)")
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
    # binned pixel = součet/průměr 4 pixelů – horký pixel se „ředí“; práh v binned režimu nižší
    hb = hot(img_b, mode.black_level, a.threshold // 4)
    fx, fy = full.width // mode.width, full.height // mode.height
    predicted = {((x // (2 * fx)) * 2 + x % 2, (y // (2 * fy)) * 2 + y % 2) for x, y in hf}
    matched = predicted & hb
    # kontrola alternativních fází: kdyby byl binned obraz posunutý o 1 px, shoda by se objevila jinde
    alt = {}
    for dx in (0, 1):
        for dy in (0, 1):
            shifted = {((x // (2 * fx)) * 2 + (x + dx) % 2, (y // (2 * fy)) * 2 + (y + dy) % 2) for x, y in hf}
            alt[f"{dx}{dy}"] = len(shifted & hb)
    # třídění silných horkých pixelů (plný režim > 1500 ADU): na předpovězené pozici / posunuté / zmizelé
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
            vanished += 1   # oprava vadných pixelů v senzoru (binned režim) – fázi nevyvrací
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
    # F7: shoda jen ~45–65 % (část horkých pixelů senzor v binned režimu opraví), rozhoduje,
    # že žádný silný horký pixel není posunutý a fáze 00 má jasně nejvíc shod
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
