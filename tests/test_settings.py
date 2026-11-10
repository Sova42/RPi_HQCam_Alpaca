"""F7: webové nastavení – heslo, overlay web.toml, ochrana endpointů, WiFi allowlist."""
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
        h = st.hash_password("tajne-heslo", iterations=1000)
        self.assertTrue(h.startswith("pbkdf2_sha256$1000$"))
        self.assertTrue(st.verify_password("tajne-heslo", h))
        self.assertFalse(st.verify_password("jine", h))
        self.assertFalse(st.verify_password("x", "nesmysl"))
        self.assertTrue(st.check_basic_auth(basic("tajne-heslo")["Authorization"], h))
        self.assertFalse(st.check_basic_auth(basic("spatne")["Authorization"], h))
        self.assertFalse(st.check_basic_auth(None, h))
        self.assertFalse(st.check_basic_auth(basic("x")["Authorization"], ""))   # bez hesla nikdy

    def test_form_validation(self):
        ov, err = st.apply_form({}, {"_submitted": "1", "name": "Moje kamera", "profile": "zero2",
                                     "max_exposure_s": "300,5"}, ["pi4", "zero", "zero2"])
        self.assertEqual(err, [])
        self.assertEqual(ov["server"], {"name": "Moje kamera", "profile": "zero2", "discovery": False})
        self.assertEqual(ov["camera"]["max_exposure_s"], 300.5)
        _, err = st.apply_form({}, {"profile": "x", "max_exposure_s": "-1", "name": "a\nb"}, ["pi4"])
        self.assertEqual(len(err), 3)

    def test_overlay_roundtrip_and_load(self):
        with tempfile.TemporaryDirectory() as d:
            cfgp = Path(d) / "config.toml"
            cfgp.write_text('[server]\nname = "z konfigurace"\nport = 2222\n')
            st.write_overlay(Path(d) / "web.toml", {"server": {"name": 'Kamera "1"', "discovery": False},
                                                    "camera": {"max_exposure_s": 120.0}})
            st.set_password(Path(d) / "web.toml", "dlouhe-heslo")
            cfg = c.load(str(cfgp), "pi4")
            self.assertEqual((cfg.name, cfg.port, cfg.discovery, cfg.max_exposure_s),
                             ('Kamera "1"', 2222, False, 120.0))
            self.assertTrue(st.verify_password("dlouhe-heslo", cfg.password_hash))
            self.assertEqual(oct(os.stat(Path(d) / "web.toml").st_mode & 0o777), "0o600")
            from server.app import user_limits_from
            lim = user_limits_from(cfg)["4056x3040_12bit"]
            self.assertEqual((lim.exposure_us.lo, lim.exposure_us.hi), (110, 120_000_000))
            with self.assertRaises(ValueError):
                st.set_password(Path(d) / "web.toml", "kratke")

    def test_wifi_allowlist(self):
        with mock.patch.object(st, "wifi_profiles", return_value=[{"name": "Sirius", "active": False}]), \
             mock.patch.object(st, "_nmcli", return_value=(0, "ok")) as nm:
            self.assertEqual(st.wifi_action("up", "Sirius"), (True, "ok"))
            nm.assert_called_once_with(["con", "up", "Sirius"])
            self.assertFalse(st.wifi_action("up", "Sirius; rm -rf /")[0])
            self.assertFalse(st.wifi_action("delete", "Sirius")[0])
            self.assertEqual(nm.call_count, 1)


@unittest.skipIf(ft is None, "falcon není nainstalován")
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
        self.assertIn("jen pro čtení", self.client.simulate_get("/setup").text)
        self.assertEqual(self.post("/setup/settings", "name=x").status_code, 403)
        self.assertEqual(self.client.simulate_put("/api/rpihq/time", body="offset_s=1",
                                                  headers=self.form).status_code, 200)   # terén bez hesla

    def test_password_set_while_running(self):
        """Heslo nastavené za běhu (--set-password-stdin) platí bez restartu serveru."""
        self.assertIn("jen pro čtení", self.client.simulate_get("/setup").text)
        st.set_password(self.cfg.overlay_path, "nove-heslo-123")
        page = self.client.simulate_get("/setup").text
        self.assertNotIn("jen pro čtení", page)
        self.assertNotIn(" disabled", page)
        self.assertEqual(self.post("/setup/settings", "_submitted=1&name=Za+behu").status_code, 401)
        r = self.post("/setup/settings", "_submitted=1&name=Za+behu&discovery=on", basic("nove-heslo-123"))
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.client.simulate_put("/api/rpihq/time", body="offset_s=1",
                                                  headers=self.form).status_code, 401)

    def test_with_password(self):
        self.cfg.password_hash = st.hash_password("spravne-heslo", iterations=1000)
        r = self.post("/setup/settings", "_submitted=1&name=Nova")
        self.assertEqual(r.status_code, 401)
        self.assertIn("Basic", r.headers["www-authenticate"])
        self.assertEqual(self.post("/setup/settings", "name=Nova", basic("spatne")).status_code, 401)
        r = self.post("/setup/settings", "_submitted=1&name=Nova&discovery=on", basic("spravne-heslo"))
        self.assertEqual(r.status_code, 303)
        self.assertEqual(st.read_overlay(self.cfg.overlay_path)["server"]["name"], "Nova")
        r = self.post("/setup/settings", "_submitted=1&profile=neexistuje", basic("spravne-heslo"))
        self.assertIn("Neulo", r.headers["location"])
        self.assertEqual(self.client.simulate_put("/api/rpihq/time", body="offset_s=1",
                                                  headers=self.form).status_code, 401)
        self.assertEqual(self.client.simulate_put("/api/rpihq/time", body="offset_s=1",
                                                  headers={**self.form, **basic("spravne-heslo")}).status_code, 200)
        page = self.client.simulate_get("/setup").text
        self.assertIn("Uložit", page)
        self.assertNotIn("disabled", page.split("<h2>Nastavení</h2>")[1].split("</form>")[0])


if __name__ == "__main__":
    unittest.main()
