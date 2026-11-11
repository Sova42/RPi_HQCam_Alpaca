#!/usr/bin/env python3
"""F1: capture of a RAW frame and format check. JSON to stdout.

For the chosen mode it captures a frame in both the unpacked and packed variant (each configured
separately, same exposure), unpacks packed CSI2P manually and compares the content.
Reports stride, padding, value range, used bits (shift detection) and metadata.

  f1_raw.py [--size 4056x3040] [--bits 12] [--exp-us 10000] [--gain 1.0]
            [--hflip 0|1 --vflip 0|1] [--save out/prefix]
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


def unpack_csi2p(buf, width, height, bits, stride):
    """Unpack MIPI CSI-2 packed (10/12 bit) to uint16 without a bit shift."""
    rows = buf.reshape(height, stride)
    if bits == 12:
        n = width * 3 // 2
        b = rows[:, :n].reshape(height, width // 2, 3).astype(np.uint16)
        out = np.empty((height, width), np.uint16)
        out[:, 0::2] = (b[:, :, 0] << 4) | (b[:, :, 2] & 0x0F)
        out[:, 1::2] = (b[:, :, 1] << 4) | (b[:, :, 2] >> 4)
        return out
    if bits == 10:
        n = width * 5 // 4
        b = rows[:, :n].reshape(height, width // 4, 5).astype(np.uint16)
        out = np.empty((height, width), np.uint16)
        for i in range(4):
            out[:, i::4] = (b[:, :, i] << 2) | ((b[:, :, 4] >> (2 * i)) & 0x3)
        return out
    raise ValueError(bits)


def stats(a):
    a = a.astype(np.uint32)
    ored = int(np.bitwise_or.reduce(a, axis=None))
    return {
        "min": int(a.min()), "max": int(a.max()), "mean": round(float(a.mean()), 3),
        "std": round(float(a.std()), 3),
        "bits_used_mask": hex(ored), "bit_length": ored.bit_length(),
        "low4_hist": np.bincount((a & 0xF).ravel(), minlength=16).tolist(),
        "phase_means": {f"{y}{x}": round(float(a[y::2, x::2].mean()), 3) for y in (0, 1) for x in (0, 1)},
    }


def capture(cam, args, fmt, size, transform):
    cfg = cam.create_still_configuration(
        main={"size": (640, 480)},
        raw={"format": fmt, "size": size},
        sensor={"output_size": size, "bit_depth": args.bits},
        buffer_count=2,
        transform=transform,
        controls={
            "AeEnable": False, "AwbEnable": False,
            "ExposureTime": args.exp_us, "AnalogueGain": args.gain,
            "FrameDurationLimits": (args.exp_us, args.exp_us),
        },
    )
    cam.configure(cfg)
    sc = cam.stream_map["raw"].configuration
    cam.start()
    t0 = time.monotonic()
    tries = []
    # fresh frame: wait until the metadata match the request (not sleep)
    for i in range(20):
        req = cam.capture_request()
        md = req.get_metadata()
        ok = abs(md["ExposureTime"] - args.exp_us) <= max(50, 0.02 * args.exp_us) and abs(md["AnalogueGain"] - args.gain) < 0.05
        tries.append({"ExposureTime": md["ExposureTime"], "AnalogueGain": round(md["AnalogueGain"], 4)})
        if ok or i == 19:
            buf = req.make_buffer("raw").copy()
            req.release()
            break
        req.release()
    elapsed = time.monotonic() - t0
    cam.stop()
    return {
        "raw_format": str(cam.camera_config["raw"]["format"]),
        "stride": sc.stride, "frame_size": sc.frame_size, "buffer_len": int(buf.size),
        "frames_until_match": len(tries), "matched": ok, "capture_s": round(elapsed, 3),
        "metadata": {k: (v if isinstance(v, (int, float, str)) else str(v)) for k, v in md.items()},
    }, buf


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", default="4056x3040")
    ap.add_argument("--bits", type=int, default=12)
    ap.add_argument("--exp-us", type=int, default=10000)
    ap.add_argument("--gain", type=float, default=1.0)
    ap.add_argument("--hflip", type=int, default=None)
    ap.add_argument("--vflip", type=int, default=None)
    ap.add_argument("--save", default=None)
    args = ap.parse_args()
    w, h = map(int, args.size.split("x"))
    cam = Picamera2()
    transform = Transform() if args.hflip is None else Transform(hflip=args.hflip, vflip=args.vflip or 0)
    base = {8: "SRGGB8", 10: "SRGGB10", 12: "SRGGB12"}[args.bits]
    out = {"args": vars(args), "transform": str(transform)}

    if args.bits == 8:
        variants = {"unpacked": base}
    else:
        variants = {"unpacked": base, "packed": base + "_CSI2P"}
    images = {}
    for name, fmt in variants.items():
        info, buf = capture(cam, args, fmt, (w, h), transform)
        stride = info["stride"]
        if name == "unpacked":
            bpp = 1 if args.bits == 8 else 2
            rows = buf.reshape(h, stride)
            img = rows[:, : w * bpp].view(np.uint8 if bpp == 1 else np.uint16).copy()
            pad = rows[:, w * bpp:]
        else:
            img = unpack_csi2p(buf, w, h, args.bits, stride)
            pad = buf.reshape(h, stride)[:, w * args.bits // 8:]
        info["padding_bytes_per_row"] = int(pad.shape[1])
        info["padding_values"] = sorted(set(np.unique(pad).tolist()))[:16]
        info["image"] = stats(img)
        out[name] = info
        images[name] = img
        if args.save:
            np.save(f"{args.save}_{name}.npy", img)
    cam.close()

    if "packed" in images:
        a, b = images["unpacked"].astype(np.int32), images["packed"].astype(np.int32)
        d = a - b
        out["compare"] = {
            "identical": bool((d == 0).all()),
            "mean_diff": round(float(d.mean()), 4), "max_abs_diff": int(np.abs(d).max()),
            "ratio_of_means": round(float(a.mean() / max(b.mean(), 1e-9)), 4),
            "note": "two different frames – match only statistical, not bitwise",
        }
    json.dump(out, sys.stdout, indent=1, ensure_ascii=False)
    print()


if __name__ == "__main__":
    main()
