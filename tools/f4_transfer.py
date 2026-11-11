#!/usr/bin/env python3
"""F4: reference client – the same frame over JSON and ImageBytes, bit-for-bit match and timings. JSON to stdout.

Runs on a PC (stdlib + NumPy only), the server can be anywhere on the network.
For each frame: StartExposure → wait for ImageReady → ImageArray over ImageBytes
and over JSON → comparison. An asymmetric crop (odd start, width ≠ height) reveals
an axis swap; a full frame measures throughput.

  f4_transfer.py --host Pi4-HQCam.local [--port 11111] [--exp 0.001] [--repeat 3]
                 [--roi full,3:5:641:479] [--readout-mode 0]
"""
import argparse
import json
import socket
import sys
import time
import urllib.parse
import urllib.request

import numpy as np

sys.path.insert(0, __file__.rsplit("/tools/", 1)[0])
from server import imagebytes as ib  # noqa: E402


class Client:
    def __init__(self, host, port):
        self.base = f"http://{socket.gethostbyname(host)}:{port}/api/v1/camera/0/"
        self.ctid = 0

    def _url(self, member):
        self.ctid += 1
        return self.base + member + f"?ClientID=4242&ClientTransactionID={self.ctid}"

    def get(self, member, accept=None, raw=False):
        req = urllib.request.Request(self._url(member), headers={"Accept": accept} if accept else {})
        with urllib.request.urlopen(req, timeout=900) as r:
            data = r.read()
            ctype = r.headers.get("Content-Type", "")
        if raw:
            return data, ctype
        d = json.loads(data)
        if d["ErrorNumber"]:
            raise RuntimeError(f"{member}: {d['ErrorNumber']:#x} {d['ErrorMessage']}")
        return d.get("Value")

    def put(self, member, **form):
        self.ctid += 1
        form.update(ClientID=4242, ClientTransactionID=self.ctid)
        req = urllib.request.Request(self.base + member, data=urllib.parse.urlencode(form).encode(), method="PUT")
        with urllib.request.urlopen(req, timeout=300) as r:
            d = json.loads(r.read())
        if d["ErrorNumber"]:
            raise RuntimeError(f"{member}: {d['ErrorNumber']:#x} {d['ErrorMessage']}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="Pi4-HQCam.local")
    ap.add_argument("--port", type=int, default=11111)
    ap.add_argument("--exp", type=float, default=0.001)
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--roi", default="full,3:5:641:479")
    ap.add_argument("--readout-mode", type=int, default=0)
    a = ap.parse_args()
    c = Client(a.host, a.port)
    c.put("connected", Connected="true")
    c.put("readoutmode", ReadoutMode=a.readout_mode)
    W, H = c.get("cameraxsize"), c.get("cameraysize")
    runs = []
    for roi in a.roi.split(","):
        x, y, w, h = (0, 0, W, H) if roi == "full" else map(int, roi.split(":"))
        c.put("startx", StartX=x)
        c.put("starty", StartY=y)
        c.put("numx", NumX=w)
        c.put("numy", NumY=h)
        for i in range(a.repeat):
            t0 = time.monotonic()
            c.put("startexposure", Duration=a.exp, Light="true")
            while not c.get("imageready"):
                time.sleep(0.02)
            t_ready = time.monotonic() - t0
            t = time.monotonic()
            data, ctype = c.get("imagearray", accept="application/imagebytes", raw=True)
            t_ib = time.monotonic() - t
            hd, px_ib = ib.decode(data)
            t = time.monotonic()
            raw, _ = c.get("imagearray", raw=True)
            t_json_dl = time.monotonic() - t
            js = json.loads(raw)
            px_js = np.array(js["Value"], dtype=np.int64).T
            t_json = time.monotonic() - t
            same = bool(px_ib.shape == px_js.shape and np.array_equal(px_ib.astype(np.int64), px_js))
            runs.append({
                "roi": [x, y, w, h], "i": i, "ready_s": round(t_ready, 3), "imagebytes_content_type": ctype,
                "header": hd, "shape": list(px_ib.shape), "identical": same,
                "imagebytes_mb": round(len(data) / 1e6, 2), "imagebytes_s": round(t_ib, 3),
                "imagebytes_mb_s": round(len(data) / 1e6 / max(t_ib, 1e-6), 1),
                "json_mb": round(len(raw) / 1e6, 2), "json_download_s": round(t_json_dl, 3),
                "json_total_s": round(t_json, 3),
                "mean": round(float(px_ib.mean()), 2), "max": int(px_ib.max()),
            })
            print(json.dumps({k: runs[-1][k] for k in ("roi", "i", "identical", "imagebytes_s", "json_total_s")}),
                  file=sys.stderr, flush=True)
    c.put("startx", StartX=0)
    c.put("starty", StartY=0)
    c.put("numx", NumX=W)
    c.put("numy", NumY=H)
    c.put("readoutmode", ReadoutMode=0)
    c.put("connected", Connected="false")
    json.dump({"args": vars(a), "runs": runs, "all_identical": all(r["identical"] for r in runs)},
              sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
