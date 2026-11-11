"""F8: operational robustness – exposure watchdog, sd_notify, restart after a profile change, request limit."""
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from camera.backend import SIM, BackendSpec
from camera.raw import Roi
from camera.worker import CameraWorker, State
from server import sdnotify

SMALL = "1332x990_12bit"


class ExposureWatchdogTest(unittest.TestCase):
    def test_hung_exposure_is_aborted_and_camera_recovers(self):
        w = CameraWorker(BackendSpec(SIM, {"include_probed": True, "faults": {"hang_on": [1]}, "open_s": 0.05}),
                         allow_unverified=True, exposure_grace_s=0.5)
        w.connect(timeout=30)
        try:
            pid = w.child_pid()
            fid = w.start_exposure(200_000, 1.0, mode_id=SMALL, roi=Roi(0, 0, 8, 8))
            t0 = time.monotonic()
            with self.assertRaises(RuntimeError):
                w.wait_frame(fid, 10)
            self.assertLess(time.monotonic() - t0, 4)
            s = w.snapshot()
            self.assertEqual(s.state, State.ERROR)
            self.assertIn("did not arrive", s.error)
            w.wait_state(lambda s: not s.restarting, 30)
            self.assertNotEqual(w.child_pid(), pid)
            rec = w.wait_frame(w.start_exposure(1000, 1.0, mode_id=SMALL, roi=Roi(0, 0, 8, 8)), 10)
            self.assertEqual(rec.frame_id, 2)
            self.assertEqual(w.snapshot().state, State.IDLE)
        finally:
            w.disconnect()


class SdNotifyTest(unittest.TestCase):
    def test_notify_and_watchdog(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "notify")
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            srv.bind(path)
            srv.settimeout(3)
            try:
                with mock.patch.dict(os.environ, {"NOTIFY_SOCKET": path, "WATCHDOG_USEC": "2000000",
                                                  "WATCHDOG_PID": str(os.getpid())}):
                    self.assertTrue(sdnotify.notify("READY=1"))
                    self.assertEqual(srv.recv(100), b"READY=1")
                    self.assertEqual(sdnotify.watchdog_interval_s(), 2.0)
                    state = {"ok": True}
                    wd = sdnotify.Watchdog(lambda: (state["ok"], "x"), 2.0)
                    wd.start()
                    self.assertEqual(srv.recv(100), b"WATCHDOG=1")
                    state["ok"] = False
                    srv.settimeout(1.5)
                    with self.assertRaises(socket.timeout):     # unhealthy → no WATCHDOG
                        while True:
                            srv.recv(100)
                    wd.stop.set()
                with mock.patch.dict(os.environ, {}, clear=True):
                    self.assertFalse(sdnotify.notify("READY=1"))
                    self.assertIsNone(sdnotify.watchdog_interval_s())
            finally:
                srv.close()


class ApplyProfileTest(unittest.TestCase):
    def test_apply_profile(self):
        from server.alpaca.camera import AscomCamera
        from server.alpaca.common import InvalidOperation, InvalidValue, Params
        from server import settings as st
        w = CameraWorker(BackendSpec(SIM, {"open_s": 0.05}))
        dev = AscomCamera(w)
        w.connect(timeout=30)
        try:
            with tempfile.TemporaryDirectory() as d:
                act = lambda prof: dev.dispatch("PUT", "action", Params(
                    {"Action": "rpi.apply_profile", "Parameters": '{"profile": "%s"}' % prof}, True))
                with self.assertRaises(InvalidOperation):
                    act("zero2")                                      # without overlay / restart
                dev.overlay_path = Path(d) / "web.toml"
                calls = []
                dev.request_restart = calls.append
                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("INVOCATION_ID", None)
                    os.environ.pop("NOTIFY_SOCKET", None)
                    with self.assertRaises(InvalidOperation):
                        act("zero2")                                  # outside systemd
                    os.environ["INVOCATION_ID"] = "test"
                    with self.assertRaises(InvalidValue):
                        act("nonexistent")
                    act("zero2")
                self.assertEqual(calls, ["profile zero2"])
                self.assertEqual(st.read_overlay(dev.overlay_path)["server"]["profile"], "zero2")
        finally:
            w.disconnect()


class ConcurrencyLimitTest(unittest.TestCase):
    def test_max_concurrent(self):
        from wsgiref.simple_server import make_server
        from server.app import QuietHandler, ThreadingWSGIServer
        active, peak, lock = [0], [0], threading.Lock()

        def app(environ, start):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            time.sleep(0.3)
            with lock:
                active[0] -= 1
            start("200 OK", [("Content-Type", "text/plain")])
            return [b"ok"]

        class Small(ThreadingWSGIServer):
            max_concurrent = 2

        httpd = make_server("127.0.0.1", 0, app, server_class=Small, handler_class=QuietHandler)
        t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()
        try:
            url = f"http://127.0.0.1:{httpd.server_port}/"
            res = []
            th = [threading.Thread(target=lambda: res.append(urllib.request.urlopen(url, timeout=10).read()))
                  for _ in range(6)]
            for x in th:
                x.start()
            for x in th:
                x.join()
            self.assertEqual(res, [b"ok"] * 6)
            self.assertEqual(peak[0], 2)
            r = urllib.request.urlopen(url, timeout=10)
            self.assertEqual(r.headers["Connection"], "close")
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
