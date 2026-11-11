"""F7: web settings – password, web.toml overlay, endpoint protection, WiFi allowlist."""
import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from server import config as c
from server import settings as st

try:
    import falcon.testing as ft
except ImportError:  # pragma: no cover
    ft = None


def basic(pw, user="admin"):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}


class SettingsTest(unittest.TestCase):
    def test_password(self):
        h = st.hash_password("secret-password", iterations=1000)
        self.assertTrue(h.startswith("pbkdf2_sha256$1000$"))
        self.assertTrue(st.verify_password("secret-password", h))
        self.assertFalse(st.verify_password("other", h))
        self.assertFalse(st.verify_password("x", "nonsense"))
        self.assertTrue(st.check_basic_auth(basic("secret-password")["Authorization"], h))
        self.assertFalse(st.check_basic_auth(basic("wrong")["Authorization"], h))
        self.assertFalse(st.check_basic_auth(None, h))
        self.assertFalse(st.check_basic_auth(basic("x")["Authorization"], ""))   # never without a password

    def test_form_validation(self):
        ov, err = st.apply_form({}, {"_submitted": "1", "name": "My camera", "profile": "zero2",
                                     "max_exposure_s": "300,5"}, ["pi4", "zero", "zero2"])
        self.assertEqual(err, [])
        self.assertEqual(ov["server"], {"name": "My camera", "profile": "zero2", "discovery": False})
        self.assertEqual(ov["camera"]["max_exposure_s"], 300.5)
        _, err = st.apply_form({}, {"profile": "x", "max_exposure_s": "-1", "name": "a\nb"}, ["pi4"])
        self.assertEqual(len(err), 3)

    def test_overlay_roundtrip_and_load(self):
        with tempfile.TemporaryDirectory() as d:
            cfgp = Path(d) / "config.toml"
            cfgp.write_text('[server]\nname = "from config"\nport = 2222\n')
            st.write_overlay(Path(d) / "web.toml", {"server": {"name": 'Camera "1"', "discovery": False},
                                                    "camera": {"max_exposure_s": 120.0}})
            st.set_password(Path(d) / "web.toml", "long-password")
            cfg = c.load(str(cfgp), "pi4")
            self.assertEqual((cfg.name, cfg.port, cfg.discovery, cfg.max_exposure_s),
                             ('Camera "1"', 2222, False, 120.0))
            self.assertTrue(st.verify_password("long-password", cfg.password_hash))
            self.assertEqual(oct(os.stat(Path(d) / "web.toml").st_mode & 0o777), "0o600")
            from server.app import user_limits_from
            lim = user_limits_from(cfg)["4056x3040_12bit"]
            self.assertEqual((lim.exposure_us.lo, lim.exposure_us.hi), (110, 120_000_000))
            with self.assertRaises(ValueError):
                st.set_password(Path(d) / "web.toml", "short")

    def test_wifi_allowlist(self):
        with mock.patch.object(st, "wifi_profiles", return_value=[{"name": "Sirius", "active": False}]), \
             mock.patch.object(st, "_nmcli", return_value=(0, "ok")) as nm:
            self.assertEqual(st.wifi_action("up", "Sirius"), (True, "ok"))
            nm.assert_called_once_with(["con", "up", "Sirius"])
            self.assertFalse(st.wifi_action("up", "Sirius; rm -rf /")[0])
            self.assertFalse(st.wifi_action("delete", "Sirius")[0])
            self.assertEqual(nm.call_count, 1)


@unittest.skipIf(ft is None, "falcon is not installed")
class SettingsHttpTest(unittest.TestCase):
    def setUp(self):
        from camera.backend import SIM, BackendSpec
        from camera.worker import CameraWorker
        from server.alpaca.camera import AscomCamera
        from server.alpaca.http import create_app
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = c.Config(overlay_path=Path(self.tmp.name) / "web.toml", profile="pi4")
        self.worker = CameraWorker(BackendSpec(SIM, {}))
        dev = AscomCamera(self.worker)
        info = {"ServerName": "x", "Manufacturer": "x", "ManufacturerVersion": "0", "Location": ""}
        self.client = ft.TestClient(create_app(dev, info, 11111, cfg=self.cfg))
        self.form = {"Content-Type": "application/x-www-form-urlencoded"}

    def tearDown(self):
        self.worker.disconnect()
        self.tmp.cleanup()

    def post(self, path, body, auth=None):
        return self.client.simulate_post(path, body=body, headers={**self.form, **(auth or {})})

    def test_without_password_read_only(self):
        self.assertIn("read-only", self.client.simulate_get("/setup").text)
        self.assertEqual(self.post("/setup/settings", "name=x").status_code, 403)
        self.assertEqual(self.client.simulate_put("/api/rpihq/time", body="offset_s=1",
                                                  headers=self.form).status_code, 200)   # field use without a password

    def test_password_set_while_running(self):
        """A password set at runtime (--set-password-stdin) applies without a server restart."""
        self.assertIn("read-only", self.client.simulate_get("/setup").text)
        st.set_password(self.cfg.overlay_path, "new-password-123")
        page = self.client.simulate_get("/setup").text
        self.assertNotIn("read-only", page)
        self.assertNotIn(" disabled", page)
        self.assertEqual(self.post("/setup/settings", "_submitted=1&name=At+runtime").status_code, 401)
        r = self.post("/setup/settings", "_submitted=1&name=At+runtime&discovery=on", basic("new-password-123"))
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.client.simulate_put("/api/rpihq/time", body="offset_s=1",
                                                  headers=self.form).status_code, 401)

    def test_with_password(self):
        self.cfg.password_hash = st.hash_password("right-password", iterations=1000)
        r = self.post("/setup/settings", "_submitted=1&name=New")
        self.assertEqual(r.status_code, 401)
        self.assertIn("Basic", r.headers["www-authenticate"])
        self.assertEqual(self.post("/setup/settings", "name=New", basic("wrong")).status_code, 401)
        r = self.post("/setup/settings", "_submitted=1&name=New&discovery=on", basic("right-password"))
        self.assertEqual(r.status_code, 303)
        self.assertEqual(st.read_overlay(self.cfg.overlay_path)["server"]["name"], "New")
        r = self.post("/setup/settings", "_submitted=1&profile=nonexistent", basic("right-password"))
        self.assertIn("Not%20saved", r.headers["location"])
        self.assertEqual(self.client.simulate_put("/api/rpihq/time", body="offset_s=1",
                                                  headers=self.form).status_code, 401)
        self.assertEqual(self.client.simulate_put("/api/rpihq/time", body="offset_s=1",
                                                  headers={**self.form, **basic("right-password")}).status_code, 200)
        page = self.client.simulate_get("/setup").text
        self.assertIn("Save", page)
        self.assertNotIn("disabled", page.split("<h2>Settings</h2>")[1].split("</form>")[0])


if __name__ == "__main__":
    unittest.main()
