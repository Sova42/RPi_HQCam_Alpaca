#!/usr/bin/env python3
"""F9: akceptační (kritické) testy expozice a obrazu přes Alpaca proti běžící službě. JSON na stdout.

Jen přes síťové API (služba může běžet). Kontroluje:
  A  řadu expozic v obou režimech: požadovaná × skutečná (metadata senzoru), LastExposureDuration,
     LastExposureStartTime proti hodinám klienta, rozměr snímku, rozsah hodnot
  B  přechody dlouhá → krátká → dlouhá a změnu gainu: snímek musí nést právě požadované parametry
  C  všech N položek Gains: skutečný analogový gain = nabízený
  D  výřez s lichým počátkem v obou režimech: rozměr a hlavička ImageBytes
  E  abort dlouhé expozice: doba do Idle, žádný ImageReady, hned další expozice se správnými parametry
  F  chybové stavy: expozice nad limit, výřez mimo senzor

  f9_accept.py --host Pi4-HQCam.local [--long 60,200,600] [--skip A,C]
"""
import argparse
import datetime as dt
import json
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, __file__.rsplit("/tools/", 1)[0])
from server import imagebytes as ib  # noqa: E402


class Cam:
    def __init__(self, host, port):
        self.base = f"http://{socket.gethostbyname(host)}:{port}/api/v1/camera/0/"

    def raw(self, member, form=None, accept=None):
        data = urllib.parse.urlencode(form).encode() if form is not None else None
        req = urllib.request.Request(self.base + member, data=data, method="PUT" if form is not None else "GET",
                                     headers={"Accept": accept} if accept else {})
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def call(self, member, **form):
        _, body = self.raw(member, form if form else None)
        return json.loads(body)

    def get(self, member):
        d = self.call(member)
        if d["ErrorNumber"]:
            raise RuntimeError(f"{member}: {d['ErrorNumber']:#x} {d['ErrorMessage']}")
        return d["Value"]

    def put(self, member, **form):
        _, body = self.raw(member, form)
        d = json.loads(body)
        if d["ErrorNumber"]:
            raise RuntimeError(f"{member}: {d['ErrorNumber']:#x} {d['ErrorMessage']}")
        return d.get("Value")

    def meta(self):
        return json.loads(self.put("action", Action="rpi.get_last_frame_metadata", Parameters=""))

    def frame(self, mode, roi=None):
        self.put("readoutmode", ReadoutMode=mode)
        self.put("binx", BinX=1)
        self.put("biny", BinY=1)
        w, h = self.get("cameraxsize"), self.get("cameraysize")
        x, y, nx, ny = roi or (0, 0, w, h)
        self.put("startx", StartX=x)
        self.put("starty", StartY=y)
        self.put("numx", NumX=nx)
        self.put("numy", NumY=ny)
        return x, y, nx, ny

    def expose(self, duration, timeout_extra=60):
        """Vrací (pixely, hlavička, metadata, časy klienta)."""
        t_send = time.time()
        self.put("startexposure", Duration=duration, Light="true")
        t0 = time.monotonic()
        while not self.get("imageready"):
            if time.monotonic() - t0 > duration + timeout_extra:
                raise RuntimeError(f"ImageReady nepřišlo do {duration + timeout_extra:.0f} s")
            time.sleep(0.02 if duration < 2 else 0.2)
        wall = time.monotonic() - t0
        _, data = self.raw("imagearray", accept=ib.MIME)
        hd, px = ib.decode(data)
        return px, hd, self.meta(), {"t_send": t_send, "wall_s": round(wall, 3)}


