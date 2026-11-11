"""Unit tests of modules without processes: modes, limits, RAW, simulator, FrameRecord."""
import unittest

import numpy as np

from camera.backend import CaptureMeta, ExposureRequest, is_fresh
from camera.frame import FrameRecord
from camera.limits import LimitError, LimitLayers, LimitSet, Range
from camera.modes import ascom_bayer_offsets, bayer_for_roi, load_sensor
from camera.raw import Roi, decode_into, pack_csi2p, unpack_csi2p
from camera.sim import MARKERS, SimBackend, hot_pixels, synth_image

SENSOR = load_sensor()
FULL = SENSOR.mode("4056x3040_12bit")
SMALL = SENSOR.mode("1332x990_12bit")


class ModesTest(unittest.TestCase):
    def test_full_mode_verified(self):
        self.assertTrue(FULL.verified)
        self.assertEqual((FULL.width, FULL.height, FULL.max_adu, FULL.black_level), (4056, 3040, 4095, 256))
        self.assertEqual(FULL.bayer_pattern, "BGGR")
        self.assertEqual(FULL.verified_limits.exposure_us, Range(110, 600_000_000))
        self.assertEqual(SENSOR.default_mode_id, FULL.id)
        self.assertEqual([m.id for m in SENSOR.filtered(False).modes], ["2028x1520_12bit", "4056x3040_12bit"])
        self.assertEqual(SENSOR.mode("2028x1520_12bit").bin_factor, 2)

    def test_black_level_per_depth(self):
        self.assertEqual(SENSOR.mode("4056x3040_10bit").black_level, 64)
        self.assertEqual(SENSOR.mode("4056x3040_8bit").black_level, 16)

    def test_bayer_roi_and_ascom(self):
        self.assertEqual(ascom_bayer_offsets("BGGR"), (1, 1))  # decision F1
        self.assertEqual(ascom_bayer_offsets("RGGB"), (0, 0))
        self.assertEqual(ascom_bayer_offsets("GRBG"), (1, 0))
        self.assertEqual(ascom_bayer_offsets("GBRG"), (0, 1))
        self.assertEqual(bayer_for_roi("BGGR", 0, 0), "BGGR")
        self.assertEqual(bayer_for_roi("BGGR", 1, 1), "RGGB")
        self.assertEqual(bayer_for_roi("BGGR", 1, 0), "GBRG")
        self.assertEqual(bayer_for_roi("BGGR", 0, 1), "GRBG")
        self.assertEqual(bayer_for_roi("BGGR", 10, 7), "GRBG")


class GainModelTest(unittest.TestCase):
    def test_imx477_quantization(self):
        q = SENSOR.gain_model.quantize
        # points measured in F3 (tools/f3_gain_sweep.py)
        for req, actual in ((1.0, 1.0), (2.0, 2.0), (8.0, 8.0), (16.0, 16.0), (5.75, 5.7207), (10.0, 9.9417),
                            (20.0, 19.6923), (22.26, 21.7872), (22.2608699798584, 22.2609)):
            self.assertAlmostEqual(q(req), actual, places=4, msg=req)
        self.assertLessEqual(q(30.0), 22.261)   # max code 978

    def test_request_value_survives_float32(self):
        """The value sent to the sensor gives the same code as the offered step, even after passing through float32 (libcamera)."""
        import numpy as np
        gm = SENSOR.gain_model

        def driver_code(g):      # the control is float32, the driver computes int(1024 − 1024/g)
            return int(gm.base - gm.base / float(np.float32(g)))

        edge_fails = []
        for g in SENSOR.gain_steps(1.0, 22.3):
            want = round(gm.base - gm.base / g)
            self.assertEqual(driver_code(gm.request_value(g)), want, g)
            self.assertAlmostEqual(gm.quantize(gm.request_value(g)), g, places=9)
            if driver_code(g) != want:
                edge_fails.append(round(g, 2))
        # the exact step edge really fails (finding F9: 1.75x → StaleFrameError)
        self.assertEqual(edge_fails, [1.75, 3.49, 6.97, 11.91])

    def test_fresh_uses_quantized_gain(self):
        req = ExposureRequest(1, FULL.id, 2_000_000, 22.26, Roi(0, 0, 8, 8))
        self.assertFalse(is_fresh(req, 2_000_000, 21.7872))                 # without the model (ConformU finding)
        self.assertTrue(is_fresh(req, 2_000_000, 21.7872, SENSOR.gain_model.quantize(22.26)))
        self.assertFalse(is_fresh(req, 2_000_000, 16.0, SENSOR.gain_model.quantize(22.26)))  # clipped to 16


