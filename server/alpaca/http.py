"""Falcon application: Alpaca Device API v1, Management API and /setup (structure after AlpycaDevice)."""
from __future__ import annotations

import html
import json
import logging
import os
import socket
import time

import falcon

from server import diagnostics, imagebytes
from server import settings as settings_mod
from server.jsonimage import imagearray_json_response

from .camera import AscomCamera, ImagePayload
from .common import (AlpacaError, BadRequest, DriverError, Params, envelope, next_server_transaction_id,
                     send_bad_request, send_json)

IMAGE_MEMBERS = ("imagearray", "imagearrayvariant")

log = logging.getLogger("rpihq.alpaca")


def _password_command() -> str:
    """Password-setting command matching the running server (systemd service vs. manual start)."""
    if os.environ.get("RPIHQ_STATE_DIR"):
        return "sudo /opt/rpihq-alpaca/system/set-password.sh"
    return "echo 'password' | .venv/bin/python -m server.app --set-password-stdin"


DEVICE_TYPE = "camera"
DEVICE_NUMBER = 0


def _begin(req, resp):
    """Load parameters and the transaction ID; on a protocol error respond 400 and return None."""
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
            return send_bad_request(resp, f"unknown device type {devtype!r}")
        if devnum != str(DEVICE_NUMBER):
            return send_bad_request(resp, f"unknown device number {devnum!r}")
        if member != member.lower():
            return send_bad_request(resp, f"member {member!r} must be lower case")
        binary = (req.method == "GET" and member in IMAGE_MEMBERS
                  and imagebytes.accepts_imagebytes(req.get_header("Accept")))
        try:
            value, found = self.device.dispatch(req.method, member, params)
            if not found:
                return send_bad_request(resp, f"{req.method} {member} is not a member of the Camera interface")
        except BadRequest as e:
            return send_bad_request(resp, str(e))
        except AlpacaError as e:
            # errors always as JSON, even if the client accepts ImageBytes – see server/imagebytes.py
            return send_json(resp, envelope(ctid, e, **({"Value": None} if req.method == "GET" else {})))
        except Exception as e:  # noqa: BLE001
            log.exception("error in %s %s", req.method, member)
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
        if req.method == "GET" or value is not None:   # PUT with a result: Action, Command*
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
            return send_bad_request(resp, f"unknown management request {what!r}")
        send_json(resp, envelope(ctid, Value=value))


