"""Falcon aplikace: Alpaca Device API v1, Management API a /setup (struktura dle AlpycaDevice)."""
from __future__ import annotations

import html
import json
import logging
import socket
import time

import falcon

from server import diagnostics, imagebytes
from server.jsonimage import imagearray_json_response

from .camera import AscomCamera, ImagePayload
from .common import (AlpacaError, BadRequest, DriverError, Params, envelope, next_server_transaction_id,
                     send_bad_request, send_json)

IMAGE_MEMBERS = ("imagearray", "imagearrayvariant")

log = logging.getLogger("rpihq.alpaca")

DEVICE_TYPE = "camera"
DEVICE_NUMBER = 0


def _begin(req, resp):
    """Načte parametry a transakční ID; při chybě protokolu odpoví 400 a vrátí None."""
    try:
        params = Params.from_request(req)
        _, ctid = params.transaction()
        return params, ctid
    except BadRequest as e:
        send_bad_request(resp, str(e))
        return None


class DeviceResource:
    def __init__(self, device: AscomCamera, block_bytes: int):
        self.device = device
        self.block_bytes = block_bytes

    def on_get(self, req, resp, devtype, devnum, member):
        self._handle(req, resp, devtype, devnum, member)

    def on_put(self, req, resp, devtype, devnum, member):
        self._handle(req, resp, devtype, devnum, member)

    def _handle(self, req, resp, devtype, devnum, member):
        begun = _begin(req, resp)
        if begun is None:
            return
        params, ctid = begun
        if devtype.lower() != DEVICE_TYPE or devtype != devtype.lower():
            return send_bad_request(resp, f"neznámý typ zařízení {devtype!r}")
        if devnum != str(DEVICE_NUMBER):
            return send_bad_request(resp, f"neznámé číslo zařízení {devnum!r}")
        if member != member.lower():
            return send_bad_request(resp, f"člen {member!r} musí být malými písmeny")
        binary = (req.method == "GET" and member in IMAGE_MEMBERS
                  and imagebytes.accepts_imagebytes(req.get_header("Accept")))
        try:
            value, found = self.device.dispatch(req.method, member, params)
            if not found:
                return send_bad_request(resp, f"{req.method} {member} není člen rozhraní Camera")
        except BadRequest as e:
            return send_bad_request(resp, str(e))
        except AlpacaError as e:
            # chyby vždy jako JSON, i když klient přijímá ImageBytes – viz server/imagebytes.py
            return send_json(resp, envelope(ctid, e, **({"Value": None} if req.method == "GET" else {})))
        except Exception as e:  # noqa: BLE001
            log.exception("chyba v %s %s", req.method, member)
            return send_json(resp, envelope(ctid, DriverError(f"{type(e).__name__}: {e}")))
        if isinstance(value, ImagePayload) and binary:
            length, stream = imagebytes.image_response(value.frame.pixels, ctid, next_server_transaction_id(),
                                                       self.block_bytes)
            resp.status = falcon.HTTP_200
            resp.content_type = imagebytes.MIME
            resp.content_length = length
            resp.stream = stream
            return
        if isinstance(value, ImagePayload):
            tail = envelope(ctid)
            length, stream = imagearray_json_response(value.frame.pixels, tail, self.block_bytes)
            resp.status = falcon.HTTP_200
            resp.content_type = "application/json; charset=utf-8"
            resp.content_length = length
            resp.stream = stream
            return
        if req.method == "GET" or value is not None:   # PUT s výsledkem: Action, Command*
            send_json(resp, envelope(ctid, Value=value))
        else:
            send_json(resp, envelope(ctid))


class ManagementResource:
    def __init__(self, server_info: dict, device: AscomCamera):
        self.server_info = server_info
        self.device = device

    def on_get(self, req, resp, what):
        begun = _begin(req, resp)
        if begun is None:
            return
        _, ctid = begun
        if what == "apiversions":
            value = [1]
        elif what == "v1/description":
            value = self.server_info
        elif what == "v1/configureddevices":
            value = [{"DeviceName": self.device.name, "DeviceType": "Camera",
                      "DeviceNumber": DEVICE_NUMBER, "UniqueID": self.device.unique_id}]
        else:
            return send_bad_request(resp, f"neznámý management požadavek {what!r}")
        send_json(resp, envelope(ctid, Value=value))


