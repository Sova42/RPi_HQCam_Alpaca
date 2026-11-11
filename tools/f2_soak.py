#!/usr/bin/env python3
"""F2: CameraWorker soak test – N exposures in a row. JSON to stdout.

Verifies that there is no memory leak (RSS of the parent and the camera process, files
in /dev/shm) and no frame mix-up: each exposure has a different combination of exposure /
gain / ROI and the received FrameRecord must match its request (frame_id,
requested and actual values from metadata, shape, increasing SensorTimestamp and time).
With the simulator the pixels are additionally compared bit for bit with the expected image.

  f2_soak.py --backend picam2|sim [--count 1000] [--exp-us 1000,2000,5000]
             [--gain 1,2,4] [--roi full|x,y,w,h;...] [--abort-every 0]
             [--mode 4056x3040_12bit] [--kw '{"packed": false}'] [--log out/f2_soak.jsonl]
"""
import argparse
import glob
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402

from camera.backend import PICAMERA2, SIM, BackendSpec, ExposureRequest, is_fresh  # noqa: E402
from camera.raw import Roi  # noqa: E402
from camera.worker import CameraWorker, State  # noqa: E402


def rss_kb(pid):
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except (FileNotFoundError, TypeError):
        return None


def cma_free_kb():
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("CmaFree:"):
                    return int(line.split()[1])
    except FileNotFoundError:
        pass
    return None