class SetupResource:
    def __init__(self, device: AscomCamera, server_info: dict, port: int, cfg=None):
        self.device = device
        self.server_info = server_info
        self.port = port
        self.cfg = cfg

    def on_get(self, req, resp, **_):
        s = self.device.worker.snapshot()
        info = s.info
        rows = [
            ("Server", f"{self.server_info['ServerName']} {self.server_info['ManufacturerVersion']}"),
            ("Device", f"{self.device.name} (camera/0, UUID {self.device.unique_id})"),
            ("State", s.state.value + (f" – {s.error}" if s.error else "")),
            ("Backend", info.backend if info else "–"),
            ("Versions", ", ".join(f"{k} {v}" for k, v in (info.versions.items() if info else []))),
            ("Modes", ", ".join(m.id for m in info.sensor.modes) if info else "–"),
            ("Sensor temperature", f"{s.temperature_c} °C" if s.temperature_c is not None else "–"),
            ("Frames", str(s.frames_completed)),
            ("Hostname", f"{socket.gethostname()}.local"),
            ("Addresses", ", ".join(f"{k} {', '.join(v['ipv4'])}" for k, v in diagnostics.interfaces().items()
                                 if v["ipv4"] and k != "lo") or "–"),
            ("Port", str(self.port)),
        ]
        ts = self.device.timesync.status()
        mode = {"ntp": "NTP synchronized", "client-offset": "correction from client",
                "unsynchronized": "NOT SYNCHRONIZED"}[ts["mode"]]
        off = ts["client_offset"]
        rows.append(("Time", f"{mode}; server {ts['server_utc'][:23]} UTC"
                     + (f"; correction {off['offset_s']:+.3f} s ± {off['uncertainty_s'] * 1000:.0f} ms"
                        f" ({off['source']}, {off['age_s']:.0f} s ago)" if off else "")))
        thr = diagnostics.throttled()
        if thr is not None:
            rows.append(("Power", f"{thr['raw']} " + (", ".join(thr["flags"]) or "OK")))
        body = "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(v)}</td></tr>" for k, v in rows)
        resp.content_type = "text/html; charset=utf-8"
        resp.text = (
            "<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            "<title>rpihq-alpaca</title><style>body{font-family:sans-serif;margin:1.5em;max-width:50em}"
            "th{text-align:left;padding-right:1em;vertical-align:top}td,th{padding:.25em}"
            "button{font-size:1em;padding:.4em .8em}</style>"
            f"<h1>RPi HQ Camera – Alpaca</h1><table>{body}</table>"
            "<h2>Time</h2><p>Without NTP (USB gadget, hotspot in the field) set the time from this computer – "
            "the correction is used for LastExposureStartTime. The system clock is not changed.</p>"
            "<button id=sync>Synchronize time from this computer</button> <span id=out></span>"
            f"<script>{_SYNC_JS}</script>"
            + self._settings_html(req.get_param("msg"))
            + "<p><a href='/api/rpihq/diagnostics'>Diagnostics (JSON)</a></p></html>")

    def _settings_html(self, msg: str | None) -> str:
        cfg = self.cfg
        if cfg is None:
            return ""
        settings_mod.refresh_password(cfg)
        h = ["<h2>Settings</h2>"]
        if msg:
            h.append(f"<p><b>{html.escape(msg)}</b></p>")
        if not cfg.password_hash:
            h.append("<p><b>Settings are read-only (fields cannot be changed) until a password is set.</b> "
                     "Set it on the RPi (over ssh) and reload the page:<br>"
                     f"<code>{html.escape(_password_command())}</code></p>")
        cur = {"name": cfg.name, "location": cfg.location, "profile": cfg.profile,
               "discovery": cfg.discovery, "max_exposure_s": cfg.max_exposure_s}
        ov = settings_mod.read_overlay(cfg.overlay_path) if cfg.overlay_path else {}
        for key, (sec, k, *_x) in settings_mod.EDITABLE.items():
            if k in ov.get(sec, {}):
                cur[key] = ov[sec][k]
        dis = "" if cfg.password_hash else " disabled"
        h.append("<form method=post action='/setup/settings'><input type=hidden name=_submitted value=1><table>")
        for key, (_s, _k, typ, label, restart) in settings_mod.EDITABLE.items():
            v = cur.get(key, "")
            if typ is bool:
                inp = f"<input type=checkbox name={key}{' checked' if v else ''}{dis}>"
            else:
                inp = f"<input name={key} value='{html.escape(str(v), quote=True)}' size=30{dis}>"
            h.append(f"<tr><th>{html.escape(label)}{' *' if restart else ''}</th><td>{inp}</td></tr>")
        h.append(f"</table><button{dis}>Save</button> <small>* takes effect after a server restart; "
                 f"current profile: {html.escape(cfg.profile)}</small></form>")
        wifi = settings_mod.wifi_profiles()
        if wifi:
            h.append("<h2>WiFi</h2><form method=post action='/setup/network'><table>")
            for p in wifi:
                n = html.escape(p["name"], quote=True)
                act = "down" if p["active"] else "up"
                h.append(f"<tr><td>{n}</td><td>{'active' if p['active'] else ''}</td><td>"
                         f"<button name=conn value='{act}:{n}'{dis}>{'Disconnect' if p['active'] else 'Connect'}"
                         f"</button></td></tr>")
            h.append("</table></form><p><small>Switching the network may interrupt the connection to this page.</small></p>")
        return "".join(h)


def _auth_ok(req, cfg) -> bool:
    if cfg is not None:
        settings_mod.refresh_password(cfg)
    return cfg is not None and settings_mod.check_basic_auth(req.get_header("Authorization"), cfg.password_hash)


def _deny(resp, cfg):
    if cfg is not None:
        settings_mod.refresh_password(cfg)
    if cfg is None or not cfg.password_hash:
        resp.status = falcon.HTTP_403
        resp.content_type = "text/plain; charset=utf-8"
        resp.text = "web settings are not enabled – set a password (--set-password-stdin)"
    else:
        resp.status = falcon.HTTP_401
        resp.set_header("WWW-Authenticate", 'Basic realm="rpihq-alpaca", charset="UTF-8"')
        resp.content_type = "text/plain; charset=utf-8"
        resp.text = "password required"


class SettingsResource:
    """POST /setup/settings – saves the form to web.toml (changes take effect after a restart)."""

    def __init__(self, cfg):
        self.cfg = cfg

    def on_post(self, req, resp):
        if not _auth_ok(req, self.cfg):
            return _deny(resp, self.cfg)
        from server import config as config_mod
        form = req.get_media(default_when_empty={}) or {}
        ov, errors = settings_mod.apply_form(settings_mod.read_overlay(self.cfg.overlay_path), form,
                                             config_mod.profile_names())
        if errors:
            msg = "Not saved: " + "; ".join(errors)
        else:
            settings_mod.write_overlay(self.cfg.overlay_path, ov)
            msg = "Saved – takes effect after a server restart"
            log.info("web settings saved to %s", self.cfg.overlay_path)
        raise falcon.HTTPSeeOther("/setup?" + falcon.util.uri.encode_value("msg") + "=" +
                                  falcon.util.uri.encode_value(msg))