def exp_ok(req_s, act_us):
    """Shoda expozice: do 1 % nebo do 150 µs (kvantizace na řádky senzoru)."""
    err = abs(act_us - req_s * 1e6)
    return err <= max(0.01 * req_s * 1e6, 150)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="Pi4-HQCam.local")
    ap.add_argument("--port", type=int, default=11111)
    ap.add_argument("--long", default="60,200,600", help="dlouhé expozice režimu 0 [s]")
    ap.add_argument("--skip", default="")
    a = ap.parse_args()
    skip = set(filter(None, a.skip.split(",")))
    cam = Cam(a.host, a.port)
    cam.put("connected", Connected="true")
    caps = json.loads(cam.put("action", Action="rpi.get_capabilities", Parameters=""))
    out = {"host": cam.base, "started_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "versions": caps.get("versions"), "tests": {}}
    fails = []

    def check(test, name, ok, detail):
        if not ok:
            fails.append(f"{test}: {name}: {detail}")
        return bool(ok)

    def run(test, fn):
        if test in skip:
            return
        t = time.monotonic()
        try:
            out["tests"][test] = fn()
        except Exception as e:  # noqa: BLE001 – test má doběhnout celý
            fails.append(f"{test}: výjimka {e!r}")
            out["tests"][test] = {"exception": repr(e)}
        out["tests"][test + "_s"] = round(time.monotonic() - t, 1)
        print(f"{test} hotovo ({out['tests'][test + '_s']} s), chyb zatím {len(fails)}", file=sys.stderr, flush=True)

    cam.put("gain", Gain=0)
    maxadu = cam.get("maxadu")
    modes = cam.get("readoutmodes")

    def one(test, mode, dur, roi=None):
        x, y, nx, ny = cam.frame(mode, roi)
        px, hd, m, tm = cam.expose(dur)
        start = dt.datetime.fromisoformat(m["start_utc"]).timestamp()
        led = cam.get("lastexposureduration")
        r = {"mode": mode, "requested_s": dur, "actual_us": m["exposure_us"],
             "error_us": round(m["exposure_us"] - dur * 1e6, 1), "last_exposure_duration_s": led,
             "gain": m["gain"], "stale_frames": m["stale_frames"], "frame_id": m["frame_id"],
             "start_minus_send_s": round(start - tm["t_send"], 3), "wall_s": tm["wall_s"],
             "shape": list(px.shape), "min": int(px.min()), "max": int(px.max()),
             "mean": round(float(px.mean()), 2), "sensor_c": m.get("sensor_temperature_c")}
        tag = f"mode {mode} {dur} s"
        check(test, tag, exp_ok(dur, m["exposure_us"]), f"skutečná {m['exposure_us']} µs")
        check(test, tag, abs(m["requested_exposure_us"] - dur * 1e6) < 1, f"požadavek v metadatech {m['requested_exposure_us']}")
        check(test, tag, abs(led * 1e6 - m["exposure_us"]) < 1, f"LastExposureDuration {led}")
        check(test, tag, list(px.shape) == [ny, nx], f"rozměr {px.shape}, čekáno {(ny, nx)}")
        check(test, tag, (hd["Dimension1"], hd["Dimension2"]) == (nx, ny), f"hlavička {hd['Dimension1']}×{hd['Dimension2']}")
        check(test, tag, m["roi"] == [x, y, nx, ny], f"roi v metadatech {m['roi']}")
        check(test, tag, 0 <= r["min"] and r["max"] <= maxadu, f"rozsah {r['min']}–{r['max']}")
        check(test, tag, 0 <= r["start_minus_send_s"] < 2.5, f"start − odeslání {r['start_minus_send_s']} s")
        check(test, tag, tm["wall_s"] < dur + 5 + 0.02 * dur, f"doba do ImageReady {tm['wall_s']} s")
        return r

    def test_a():
        rows = []
        longs = [float(v) for v in a.long.split(",") if v]
        for mode, durs in ((0, [0.00011, 0.001, 0.1, 1, 10] + longs), (1, [0.0001, 0.001, 1, 10])):
            if mode >= len(modes):
                continue
            for d in durs:
                rows.append(one("A", mode, d))
        ids = [r["frame_id"] for r in rows]
        check("A", "frame_id", all(b > a_ for a_, b in zip(ids, ids[1:])), f"nerostoucí {ids}")
        return rows

    def test_b():
        rows = []
        for mode in range(min(2, len(modes))):
            for dur, gain in ((10, 0), (0.001, 0), (10, 0), (0.01, 12), (0.01, 0), (2, 19), (0.001, 3)):
                cam.put("gain", Gain=gain)
                r = one("B", mode, dur)
                r["gain_index"] = gain
                check("B", f"mode {mode} {dur} s gain {gain}", abs(r["gain"] / caps["gains"][gain] - 1) < 0.01,
                      f"gain {r['gain']} ≠ {caps['gains'][gain]}")
                rows.append(r)
        cam.put("gain", Gain=0)
        return rows

    def test_c():
        rows = []
        cam.frame(0, (1000, 1000, 400, 300))
        for i, g in enumerate(caps["gains"]):
            cam.put("gain", Gain=i)
            px, hd, m, tm = cam.expose(0.01)
            rows.append({"index": i, "offered": g, "actual": m["gain"], "readback": cam.get("gain"),
                         "mean": round(float(px.mean()), 2)})
            check("C", f"gain {i}", abs(m["gain"] / g - 1) < 0.01 and rows[-1]["readback"] == i,
                  f"skutečný {m['gain']}, nabízený {g}, čtení {rows[-1]['readback']}")
        cam.put("gain", Gain=0)
        return rows

    def test_d():
        rows = []
        for mode in range(min(2, len(modes))):
            for roi in ((3, 5, 641, 479), (1, 1, 2, 2), None):
                rows.append(one("D", mode, 0.01, roi))
        return rows

    def test_e():
        rows = []
        for mode in range(min(2, len(modes))):
            cam.frame(mode)
            cam.put("startexposure", Duration=60, Light="true")
            time.sleep(3)
            st = cam.get("camerastate")
            t = time.monotonic()
            cam.put("abortexposure")
            while cam.get("camerastate") != 0:
                if time.monotonic() - t > 30:
                    break
                time.sleep(0.05)
            idle_s = round(time.monotonic() - t, 2)
            ready = cam.get("imageready")
            r = {"mode": mode, "state_during": st, "abort_to_idle_s": idle_s, "imageready_after_abort": ready}
            check("E", f"mode {mode}", st == 2, f"stav během expozice {st}")
            check("E", f"mode {mode}", idle_s < 15, f"abort → Idle {idle_s} s")
            check("E", f"mode {mode}", ready is False, "ImageReady po abortu")
            r["next"] = one("E", mode, 0.1)
            rows.append(r)
        return rows

    def test_f():
        rows = {}
        cam.frame(0)
        d = cam.call("startexposure", Duration=cam.get("exposuremax") + 1, Light="true")
        rows["over_max"] = d["ErrorNumber"]
        check("F", "expozice nad limit", d["ErrorNumber"] == 0x401, hex(d["ErrorNumber"]))
        d = cam.call("startexposure", Duration=-1, Light="true")
        rows["negative"] = d["ErrorNumber"]
        check("F", "záporná expozice", d["ErrorNumber"] == 0x401, hex(d["ErrorNumber"]))
        cam.call("numx", NumX=cam.get("cameraxsize") + 1)
        d = cam.call("startexposure", Duration=0.01, Light="true")
        rows["roi_out"] = d["ErrorNumber"]
        check("F", "výřez mimo senzor", d["ErrorNumber"] != 0, hex(d["ErrorNumber"]))
        cam.frame(0)
        rows["state_after"] = cam.get("camerastate")
        check("F", "stav po chybách", rows["state_after"] == 0, str(rows["state_after"]))
        rows["after"] = one("F", 0, 0.01)
        return rows

    for name, fn in (("F", test_f), ("D", test_d), ("C", test_c), ("E", test_e), ("B", test_b), ("A", test_a)):
        run(name, fn)
    cam.frame(0)
    cam.put("gain", Gain=0)
    out["failures"] = fails
    out["ok"] = not fails
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