class SetupResource:
    def __init__(self, device: AscomCamera, server_info: dict, port: int):
        self.device = device
        self.server_info = server_info
        self.port = port

    def on_get(self, req, resp, **_):
        s = self.device.worker.snapshot()
        info = s.info
        rows = [
            ("Server", f"{self.server_info['ServerName']} {self.server_info['ManufacturerVersion']}"),
            ("Zařízení", f"{self.device.name} (camera/0, UUID {self.device.unique_id})"),
            ("Stav", s.state.value + (f" – {s.error}" if s.error else "")),
            ("Backend", info.backend if info else "–"),
            ("Verze", ", ".join(f"{k} {v}" for k, v in (info.versions.items() if info else []))),
            ("Režimy", ", ".join(m.id for m in info.sensor.modes) if info else "–"),
            ("Teplota senzoru", f"{s.temperature_c} °C" if s.temperature_c is not None else "–"),
            ("Snímků", str(s.frames_completed)),
            ("Hostname", f"{socket.gethostname()}.local"),
            ("Adresy", ", ".join(f"{k} {', '.join(v['ipv4'])}" for k, v in diagnostics.interfaces().items()
                                 if v["ipv4"] and k != "lo") or "–"),
            ("Port", str(self.port)),
        ]
        ts = self.device.timesync.status()
        mode = {"ntp": "NTP synchronizováno", "client-offset": "korekce z klienta",
                "unsynchronized": "NESYNCHRONIZOVÁNO"}[ts["mode"]]
        off = ts["client_offset"]
        rows.append(("Čas", f"{mode}; server {ts['server_utc'][:23]} UTC"
                     + (f"; korekce {off['offset_s']:+.3f} s ± {off['uncertainty_s'] * 1000:.0f} ms"
                        f" ({off['source']}, před {off['age_s']:.0f} s)" if off else "")))
        thr = diagnostics.throttled()
        if thr is not None:
            rows.append(("Napájení", f"{thr['raw']} " + (", ".join(thr["flags"]) or "OK")))
        body = "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(v)}</td></tr>" for k, v in rows)
        resp.content_type = "text/html; charset=utf-8"
        resp.text = (
            "<!doctype html><html lang=cs><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            "<title>rpihq-alpaca</title><style>body{font-family:sans-serif;margin:1.5em;max-width:50em}"
            "th{text-align:left;padding-right:1em;vertical-align:top}td,th{padding:.25em}"
            "button{font-size:1em;padding:.4em .8em}</style>"
            f"<h1>RPi HQ Camera – Alpaca</h1><table>{body}</table>"
            "<h2>Čas</h2><p>Bez NTP (USB gadget, hotspot v terénu) nastavte čas podle tohoto počítače – "
            "korekce se použije pro LastExposureStartTime. Systémové hodiny se nemění.</p>"
            "<button id=sync>Synchronizovat čas z tohoto počítače</button> <span id=out></span>"
            f"<script>{_SYNC_JS}</script>"
            "<p><a href='/api/rpihq/diagnostics'>Diagnostika (JSON)</a></p></html>")


# Měření odchylky: 8× GET serverového času, vybere se vzorek s nejmenším RTT,
# odchylka = střed intervalu klienta − čas serveru; výsledek PUT na server.
_SYNC_JS = """
document.getElementById('sync').onclick = async () => {
  const out = document.getElementById('out'); out.textContent = 'měřím…';
  let best = null;
  for (let i = 0; i < 8; i++) {
    const t0 = Date.now();
    const r = await fetch('/api/rpihq/time', {cache: 'no-store'});
    const j = await r.json(); const t1 = Date.now();
    const s = {rtt: (t1 - t0) / 1000, off: (t0 + t1) / 2000 - j.server_time_unix};
    if (!best || s.rtt < best.rtt) best = s;
  }
  const body = new URLSearchParams({offset_s: best.off, rtt_s: best.rtt, source: 'setup-page'});
  const r = await fetch('/api/rpihq/time', {method: 'PUT', body});
  const j = await r.json();
  out.textContent = r.ok ? `korekce ${best.off.toFixed(3)} s (RTT ${(best.rtt*1000).toFixed(0)} ms), režim ${j.mode}`
                         : `chyba: ${JSON.stringify(j)}`;
};
"""


class TimeResource:
    """/api/rpihq/time – GET čas serveru a stav, PUT korekce (offset_s, rtt_s, source), DELETE zrušení."""

    def __init__(self, device: AscomCamera):
        self.ts = device.timesync

    def on_get(self, req, resp):
        _send_plain_json(resp, {"server_time_unix": time.time(), **self.ts.status()})

    def on_put(self, req, resp):
        form = req.get_media(default_when_empty={}) if req.content_length else {}
        try:
            off = float(form["offset_s"])
            rtt = float(form.get("rtt_s", 0))
            src = str(form.get("source", "client"))[:60] + f" {req.remote_addr}"
            self.ts.set_offset(off, rtt, src)
        except (KeyError, ValueError, TypeError) as e:
            resp.status = falcon.HTTP_400
            return _send_plain_json(resp, {"error": f"neplatná korekce: {e}"}, status=falcon.HTTP_400)
        log.info("korekce času %+.3f s (RTT %.0f ms) od %s", off, rtt * 1000, src)
        _send_plain_json(resp, self.ts.status())

    def on_delete(self, req, resp):
        self.ts.clear_offset()
        _send_plain_json(resp, self.ts.status())


class DiagnosticsResource:
    def __init__(self, device: AscomCamera):
        self.device = device

    def on_get(self, req, resp):
        _send_plain_json(resp, diagnostics.collect(self.device.worker, self.device.timesync))


def _send_plain_json(resp, body, status=falcon.HTTP_200):
    resp.status = status
    resp.content_type = "application/json; charset=utf-8"
    resp.text = json.dumps(body, ensure_ascii=False, default=str)


def create_app(device: AscomCamera, server_info: dict, port: int, block_bytes: int = 1 << 20) -> falcon.App:
    app = falcon.App()
    app.req_options.strip_url_path_trailing_slash = True
    app.add_route("/api/v1/{devtype}/{devnum}/{member}", DeviceResource(device, block_bytes))
    mgmt = ManagementResource(server_info, device)
    app.add_route("/management/{what}", mgmt)
    app.add_route("/management/v1/{sub}", _Sub(mgmt))
    setup = SetupResource(device, server_info, port)
    app.add_route("/", setup)
    app.add_route("/setup", setup)
    app.add_route("/setup/v1/{devtype}/{devnum}/setup", setup)
    app.add_route("/api/rpihq/time", TimeResource(device))
    app.add_route("/api/rpihq/diagnostics", DiagnosticsResource(device))
    return app


class _Sub:
    def __init__(self, mgmt: ManagementResource):
        self.mgmt = mgmt

    def on_get(self, req, resp, sub):
        self.mgmt.on_get(req, resp, "v1/" + sub)