class LimitsTest(unittest.TestCase):
    def test_layers_reject_never_clamp(self):
        L = LimitLayers.for_mode(FULL)
        L.check(110, 1.0)
        L.check(600_000_000, 22.26)
        with self.assertRaises(LimitError) as c:
            L.check(100, 1.0)  # below the mode minimum – libcamera would silently increase it
        self.assertEqual(c.exception.layer, "backend")
        with self.assertRaises(LimitError) as c:
            L.check(650_000_000, 1.0)  # within backend, but unverified
        self.assertEqual(c.exception.layer, "verified")
        with self.assertRaises(LimitError):
            L.check(1000, 0.5)
        with self.assertRaises(LimitError):
            L.check(1000, 23.0)

    def test_user_layer_only_narrows(self):
        user = LimitSet(Range(1000, 300_000_000), Range(1.0, 16.0))
        L = LimitLayers.for_mode(FULL, user)
        self.assertEqual(L.effective, user)
        with self.assertRaises(LimitError) as c:
            L.check(400_000_000, 1.0)
        self.assertEqual(c.exception.layer, "user")
        with self.assertRaises(ValueError):
            LimitLayers.for_mode(FULL, LimitSet(Range(110, 700_000_000), Range(1.0, 2.0)))

    def test_unverified_mode_needs_flag(self):
        with self.assertRaises(ValueError):
            LimitLayers.for_mode(SMALL)
        L = LimitLayers.for_mode(SMALL, allow_unverified=True)
        self.assertEqual(L.verified, SMALL.backend_limits)


