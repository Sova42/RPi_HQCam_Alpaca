#!/usr/bin/env python3
"""F5: load sequence over the network + power and temperature monitoring. JSON to stdout, progress as JSONL.

Repeats: StartExposure → ImageReady → ImageArray over ImageBytes (full frame), after
each frame /api/rpihq/diagnostics (vcgencmd get_throttled, CPU and sensor temperature,
RSS, CMA). F5 goal: RPi 4 powered over the USB-C gadget for 60 min without under-voltage.

  f5_load.py --host Pi4-HQCam.local --minutes 60 [--exp 1.0] [--log out/f5_load.jsonl]
"""
import argparse
import json
import socket
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, __file__.rsplit("/tools/", 1)[0])
from server import imagebytes as ib  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="Pi4-HQCam.local")
    ap.add_argument("--port", type=int, default=11111)
    ap.add_argument("--minutes", type=float, default=60)
    ap.add_argument("--exp", type=float, default=1.0)
    ap.add_argument("--log", default="out/f5_load.jsonl")
    a = ap.parse_args()
    host = f"http://{socket.gethostbyname(a.host)}:{a.port}"
    base = host + "/api/v1/camera/0/"

    def get(url, accept=None, raw=False):
        req = urllib.request.Request(url, headers={"Accept": accept} if accept else {})
        with urllib.request.urlopen(req, timeout=300) as r:
            data = r.read()
        return data if raw else json.loads(data)

    def put(member, **form):
        req = urllib.request.Request(base + member, data=urllib.parse.urlencode(form).encode(), method="PUT")
        with urllib.request.urlopen(req, timeout=300) as r:
            d = json.loads(r.read())
        if d["ErrorNumber"]:
            raise RuntimeError(d["ErrorMessage"])

    put("connected", Connected="true")
    # Full frame explicitly – a previous client (ConformU) leaves a 1×1 crop behind.
    put("readoutmode", ReadoutMode=0)
    put("binx", BinX=1)
    put("biny", BinY=1)
    put("startx", StartX=0)
    put("starty", StartY=0)
    put("numx", NumX=get(base + "cameraxsize")["Value"])
    put("numy", NumY=get(base + "cameraysize")["Value"])
    t_end = time.monotonic() + a.minutes * 60
    n, errors, flags_seen = 0, [], set()
    mb, dl_s = 0.0, 0.0
    cpu_t, sens_t, rss_srv, rss_cam, cma = [], [], [], [], []
    with open(a.log, "w") as log:
        while time.monotonic() < t_end:
            rec = {"i": n, "t": time.time()}
            try:
                put("startexposure", Duration=a.exp, Light="true")
                while not get(base + "imageready")["Value"]:
                    time.sleep(0.05)
                t = time.monotonic()
                data = get(base + "imagearray", accept=ib.MIME, raw=True)
                dt = time.monotonic() - t
                hd, px = ib.decode(data)
                mb += len(data) / 1e6
                dl_s += dt
                rec.update(dl_s=round(dt, 3), shape=list(px.shape), mean=round(float(px[::16, ::16].mean()), 2))
                d = get(host + "/api/rpihq/diagnostics")
                thr = d.get("throttled") or {}
                flags_seen.update(thr.get("flags", []))
                rec.update(throttled=thr.get("raw"), cpu_c=d.get("cpu_temperature_c"),
                           sensor_c=d.get("sensor_temperature_c"), rss=d.get("rss_kb"),
                           cma_free_kb=d.get("memory_kb", {}).get("CmaFree"), load=d.get("loadavg"))
                cpu_t.append(d.get("cpu_temperature_c"))
                sens_t.append(d.get("sensor_temperature_c"))
                rss_srv.append(d["rss_kb"]["server"])
                rss_cam.append(d["rss_kb"]["camera"])
                cma.append(rec["cma_free_kb"])
                n += 1
            except Exception as e:  # noqa: BLE001
                rec["error"] = f"{type(e).__name__}: {e}"
                errors.append(rec["error"])
                time.sleep(2)
                if len(errors) > 20:
                    break
            log.write(json.dumps(rec) + "\n")
            log.flush()
    put("connected", Connected="false")

    def rng(v):
        v = [x for x in v if x is not None]
        return {"first": v[0], "last": v[-1], "min": min(v), "max": max(v)} if v else None

    out = {"args": vars(a), "frames": n, "errors": errors[:20], "throttle_flags_seen": sorted(flags_seen),
           "imagebytes_mb_s": round(mb / max(dl_s, 1e-9), 1), "cpu_temperature_c": rng(cpu_t),
           "sensor_temperature_c": rng(sens_t), "rss_server_kb": rng(rss_srv), "rss_camera_kb": rng(rss_cam),
           "cma_free_kb": rng(cma),
           "ok": not errors and not ({"under_voltage", "under_voltage_occurred"} & flags_seen)}
    json.dump(out, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
