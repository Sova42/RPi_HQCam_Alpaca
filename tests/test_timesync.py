"""F5: time synchronization – NTP state, correction from the client, use in LastExposureStartTime, endpoints."""
import time
import unittest
from datetime import datetime, timedelta, timezone

from server.timesync import TimeSync

try:
    import falcon.testing as ft
except ImportError:  # pragma: no cover
    ft = None


def fake(synced: bool):
    def run(cmd):
        if cmd[0] == "timedatectl" and cmd[1] == "show":
            return f"NTP=yes\nNTPSynchronized={'yes' if synced else 'no'}\nCanNTP=yes\n"
        return None
    return run


class TimeSyncTest(unittest.TestCase):
    def test_unsynchronized_uses_client_offset(self):
        ts = TimeSync(runner=fake(False), cache_s=0)
        self.assertEqual(ts.status()["mode"], "unsynchronized")
        self.assertEqual(ts.active_offset_s(), 0.0)
        ts.set_offset(3600.25, 0.004, "test")
        st = ts.status()
        self.assertEqual(st["mode"], "client-offset")
        self.assertEqual(st["applied_offset_s"], 3600.25)
        self.assertAlmostEqual(st["client_offset"]["uncertainty_s"], 0.002)
        dt = datetime(2026, 11, 9, 12, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(ts.correct(dt), dt + timedelta(seconds=3600.25))
        ts.clear_offset()
        self.assertEqual(ts.correct(dt), dt)

    def test_ntp_wins_over_offset(self):
        ts = TimeSync(runner=fake(True), cache_s=0)
        ts.set_offset(10.0, 0.01, "test")
        st = ts.status()
        self.assertEqual((st["mode"], st["applied_offset_s"]), ("ntp", 0.0))
        self.assertIsNotNone(st["client_offset"])   # stored, just not applied

    def test_rejects_nonsense(self):
        ts = TimeSync(runner=fake(False))
        for off, rtt in ((float("nan"), 0.0), (1e12, 0.0), (1.0, -1.0), (1.0, 100.0)):
            with self.assertRaises(ValueError):
                ts.set_offset(off, rtt, "x")


@unittest.skipIf(ft is None, "falcon is not installed")
class TimeEndpointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from camera.backend import SIM, BackendSpec
        from camera.worker import CameraWorker
        from server.alpaca.camera import AscomCamera
        from server.alpaca.http import create_app
        cls.worker = CameraWorker(BackendSpec(SIM, {"open_s": 0.05, "read_s": 0.01}))
        cls.ts = TimeSync(runner=fake(False), cache_s=0)
        cls.dev = AscomCamera(cls.worker, timesync=cls.ts)
        info = {"ServerName": "x", "Manufacturer": "x", "ManufacturerVersion": "0", "Location": ""}
        cls.c = ft.TestClient(create_app(cls.dev, info, 11111))

    @classmethod
    def tearDownClass(cls):
        cls.worker.disconnect()

    def put(self, path, body):
        return self.c.simulate_put(path, body=body, headers={"Content-Type": "application/x-www-form-urlencoded"})

    def test_time_roundtrip_and_exposure_start(self):
        r = self.c.simulate_get("/api/rpihq/time")
        self.assertAlmostEqual(r.json["server_time_unix"], time.time(), delta=1)
        self.assertEqual(self.put("/api/rpihq/time", "offset_s=x").status_code, 400)
        r = self.put("/api/rpihq/time", "offset_s=-120.5&rtt_s=0.006&source=test")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json["mode"], "client-offset")
        base = "/api/v1/camera/0/"
        self.put(base + "connected", "Connected=true")
        self.put(base + "numx", "NumX=8")
        self.put(base + "numy", "NumY=8")
        self.put(base + "startexposure", "Duration=0.01&Light=true")
        while not self.c.simulate_get(base + "imageready").json["Value"]:
            time.sleep(0.02)
        st = datetime.strptime(self.c.simulate_get(base + "lastexposurestarttime").json["Value"],
                               "%Y-%m-%dT%H:%M:%S.%f").replace(tzinfo=timezone.utc)
        raw = self.worker.snapshot().last_frame.start_utc
        self.assertAlmostEqual((st - raw).total_seconds(), -120.5, delta=0.002)
        ds = {i["Name"]: i["Value"] for i in self.c.simulate_get(base + "devicestate").json["Value"]}
        stamp = datetime.strptime(ds["TimeStamp"], "%Y-%m-%dT%H:%M:%S.%f").replace(tzinfo=timezone.utc)
        self.assertAlmostEqual((stamp - datetime.now(timezone.utc)).total_seconds(), -120.5, delta=1)
        self.assertIn("correction", self.c.simulate_get("/setup").text)
        self.assertEqual(self.c.simulate_delete("/api/rpihq/time").json["mode"], "unsynchronized")
        self.put(base + "numx", "NumX=4056")
        self.put(base + "numy", "NumY=3040")

    def test_diagnostics(self):
        d = self.c.simulate_get("/api/rpihq/diagnostics").json
        for k in ("hostname", "uptime_s", "cpu_temperature_c", "memory_kb", "rss_kb", "network", "time", "camera"):
            self.assertIn(k, d)
        self.assertIn(d["time"]["mode"], ("ntp", "client-offset", "unsynchronized"))


if __name__ == "__main__":
    unittest.main()