class NetworkResource:
    """POST /setup/network conn=up:<profile>|down:<profile> – only existing NM WiFi profiles."""

    def __init__(self, cfg):
        self.cfg = cfg

    def on_post(self, req, resp):
        if not _auth_ok(req, self.cfg):
            return _deny(resp, self.cfg)
        form = req.get_media(default_when_empty={}) or {}
        action, _, name = str(form.get("conn", "")).partition(":")
        ok, out = settings_mod.wifi_action(action, name)
        log.info("WiFi %s %s: %s %s", action, name, ok, out)
        msg = f"WiFi {action} {name}: {'OK' if ok else 'error'} {out}"
        raise falcon.HTTPSeeOther("/setup?msg=" + falcon.util.uri.encode_value(msg[:300]))


# Offset measurement: 8× GET of the server time, the sample with the smallest RTT is chosen,
# offset = midpoint of the client interval − server time; the result is PUT to the server.
_SYNC_JS = """
document.getElementById('sync').onclick = async () => {
  const out = document.getElementById('out'); out.textContent = 'measuring…';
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
  out.textContent = r.ok ? `correction ${best.off.toFixed(3)} s (RTT ${(best.rtt*1000).toFixed(0)} ms), mode ${j.mode}`
                         : `error: ${JSON.stringify(j)}`;
};
"""


class TimeResource:
    """/api/rpihq/time – GET server time and state, PUT correction (offset_s, rtt_s, source), DELETE clear."""

    def __init__(self, device: AscomCamera, cfg=None):
        self.ts = device.timesync
        self.cfg = cfg

    def _guard(self, req, resp) -> bool:
        """With a password set, time correction requires login; without a password it is open (field use)."""
        if self.cfg is not None:
            settings_mod.refresh_password(self.cfg)
        if self.cfg is not None and self.cfg.password_hash and not _auth_ok(req, self.cfg):
            _deny(resp, self.cfg)
            return False
        return True

    def on_get(self, req, resp):
        _send_plain_json(resp, {"server_time_unix": time.time(), **self.ts.status()})

    def on_put(self, req, resp):
        if not self._guard(req, resp):
            return
        form = req.get_media(default_when_empty={}) if req.content_length else {}
        try:
            off = float(form["offset_s"])
            rtt = float(form.get("rtt_s", 0))
            src = str(form.get("source", "client"))[:60] + f" {req.remote_addr}"
            self.ts.set_offset(off, rtt, src)
        except (KeyError, ValueError, TypeError) as e:
            resp.status = falcon.HTTP_400
            return _send_plain_json(resp, {"error": f"invalid correction: {e}"}, status=falcon.HTTP_400)
        log.info("time correction %+.3f s (RTT %.0f ms) from %s", off, rtt * 1000, src)
        _send_plain_json(resp, self.ts.status())

    def on_delete(self, req, resp):
        if not self._guard(req, resp):
            return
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


def create_app(device: AscomCamera, server_info: dict, port: int, block_bytes: int = 1 << 20,
               cfg=None) -> falcon.App:
    app = falcon.App()
    app.req_options.strip_url_path_trailing_slash = True
    app.add_route("/api/v1/{devtype}/{devnum}/{member}", DeviceResource(device, block_bytes))
    mgmt = ManagementResource(server_info, device)
    app.add_route("/management/{what}", mgmt)
    app.add_route("/management/v1/{sub}", _Sub(mgmt))
    setup = SetupResource(device, server_info, port, cfg)
    app.add_route("/", setup)
    app.add_route("/setup", setup)
    app.add_route("/setup/v1/{devtype}/{devnum}/setup", setup)
    app.add_route("/api/rpihq/time", TimeResource(device, cfg))
    app.add_route("/setup/settings", SettingsResource(cfg))
    app.add_route("/setup/network", NetworkResource(cfg))
    app.add_route("/api/rpihq/diagnostics", DiagnosticsResource(device))
    return app


class _Sub:
    def __init__(self, mgmt: ManagementResource):
        self.mgmt = mgmt

    def on_get(self, req, resp, sub):
        self.mgmt.on_get(req, resp, "v1/" + sub)
