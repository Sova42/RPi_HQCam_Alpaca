"""F6: HW profiles, board detection, merging with the configuration."""
import os
import tempfile
import unittest
from pathlib import Path

from server import config as c


class ProfileTest(unittest.TestCase):
    def test_detect(self):
        for model, prof in (("Raspberry Pi 4 Model B Rev 1.5", "pi4"), ("Raspberry Pi Zero 2 W Rev 1.0", "zero2"),
                            ("Raspberry Pi Zero W Rev 1.1", "zero"), ("Raspberry Pi 400 Rev 1.0", "pi4"),
                            ("", "pi4"), ("something else", "pi4")):
            self.assertEqual(c.detect_profile(model), prof, model)

    def test_profiles_and_override(self):
        with tempfile.TemporaryDirectory() as d:
            old = os.environ.get("HOME")
            try:
                cfg = c.load(os.path.join(d, "none.toml"), "zero2")
                self.assertEqual(cfg.backend_options, {"packed": True, "buffer_count": 1, "preview_size": (320, 240)})
                self.assertTrue(cfg.release_previous_on_start)
                self.assertEqual(cfg.json_block_bytes, 262144)
                p = Path(d) / "config.toml"
                p.write_text('[server]\nprofile = "zero2"\nport = 1234\n[camera.options]\nbuffer_count = 2\n')
                cfg = c.load(str(p))
                self.assertEqual((cfg.profile, cfg.port), ("zero2", 1234))
                self.assertEqual(cfg.backend_options["buffer_count"], 2)   # overridden
                self.assertTrue(cfg.backend_options["packed"])            # from the profile
                pi4 = c.load(str(p), "pi4")
                self.assertFalse(pi4.backend_options["packed"])
                self.assertFalse(pi4.release_previous_on_start)
                self.assertEqual(pi4.start_method, "spawn")
                self.assertEqual(c.load(str(p), "zero").start_method, "forkserver")
                self.assertFalse(pi4.keep_open)
                self.assertTrue(c.load(str(p), "zero").keep_open)
                with self.assertRaises(ValueError):
                    c.load(str(p), "nonexistent")
            finally:
                if old is not None:
                    os.environ["HOME"] = old


if __name__ == "__main__":
    unittest.main()