class RawTest(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(1)
        self.h, self.w = 6, 16
        self.img12 = rng.integers(0, 4096, (self.h, self.w), dtype=np.uint16)
        self.img10 = rng.integers(0, 1024, (self.h, self.w), dtype=np.uint16)

    def _unpacked(self, img, stride):
        buf = np.zeros((img.shape[0], stride), np.uint8)
        buf[:, : img.shape[1] * 2] = img.astype("<u2").view(np.uint8).reshape(img.shape[0], -1)
        buf[:, img.shape[1] * 2:] = 0xAB  # padding must not enter the image
        return buf.reshape(-1)

    def test_unpacked_roi(self):
        buf = self._unpacked(self.img12, 40)
        for roi in (Roi.full(self.w, self.h), Roi(3, 1, 7, 4), Roi(15, 5, 1, 1)):
            out = np.empty(roi.shape, np.uint16)
            decode_into(out, buf, width=self.w, height=self.h, stride=40, bits=12, packed=False, roi=roi)
            np.testing.assert_array_equal(out, self.img12[roi.y:roi.y + roi.height, roi.x:roi.x + roi.width])

    def test_packed_roundtrip_and_roi(self):
        for bits, img, stride in ((12, self.img12, 32), (10, self.img10, 24)):
            buf = pack_csi2p(img, bits, stride)
            np.testing.assert_array_equal(unpack_csi2p(buf, self.w, self.h, bits, stride), img)
            for roi in (Roi.full(self.w, self.h), Roi(1, 2, 5, 3), Roi(3, 0, 10, 6), Roi(15, 5, 1, 1)):
                out = np.empty(roi.shape, np.uint16)
                for chunk in (1, 40, 1 << 20):   # also a single-row block
                    out = np.empty(roi.shape, np.uint16)
                    decode_into(out, buf, width=self.w, height=self.h, stride=stride, bits=bits, packed=True,
                                roi=roi, chunk_bytes=chunk)
                    np.testing.assert_array_equal(out, img[roi.y:roi.y + roi.height, roi.x:roi.x + roi.width])

    def test_8bit(self):
        img = np.arange(48, dtype=np.uint8).reshape(3, 16)
        buf = np.zeros((3, 20), np.uint8)
        buf[:, :16] = img
        out = np.empty((2, 4), np.uint16)
        decode_into(out, buf, width=16, height=3, stride=20, bits=8, packed=False, roi=Roi(2, 1, 4, 2))
        np.testing.assert_array_equal(out, img[1:3, 2:6])

    def test_bad_roi(self):
        out = np.empty((2, 2), np.uint16)
        with self.assertRaises(ValueError):
            decode_into(out, np.zeros(1000, np.uint8), width=16, height=6, stride=40, bits=12,
                        packed=False, roi=Roi(15, 0, 2, 2))


class SimImageTest(unittest.TestCase):
    def test_deterministic_and_roi_is_crop(self):
        full = synth_image(SMALL, Roi.full(SMALL.width, SMALL.height), 1_000_000, 2.0, 5)
        again = synth_image(SMALL, Roi.full(SMALL.width, SMALL.height), 1_000_000, 2.0, 5)
        np.testing.assert_array_equal(full, again)
        roi = Roi(101, 37, 300, 211)
        part = synth_image(SMALL, roi, 1_000_000, 2.0, 5)
        np.testing.assert_array_equal(part, full[37:248, 101:401])
        other = synth_image(SMALL, Roi.full(SMALL.width, SMALL.height), 1_000_000, 2.0, 6)
        self.assertFalse(np.array_equal(full, other))  # different frame = different noise

    def test_asymmetric_markers(self):
        img = synth_image(SMALL, Roi.full(SMALL.width, SMALL.height), 1000, 1.0, 1)
        H, W = img.shape
        sizes = {c: s for c, s, _ in MARKERS}
        self.assertTrue((img[:64, :64] == 3000).all())
        self.assertTrue((img[:32, W - 32:] == 2000).all())
        self.assertTrue((img[H - 16:, :16] == 1000).all())
        self.assertLess(img[H - 16:, W - 16:].max(), 1000)
        self.assertEqual(len(set(sizes.values())), 3)
        # a flipped / transposed image does not match the markers
        self.assertFalse((img[::-1, :][:64, :64] == 3000).all())
        self.assertFalse((img[:, ::-1][:64, :64] == 3000).all())

    def test_bayer_phase_and_linearity(self):
        roi = Roi(400, 300, 200, 200)
        a = synth_image(SMALL, roi, 10_000_000, 1.0, 2).astype(float) - 256
        means = {f"{y}{x}": a[y::2, x::2].mean() for y in (0, 1) for x in (0, 1)}
        self.assertEqual(max(means, key=means.get), "11")   # R at (1,1) → BGGR
        self.assertEqual(min(means, key=means.get), "00")   # B at (0,0)
        b = synth_image(SMALL, roi, 1_000_000, 1.0, 2).astype(float) - 256
        self.assertAlmostEqual(a[1::2, 1::2].mean() / b[1::2, 1::2].mean(), 10.0, delta=0.3)
        g = synth_image(SMALL, roi, 1_000_000, 4.0, 2).astype(float) - 256
        self.assertAlmostEqual(g[1::2, 1::2].mean() / b[1::2, 1::2].mean(), 4.0, delta=0.15)

    def test_gradient_x_orientation(self):
        img = synth_image(SMALL, Roi.full(SMALL.width, SMALL.height), 20_000_000, 1.0, 3).astype(float)
        left, right = img[200:700, 100:200].mean(), img[200:700, -200:-100].mean()
        self.assertGreater(right, left * 1.5)

    def test_hot_pixels_and_clip(self):
        img = synth_image(SMALL, Roi.full(SMALL.width, SMALL.height), 600_000_000, 22.0, 3)
        self.assertLessEqual(int(img.max()), 4095)
        for x, y in hot_pixels(SMALL, 477):
            self.assertEqual(int(img[y, x]), 4095)

    def test_10bit_scale(self):
        m10 = SENSOR.mode("1332x990_10bit")
        img = synth_image(m10, Roi(500, 500, 64, 64), 1000, 1.0, 1)
        self.assertAlmostEqual(img.mean(), 64, delta=2)
        self.assertLessEqual(int(img.max()), 1023)


class SimBackendInlineTest(unittest.TestCase):
    def test_expose_inline(self):
        be = SimBackend(include_probed=True, time_scale=0.0, open_s=0, read_s=0)
        info = be.open()
        self.assertEqual(info.backend, "sim")
        req = ExposureRequest(7, SMALL.id, 1_000_000, 2.0, Roi(10, 20, 30, 40))
        phases = []
        meta = be.expose(req, lambda shape: np.empty(shape, np.uint16), lambda n, **k: phases.append(n))
        self.assertEqual(phases, ["exposing", "reading"])
        self.assertTrue(is_fresh(req, meta.exposure_us, meta.gain))
        self.assertLessEqual(meta.exposure_us, req.exposure_us)
        be.close()


class FrameRecordTest(unittest.TestCase):
    def test_build_immutable(self):
        req = ExposureRequest(3, FULL.id, 1_000_000, 1.0, Roi(1, 0, 4, 2))
        meta = CaptureMeta(exposure_us=999_374, gain=1.0, end_wallclock_ns=1_794_152_387_277_145_600,
                           sensor_timestamp_ns=1, sensor_temperature_c=23.0, black_level=256)
        px = np.zeros((2, 4), np.uint16)
        rec = FrameRecord.build(req, meta, px, FULL)
        self.assertFalse(rec.pixels.flags.writeable)
        with self.assertRaises(ValueError):
            rec.pixels[0, 0] = 1
        with self.assertRaises(Exception):
            rec.frame_id = 4  # frozen
        self.assertEqual(rec.bayer_pattern, "GBRG")   # ROI x=1 on BGGR
        self.assertEqual(rec.bayer_offsets, (1, 1))
        self.assertAlmostEqual((rec.end_utc - rec.start_utc).total_seconds(), 0.999374, places=6)
        self.assertEqual(rec.summary()["exposure_us"], 999_374)
        with self.assertRaises(ValueError):
            FrameRecord.build(req, meta, np.zeros((3, 4), np.uint16), FULL)


if __name__ == "__main__":
    unittest.main()
