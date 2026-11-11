#!/usr/bin/env python3
"""F1: camera survey without capturing. Prints JSON to stdout.

- camera_properties, sensor_modes, camera_controls (min/max/default)
- for each sensor mode and RAW format variant (packed / unpacked) the result of
  configure(): actual format, size, stride, framesize of the raw stream
"""
import json
import os
import sys

os.environ.setdefault("LIBCAMERA_LOG_LEVELS", "*:WARN")

from picamera2 import Picamera2  # noqa: E402


def jsonable(v):
    if isinstance(v, dict):
        return {str(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    if isinstance(v, (int, float, str, bool)) or v is None:
        return v
    return str(v)


def unpacked_name(fmt):
    # 'SRGGB12_CSI2P' -> 'SRGGB12'
    return str(fmt).split("_")[0]


def main():
    cam = Picamera2()
    out = {
        "camera_properties": jsonable(cam.camera_properties),
        "sensor_modes": jsonable(cam.sensor_modes),
        "camera_controls": {k: {"min": jsonable(v[0]), "max": jsonable(v[1]), "default": jsonable(v[2])}
                            for k, v in sorted(cam.camera_controls.items())},
        "configs": [],
    }
    for mode in cam.sensor_modes:
        size = tuple(mode["size"])
        for variant, fmt in (("packed", str(mode["format"])), ("unpacked", unpacked_name(mode["format"]))):
            entry = {"mode_size": list(size), "bit_depth": mode["bit_depth"], "variant": variant, "requested_format": fmt}
            try:
                cfg = cam.create_still_configuration(
                    main={"size": (640, 480)},
                    raw={"format": fmt, "size": size},
                    sensor={"output_size": size, "bit_depth": mode["bit_depth"]},
                    buffer_count=1,
                )
                cam.configure(cfg)
                raw = cam.camera_config["raw"]
                sc = cam.stream_map["raw"].configuration
                entry.update({
                    "ok": True,
                    "raw_format": str(raw["format"]),
                    "raw_size": list(raw["size"]),
                    "stride": sc.stride,
                    "frame_size": sc.frame_size,
                    "sensor_config": jsonable(cam.camera_config.get("sensor")),
                })
            except Exception as e:
                entry.update({"ok": False, "error": f"{type(e).__name__}: {e}"})
            out["configs"].append(entry)
    cam.close()
    json.dump(out, sys.stdout, indent=1, ensure_ascii=False)
    print()


if __name__ == "__main__":
    main()
