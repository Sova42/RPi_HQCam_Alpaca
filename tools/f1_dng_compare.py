#!/usr/bin/env python3
"""F1: comparison of RAW from rpicam-still (DNG) with RAW from Picamera2 (npy). JSON to stdout.

Reads an uncompressed DNG without external libraries (minimal TIFF parser):
dimensions, CFAPattern, BlackLevel, WhiteLevel and pixel data. Two different
frames can only be compared statistically (level, noise, Bayer phase, hot pixels).

  f1_dng_compare.py ref.dng capture_unpacked.npy
"""
import json
import struct
import sys

import numpy as np

TYPES = {1: "B", 2: "s", 3: "H", 4: "I", 5: "II", 7: "B", 9: "i", 10: "ii", 11: "f", 12: "d", 13: "I", 16: "Q"}
SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4, 16: 8}


def read_ifds(data):
    bo = "<" if data[:2] == b"II" else ">"
    first = struct.unpack(bo + "I", data[4:8])[0]
    ifds, todo, seen = [], [first], set()
    while todo:
        off = todo.pop(0)
        if not off or off in seen:
            continue
        seen.add(off)
        n = struct.unpack(bo + "H", data[off:off + 2])[0]
        tags = {}
        for i in range(n):
            e = off + 2 + 12 * i
            tag, typ, cnt = struct.unpack(bo + "HHI", data[e:e + 8])
            size = SIZES.get(typ, 1) * cnt
            voff = e + 8 if size <= 4 else struct.unpack(bo + "I", data[e + 8:e + 12])[0]
            raw = data[voff:voff + size]
            if typ == 2:
                val = raw.rstrip(b"\0").decode(errors="replace")
            elif typ in (5, 10):
                v = struct.unpack(bo + TYPES[typ][0] * (2 * cnt), raw)
                val = [v[i] / v[i + 1] if v[i + 1] else 0 for i in range(0, len(v), 2)]
            else:
                val = list(struct.unpack(bo + TYPES.get(typ, "B") * (cnt if typ in TYPES else size), raw))
            tags[tag] = val
        ifds.append(tags)
        todo.append(struct.unpack(bo + "I", data[off + 2 + 12 * n:off + 6 + 12 * n])[0])
        todo.extend(tags.get(330, []))  # SubIFDs
    return bo, ifds


def main():
    dng_path, npy_path = sys.argv[1], sys.argv[2]
    data = open(dng_path, "rb").read()
    bo, ifds = read_ifds(data)
    raw = max(ifds, key=lambda t: (t.get(256, [0])[0] * t.get(257, [0])[0]))
    w, h, bps = raw[256][0], raw[257][0], raw[258][0]
    offs, counts = raw[273], raw[279]
    buf = b"".join(data[o:o + c] for o, c in zip(offs, counts))
    dt = np.dtype(bo + ("u2" if bps == 16 else "u1"))
    dng = np.frombuffer(buf, dt, count=w * h).reshape(h, w)
    cfa_names = "RGB"
    cfa = "".join(cfa_names[c] for c in raw.get(33422, [])) or None
    ours = np.load(npy_path)

    def st(a):
        a32 = a.astype(np.int64)
        return {"shape": list(a.shape), "min": int(a.min()), "max": int(a.max()),
                "mean": round(float(a32.mean()), 3), "std": round(float(a32.std()), 3),
                "bits_used_mask": hex(int(np.bitwise_or.reduce(a32, axis=None))),
                "phase_means": {f"{y}{x}": round(float(a32[y::2, x::2].mean()), 3) for y in (0, 1) for x in (0, 1)},
                "hot_gt_1000": int((a32 > 1000).sum())}

    # hot pixels: matching coordinates verify the orientation (flip) regardless of noise
    def hot(a, thr=600):
        ys, xs = np.nonzero(a > thr)
        return set(zip(ys.tolist(), xs.tolist()))

    hd, ho = hot(dng), hot(ours)
    flipped = {(h - 1 - y, w - 1 - x) for y, x in ho}
    out = {
        "dng": {"width": w, "height": h, "bits_per_sample": bps, "cfa_pattern": cfa,
                "black_level": raw.get(50714), "white_level": raw.get(50717),
                "make": next((t[271] for t in ifds if 271 in t), None),
                "model": next((t[272] for t in ifds if 272 in t), None), "stats": st(dng)},
        "ours": st(ours),
        "hot_pixels": {"dng": len(hd), "ours": len(ho), "same_xy": len(hd & ho),
                       "same_if_rot180": len(hd & flipped)},
    }
    json.dump(out, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