def parse_rois(text, w, h):
    out = []
    for part in text.split(";"):
        if part == "full":
            out.append(Roi.full(w, h))
        else:
            x, y, rw, rh = map(int, part.split(","))
            out.append(Roi(x, y, rw, rh))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["picam2", "sim"], default="picam2")
    ap.add_argument("--count", type=int, default=1000)
    ap.add_argument("--exp-us", default="1000,2000,5000")
    ap.add_argument("--gain", default="1,2,4")
    ap.add_argument("--roi", default="full;0,0,1024,768;1001,1503,640,480")
    ap.add_argument("--mode", default="4056x3040_12bit")
    ap.add_argument("--abort-every", type=int, default=0, help="every N-th exposure is aborted (0 = never)")
    ap.add_argument("--abort-exp-us", type=int, default=5_000_000)
    ap.add_argument("--kw", default="{}", help="backend parameters as JSON")
    ap.add_argument("--log", default="out/f2_soak.jsonl")
    ap.add_argument("--timeout", type=float, default=60.0)
    a = ap.parse_args()

    kw = json.loads(a.kw)
    if a.backend == "sim":
        kw.setdefault("include_probed", True)
    spec = BackendSpec(SIM if a.backend == "sim" else PICAMERA2, kw)
    exps = [int(x) for x in a.exp_us.split(",")]
    gains = [float(x) for x in a.gain.split(",")]
    w = CameraWorker(spec, allow_unverified=a.backend == "sim")
    t_conn = time.monotonic()
    w.connect(timeout=120)
    connect_s = time.monotonic() - t_conn
    info = w.snapshot().info
    mode = info.sensor.mode(a.mode)
    rois = parse_rois(a.roi, mode.width, mode.height)
    if a.backend == "sim":
        from camera.sim import synth_image

    os.makedirs(os.path.dirname(a.log) or ".", exist_ok=True)
    errors, aborts, mismatches = [], 0, []
    last_ts, last_end = None, None
    rss_parent, rss_child, cycle = [], [], []
    t_start = time.monotonic()
    with open(a.log, "w") as log:
        for i in range(a.count):
            exp, gain, roi = exps[i % len(exps)], gains[(i // len(exps)) % len(gains)], rois[i % len(rois)]
            rec_line = {"i": i, "exp_us": exp, "gain": gain, "roi": [roi.x, roi.y, roi.width, roi.height]}
            t0 = time.monotonic()
            try:
                if a.abort_every and i % a.abort_every == a.abort_every - 1:
                    fid = w.start_exposure(a.abort_exp_us, gain, mode_id=mode.id, roi=roi)
                    w.wait_state(lambda s: s.state == State.EXPOSING, a.timeout)
                    time.sleep(0.5)
                    w.abort_exposure()
                    aborts += 1
                    rec_line["aborted"] = fid
                    s = w.snapshot()
                    if s.image_ready or s.state != State.IDLE:
                        mismatches.append({"i": i, "why": "state after abort", "state": s.state.value})
                fid = w.start_exposure(exp, gain, mode_id=mode.id, roi=roi)
                rec = w.wait_frame(fid, a.timeout + exp / 1e6)
                dt = time.monotonic() - t0
                bad = []
                if rec.frame_id != fid:
                    bad.append("frame_id")
                if (rec.requested_exposure_us, rec.requested_gain, rec.roi) != (exp, gain, roi):
                    bad.append("request")
                if not is_fresh(ExposureRequest(fid, mode.id, exp, gain, roi), rec.exposure_us, rec.gain,
                                info.sensor.gain_model.quantize(gain)):
                    bad.append("metadata")
                if rec.pixels.shape != (roi.height, roi.width):
                    bad.append("shape")
                if last_ts is not None and rec.sensor_timestamp_ns is not None and rec.sensor_timestamp_ns <= last_ts:
                    bad.append("sensor_timestamp")
                if last_end is not None and rec.end_utc <= last_end:
                    bad.append("end_utc")
                sub = rec.pixels[::16, ::16]
                if a.backend == "sim":
                    if not np.array_equal(rec.pixels, synth_image(mode, roi, rec.exposure_us, gain, rec.frame_id)):
                        bad.append("pixels")
                last_ts, last_end = rec.sensor_timestamp_ns, rec.end_utc
                rp, rc = rss_kb(os.getpid()), rss_kb(w.child_pid())
                rss_parent.append(rp)
                rss_child.append(rc)
                cycle.append(dt)
                rec_line.update({"frame_id": fid, "exposure_us": rec.exposure_us, "gain_md": rec.gain,
                                 "stale": rec.stale_frames, "temp": rec.sensor_temperature_c,
                                 "mean": round(float(sub.mean()), 2), "max": int(rec.pixels.max()),
                                 "cycle_s": round(dt, 3), "timings": dict(rec.timings),
                                 "rss_parent_kb": rp, "rss_child_kb": rc, "cma_free_kb": cma_free_kb(),
                                 "shm_files": len(glob.glob(os.path.join(w.dir, w.prefix + "-*")))})
                if bad:
                    rec_line["bad"] = bad
                    mismatches.append({"i": i, "frame_id": fid, "bad": bad})
            except Exception as e:  # noqa: BLE001
                rec_line["error"] = f"{type(e).__name__}: {e}"
                errors.append({"i": i, "error": rec_line["error"], "state": w.snapshot().state.value})
                if len(errors) > 20:
                    break
            log.write(json.dumps(rec_line) + "\n")
            if i % 50 == 0:
                log.flush()
                print(json.dumps({"progress": i, "cycle_s": rec_line.get("cycle_s"),
                                  "rss_parent_kb": rec_line.get("rss_parent_kb"),
                                  "rss_child_kb": rec_line.get("rss_child_kb")}), file=sys.stderr, flush=True)
    total = time.monotonic() - t_start
    snap = w.snapshot()
    w.disconnect()
    leftover = glob.glob(os.path.join(w.dir, w.prefix + "-*"))

    def trend(vals):
        v = [x for x in vals if x is not None]
        if len(v) < 20:
            return None
        k = max(10, len(v) // 10)
        return {"first_kb": int(np.median(v[:k])), "last_kb": int(np.median(v[-k:])),
                "max_kb": max(v), "growth_kb": int(np.median(v[-k:]) - np.median(v[:k]))}

    out = {
        "args": vars(a), "backend": info.backend, "versions": info.versions, "connect_s": round(connect_s, 3),
        "completed": snap.frames_completed, "requested": a.count, "aborts": aborts, "restarts": snap.restarts,
        "errors": errors, "mismatches": mismatches, "total_s": round(total, 1),
        "cycle_s": {"median": round(float(np.median(cycle)), 3), "max": round(float(max(cycle)), 3)} if cycle else None,
        "rss_parent": trend(rss_parent), "rss_child": trend(rss_child),
        "shm_leftover": leftover,
        "ok": not errors and not mismatches and not leftover and snap.frames_completed == a.count,
    }
    json.dump(out, sys.stdout, indent=1, ensure_ascii=False, default=str)
    print()


if __name__ == "__main__":
    main()
