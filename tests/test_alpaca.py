"""Protokolové testy Alpaca serveru (falcon.testing) proti simulátoru."""
import json
import time
import unittest
from datetime import datetime

import numpy as np

try:
    import falcon.testing as ft
except ImportError:  # pragma: no cover
    ft = None

if ft is not None:
    from camera.backend import SIM, BackendSpec
    from camera.sim import synth_image
    from camera.raw import Roi
    from camera.worker import CameraWorker
    from server.alpaca.camera import AscomCamera
    from server.alpaca.http import create_app

BASE = "/api/v1/camera/0/"
FORM = {"Content-Type": "application/x-www-form-urlencoded"}


@unittest.skipIf(ft is None, "falcon není nainstalován")
class AlpacaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = BackendSpec(SIM, {"include_probed": False, "open_s": 0.05, "read_s": 0.01})
        cls.worker = CameraWorker(spec)
        cls.dev = AscomCamera(cls.worker, unique_id="test-uuid")
        info = {"ServerName": "rpihq-alpaca", "Manufacturer": "t", "ManufacturerVersion": "0", "Location": ""}
        cls.client = ft.TestClient(create_app(cls.dev, info, 11111))

    @classmethod
    def tearDownClass(cls):
        cls.worker.disconnect()

    def setUp(self):
        self.connect(True)

    # pomocné
    def get(self, member, **q):
        r = self.client.simulate_get(BASE + member, params=q or None)
        return r

    def put(self, member, **form):
        body = "&".join(f"{k}={v}" for k, v in form.items())
        return self.client.simulate_put(BASE + member, body=body, headers=FORM)

    def ok(self, r):
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json
        self.assertEqual(d["ErrorNumber"], 0, d["ErrorMessage"])
        return d

    def err(self, r, number):
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json["ErrorNumber"], number, r.json)
        return r.json

    def value(self, member, **q):
        return self.ok(self.get(member, **q))["Value"]

    def connect(self, on):
        self.ok(self.put("connected", Connected="true" if on else "false"))

    def expose(self, duration=0.01, light="true"):
        self.ok(self.put("startexposure", Duration=duration, Light=light))
        deadline = time.monotonic() + 20
        while not self.value("imageready"):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)

    # -------- protokol
    def test_transaction_ids(self):
        d = self.ok(self.get("name", ClientID=7, ClientTransactionID=4242))
        self.assertEqual(d["ClientTransactionID"], 4242)
        s1 = d["ServerTransactionID"]
        s2 = self.ok(self.get("name"))["ServerTransactionID"]
        self.assertGreater(s2, s1)
        self.assertEqual(self.ok(self.get("name"))["ClientTransactionID"], 0)
        # GET: jména parametrů bez ohledu na velikost písmen
        self.assertEqual(self.ok(self.get("name", clienttransactionid=9))["ClientTransactionID"], 9)
        for bad in ("-1", "abc", "4294967296"):
            self.assertEqual(self.get("name", ClientTransactionID=bad).status_code, 400)
            self.assertEqual(self.get("name", ClientID=bad).status_code, 400)

    def test_put_case_sensitive_and_missing(self):
        self.assertEqual(self.put("binx", binx=1).status_code, 400)
        self.assertEqual(self.put("binx").status_code, 400)
        self.assertEqual(self.put("binx", BinX="x").status_code, 400)
        d = self.ok(self.put("binx", BinX=1, ClientTransactionID=3))
        self.assertNotIn("Value", d)
        self.assertEqual(d["ClientTransactionID"], 3)

    def test_bad_urls(self):
        self.assertEqual(self.client.simulate_get("/api/v1/camera/1/name").status_code, 400)
        self.assertEqual(self.client.simulate_get("/api/v1/telescope/0/name").status_code, 400)
        self.assertEqual(self.client.simulate_get("/api/v1/camera/0/nonsense").status_code, 400)
        self.assertEqual(self.client.simulate_get("/api/v1/camera/0/Name").status_code, 400)
        self.assertEqual(self.client.simulate_get("/api/v1/camera/x/name").status_code, 400)
        self.assertEqual(self.client.simulate_put(BASE + "name", body="", headers=FORM).status_code, 400)

    def test_management(self):
        d = self.client.simulate_get("/management/apiversions", params={"ClientTransactionID": 3}).json
        self.assertEqual((d["Value"], d["ClientTransactionID"]), ([1], 3))
        d = self.client.simulate_get("/management/v1/description").json["Value"]
        self.assertEqual(d["ServerName"], "rpihq-alpaca")
        devs = self.client.simulate_get("/management/v1/configureddevices").json["Value"]
        self.assertEqual(devs, [{"DeviceName": "RPi HQ Camera", "DeviceType": "Camera",
                                 "DeviceNumber": 0, "UniqueID": "test-uuid"}])
        self.assertEqual(self.client.simulate_get("/setup").status_code, 200)
        self.assertIn("RPi HQ", self.client.simulate_get("/setup/v1/camera/0/setup").text)

    # -------- připojení
    def test_not_connected(self):
        self.connect(False)
        try:
            self.assertFalse(self.value("connected"))
            self.assertEqual(self.value("interfaceversion"), 4)
            self.err(self.get("cameraxsize"), 0x407)
            self.err(self.put("startexposure", Duration=1, Light="true"), 0x407)
        finally:
            self.connect(True)

    def test_connect_async(self):
        self.connect(False)
        self.ok(self.put("connect"))
        deadline = time.monotonic() + 30
        while self.value("connecting"):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        self.assertTrue(self.value("connected"))
        self.ok(self.put("disconnect"))
        while self.value("connecting") or self.value("connected"):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        self.ok(self.put("connect"))
        while not self.value("connected"):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)

    # -------- vlastnosti
    def test_static_properties(self):
        v = self.value
        self.assertEqual((v("cameraxsize"), v("cameraysize")), (4056, 3040))
        self.assertEqual((v("bayeroffsetx"), v("bayeroffsety"), v("sensortype")), (1, 1, 2))
        self.assertEqual(v("maxadu"), 4095)
        self.assertEqual((v("pixelsizex"), v("pixelsizey")), (1.55, 1.55))
        self.assertEqual((v("maxbinx"), v("maxbiny"), v("binx"), v("biny")), (1, 1, 1, 1))
        self.assertEqual(v("sensorname"), "IMX477")
        self.assertEqual((v("exposuremin"), v("exposuremax")), (0.00011, 600.0))
        gains = v("gains")
        self.assertEqual(gains[0], "1.00x")
        self.assertEqual(gains[-1], "22.26x")
        self.assertIn("16.00x", gains)
        self.assertEqual(len(gains), 20)
        self.assertEqual(v("gain"), 0)
        self.assertTrue(v("canabortexposure"))
        for flag in ("canstopexposure", "canasymmetricbin", "canfastreadout", "cangetcoolerpower",
                     "canpulseguide", "cansetccdtemperature", "hasshutter"):
            self.assertIs(v(flag), False, flag)
        self.assertEqual(v("readoutmodes"), ["4056x3040 RAW12", "2028x1520 RAW12 (bin 2x2)"])
        self.assertEqual(v("readoutmode"), 0)
        self.assertIn("rpi.get_capabilities", v("supportedactions"))
        self.assertEqual(v("ccdtemperature"), 23.0)
        for m in ("gainmin", "gainmax", "offset", "offsetmin", "offsetmax", "offsets", "cooleron", "coolerpower",
                  "heatsinktemperature", "setccdtemperature", "fastreadout", "ispulseguiding",
                  "electronsperadu", "fullwellcapacity", "subexposureduration"):
            self.err(self.get(m), 0x400)
        self.err(self.put("stopexposure"), 0x400)
        self.err(self.put("pulseguide", Direction=0, Duration=10), 0x400)
        self.err(self.put("action", Action="x", Parameters=""), 0x40C)
        self.assertEqual(v("pixelsizex"), 1.55)

    def test_actions(self):
        caps = json.loads(self.ok(self.put("action", Action="rpi.get_capabilities", Parameters=""))["Value"])
        self.assertEqual((caps["sensor"], caps["bayer_pattern"], caps["max_adu"]), ("imx477", "BGGR", 4095))
        self.assertEqual(len(caps["gains"]), 20)
        modes = json.loads(self.ok(self.put("action", Action="RPi.Get_Sensor_Modes", Parameters="{}"))["Value"])
        self.assertEqual(modes[0]["id"], "4056x3040_12bit")
        d = json.loads(self.ok(self.put("action", Action="rpi.get_diagnostics", Parameters=""))["Value"])
        self.assertIn("memory_kb", d)
        st = json.loads(self.ok(self.put("action", Action="rpi.set_time",
                                         Parameters='{"offset_s": 1.5, "rtt_s": 0.01}'))["Value"])
        self.assertIsNotNone(st["client_offset"])
        self.ok(self.put("action", Action="rpi.clear_time", Parameters=""))
        self.err(self.put("action", Action="rpi.set_time", Parameters='{"offset_s": 1, "cmd": "rm"}'), 0x401)
        self.err(self.put("action", Action="rpi.get_time", Parameters="not json"), 0x401)
        self.err(self.put("action", Action="rpi.get_time", Parameters="[1]"), 0x401)
        self.err(self.put("action", Action="rpi.shell", Parameters=""), 0x40C)
        self.expose(0.002)
        md = json.loads(self.ok(self.put("action", Action="rpi.get_last_frame_metadata", Parameters=""))["Value"])
        self.assertEqual(md["requested_exposure_us"], 2000)

    def test_binned_readout_mode(self):
        self.ok(self.put("readoutmode", ReadoutMode=1))
        try:
            v = self.value
            self.assertEqual((v("cameraxsize"), v("cameraysize"), v("numx"), v("numy")), (2028, 1520, 2028, 1520))
            self.assertEqual((v("pixelsizex"), v("bayeroffsetx"), v("bayeroffsety")), (3.1, 1, 1))
            self.assertEqual(v("exposuremin"), 56e-6)
            self.expose(0.001)
            rec = self.worker.snapshot().last_frame
            self.assertEqual((rec.mode_id, rec.pixels.shape, rec.bayer_pattern), ("2028x1520_12bit", (1520, 2028), "BGGR"))
            arr = np.array(json.loads(self.get("imagearray").content)["Value"])
            self.assertEqual(arr.shape, (2028, 1520))
        finally:
            self.ok(self.put("readoutmode", ReadoutMode=0))
        self.assertEqual(self.value("cameraxsize"), 4056)

    def test_invalid_values(self):
        self.err(self.put("binx", BinX=2), 0x401)
        self.err(self.put("gain", Gain=-1), 0x401)
        self.err(self.put("gain", Gain=20), 0x401)
        self.ok(self.put("gain", Gain=19))
        self.assertEqual(self.value("gain"), 19)
        self.ok(self.put("gain", Gain=0))
        self.err(self.put("readoutmode", ReadoutMode=2), 0x401)
        self.err(self.put("startexposure", Duration=-1, Light="true"), 0x401)
        self.err(self.put("startexposure", Duration=0.0001, Light="true"), 0x401)   # < 110 µs
        self.err(self.put("startexposure", Duration=601, Light="true"), 0x401)
        self.ok(self.put("numx", NumX=4057))
        self.err(self.put("startexposure", Duration=0.01, Light="true"), 0x401)
        self.ok(self.put("numx", NumX=4056))
        self.ok(self.put("startx", StartX=1))
        self.err(self.put("startexposure", Duration=0.01, Light="true"), 0x401)
        self.ok(self.put("startx", StartX=0))
        self.assertEqual(self.put("startexposure", Duration="nan", Light="true").status_code, 400)

    def test_no_image_before_exposure(self):
        self.connect(False)
        self.worker._last = None  # čistý stav pro test
        self.connect(True)
        self.assertFalse(self.value("imageready"))
        self.err(self.get("imagearray"), 0x40B)
        self.err(self.get("lastexposureduration"), 0x40B)
        self.ok(self.put("abortexposure"))   # bez expozice nesmí selhat

    # -------- expozice a obraz
    def test_exposure_and_imagearray(self):
        self.ok(self.put("startx", StartX=11))
        self.ok(self.put("starty", StartY=6))
        self.ok(self.put("numx", NumX=7))
        self.ok(self.put("numy", NumY=5))
        self.ok(self.put("gain", Gain=5))      # 2.50x → skutečně 1024/410
        try:
            self.ok(self.put("startexposure", Duration=0.2, Light="false"))
            self.err(self.put("startexposure", Duration=0.2, Light="true"), 0x40B)
            self.assertIn(self.value("camerastate"), (1, 2, 3))
            self.assertFalse(self.value("imageready"))
            while not self.value("imageready"):
                pc = self.value("percentcompleted")
                self.assertTrue(0 <= pc <= 100)
                time.sleep(0.02)
            self.assertEqual(self.value("camerastate"), 0)
            r = self.get("imagearray", ClientTransactionID=77)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(int(r.headers["content-length"]), len(r.content))
            d = json.loads(r.content)
            self.assertEqual((d["Type"], d["Rank"], d["ClientTransactionID"], d["ErrorNumber"]), (2, 2, 77, 0))
            arr = np.array(d["Value"])
            self.assertEqual(arr.shape, (7, 5))   # X-major: [x][y]
            rec = self.worker.snapshot().last_frame
            self.assertAlmostEqual(rec.requested_gain, 1024 / 410, places=9)   # položka Gains = kód registru
            self.assertEqual(rec.gain, rec.requested_gain)
            self.assertFalse(rec.light)
            np.testing.assert_array_equal(arr.T, rec.pixels)
            np.testing.assert_array_equal(arr.T, synth_image(rec_mode(self.worker), Roi(11, 6, 7, 5),
                                                             rec.exposure_us, rec.gain, rec.frame_id))
            # opakované čtení vrací totéž
            self.assertEqual(json.loads(self.get("imagearray").content)["Value"], d["Value"])
            self.assertAlmostEqual(self.value("lastexposureduration"), 0.2, delta=60e-6)
            st = datetime.strptime(self.value("lastexposurestarttime"), "%Y-%m-%dT%H:%M:%S.%f")
            self.assertLess(abs((st - rec.start_utc.replace(tzinfo=None)).total_seconds()), 0.002)
            names = {i["Name"]: i["Value"] for i in self.value("devicestate")}
            self.assertEqual((names["CameraState"], names["ImageReady"]), (0, True))
            self.assertIn("TimeStamp", names)
        finally:
            for k, v in (("startx", "StartX=0"), ("starty", "StartY=0"), ("numx", "NumX=4056"),
                         ("numy", "NumY=3040"), ("gain", "Gain=0")):
                self.client.simulate_put(BASE + k, body=v, headers=FORM)

    def test_full_frame_json(self):
        self.expose(0.001)
        r = self.get("imagearray")
        d = json.loads(r.content)
        arr = np.array(d["Value"], dtype=np.uint16)
        self.assertEqual(arr.shape, (4056, 3040))
        rec = self.worker.snapshot().last_frame
        np.testing.assert_array_equal(arr.T, rec.pixels)
        # značka vlevo nahoře (64 px) a vpravo nahoře (32 px) – kontrola os
        self.assertEqual(int(arr[0, 0]), 3000)
        self.assertEqual(int(arr[4055, 0]), 2000)
        self.assertEqual(int(arr[0, 3039]), 1000)

    def test_abort(self):
        self.ok(self.put("startexposure", Duration=30, Light="true"))
        deadline = time.monotonic() + 10
        while self.value("camerastate") != 2:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        self.ok(self.put("abortexposure"))
        self.assertEqual(self.value("camerastate"), 0)
        self.assertFalse(self.value("imageready"))
        self.expose(0.002)
        self.assertAlmostEqual(self.value("lastexposureduration"), 0.002, delta=60e-6)


def rec_mode(worker):
    s = worker.snapshot()
    return s.info.sensor.mode(s.last_frame.mode_id)


if __name__ == "__main__":
    unittest.main()
