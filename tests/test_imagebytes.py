"""F4: ImageBytes – header, bit-for-bit match with JSON, errors, negotiation via Accept."""
import json
import struct
import time
import unittest

import numpy as np

try:
    import falcon.testing as ft
except ImportError:  # pragma: no cover
    ft = None

from server import imagebytes as ib

if ft is not None:
    from camera.backend import SIM, BackendSpec
    from camera.worker import CameraWorker
    from server.alpaca.camera import AscomCamera
    from server.alpaca.http import create_app

BASE = "/api/v1/camera/0/"
FORM = {"Content-Type": "application/x-www-form-urlencoded"}
IB = {"Accept": "application/imagebytes"}


class HeaderTest(unittest.TestCase):
    def test_layout(self):
        h = ib.header(0, 7, 8, ib.ELEMENT_INT32, ib.ELEMENT_UINT16, 2, 4056, 3040)
        self.assertEqual(len(h), 44)
        self.assertEqual(struct.unpack("<11i", h), (1, 0, 7, 8, 44, 2, 8, 2, 4056, 3040, 0))
        d = ib.parse_header(h)
        self.assertEqual((d["Dimension1"], d["Dimension2"], d["TransmissionElementType"]), (4056, 3040, 8))

    def test_uint32_transaction_ids(self):
        h = ib.header(0, 0xFFFFFFFF, 0x80000000, 2, 8, 2, 1, 1)
        d = ib.parse_header(h)
        self.assertEqual((d["ClientTransactionID"], d["ServerTransactionID"]), (0xFFFFFFFF, 0x80000000))

    def test_x_major_and_blocks(self):
        px = np.arange(3 * 5, dtype=np.uint16).reshape(3, 5)   # height 3, width 5
        for block in (1, 6, 1 << 20):                          # also a block smaller than a column
            n, it = ib.image_response(px, 1, 2, block_bytes=block)
            data = b"".join(it)
            self.assertEqual(n, len(data))
            body = np.frombuffer(data[44:], "<u2")
            np.testing.assert_array_equal(body, px.T.ravel())  # y changes fastest
            hd, back = ib.decode(data)
            np.testing.assert_array_equal(back, px)

    def test_error(self):
        data = ib.error_response(0x40B, "no image", 5, 6)
        hd, msg = ib.decode(data)
        self.assertEqual((hd["ErrorNumber"], hd["ClientTransactionID"], hd["DataStart"], msg),
                         (0x40B, 5, 44, "no image"))

    def test_accept(self):
        self.assertTrue(ib.accepts_imagebytes("application/imagebytes"))
        self.assertTrue(ib.accepts_imagebytes("application/json, application/imagebytes;q=0.9"))
        self.assertTrue(ib.accepts_imagebytes("Application/ImageBytes"))
        self.assertFalse(ib.accepts_imagebytes("application/json"))
        self.assertFalse(ib.accepts_imagebytes(None))


@unittest.skipIf(ft is None, "falcon is not installed")
class ServerImageBytesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.worker = CameraWorker(BackendSpec(SIM, {"open_s": 0.05, "read_s": 0.01}))
        dev = AscomCamera(cls.worker, unique_id="u")
        info = {"ServerName": "x", "Manufacturer": "x", "ManufacturerVersion": "0", "Location": ""}
        cls.c = ft.TestClient(create_app(dev, info, 11111))
        cls.put("connected", "Connected=true")

    @classmethod
    def tearDownClass(cls):
        cls.worker.disconnect()

    @classmethod
    def put(cls, member, body):
        r = cls.c.simulate_put(BASE + member, body=body, headers=FORM)
        assert r.json["ErrorNumber"] == 0, r.json
        return r

    def roi(self, x, y, w, h):
        for k, v in (("startx", f"StartX={x}"), ("starty", f"StartY={y}"), ("numx", f"NumX={w}"),
                     ("numy", f"NumY={h}")):
            self.put(k, v)

    def expose(self, d=0.001):
        self.put("startexposure", f"Duration={d}&Light=true")
        t = time.monotonic() + 30
        while not self.c.simulate_get(BASE + "imageready").json["Value"]:
            self.assertLess(time.monotonic(), t)
            time.sleep(0.02)

    def get_ib(self, member="imagearray", ctid=None):
        q = {"ClientTransactionID": ctid} if ctid is not None else None
        return self.c.simulate_get(BASE + member, params=q, headers=IB)

    def test_roi_matches_json_and_axes(self):
        self.roi(3, 5, 7, 4)   # asymmetric: width 7, height 4
        try:
            self.expose()
            r = self.get_ib(ctid=4242)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.headers["content-type"], "application/imagebytes")
            self.assertEqual(int(r.headers["content-length"]), len(r.content))
            hd, px = ib.decode(r.content)
            self.assertEqual((hd["MetadataVersion"], hd["ErrorNumber"], hd["ClientTransactionID"]), (1, 0, 4242))
            self.assertEqual((hd["ImageElementType"], hd["TransmissionElementType"], hd["Rank"]), (2, 8, 2))
            self.assertEqual((hd["Dimension1"], hd["Dimension2"], hd["Dimension3"]), (7, 4, 0))
            self.assertEqual(len(r.content), 44 + 7 * 4 * 2)
            js = np.array(json.loads(self.c.simulate_get(BASE + "imagearray").content)["Value"])
            self.assertEqual(js.shape, (7, 4))
            np.testing.assert_array_equal(px, js.T)                      # bit for bit
            np.testing.assert_array_equal(px, self.worker.snapshot().last_frame.pixels)
            # ImageArrayVariant over ImageBytes the same
            np.testing.assert_array_equal(ib.decode(self.get_ib("imagearrayvariant").content)[1], px)
        finally:
            self.roi(0, 0, 4056, 3040)

    def test_full_frame_bit_identical(self):
        self.expose()
        r = self.get_ib()
        self.assertEqual(len(r.content), 44 + 4056 * 3040 * 2)
        hd, px = ib.decode(r.content)
        js = np.array(json.loads(self.c.simulate_get(BASE + "imagearray").content)["Value"], dtype=np.uint16)
        np.testing.assert_array_equal(px, js.T)
        # corner markers: top left 64 px (3000), top right 32 px (2000), bottom left 16 px (1000)
        self.assertEqual((int(px[0, 0]), int(px[0, 4055]), int(px[3039, 0])), (3000, 2000, 1000))
        self.assertLess(int(px[3039, 4055]), 1000)

    def test_error_as_json(self):
        self.put("connected", "Connected=false")
        self.put("connected", "Connected=true")         # new session without an image
        r = self.get_ib(ctid=9)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.headers["content-type"].startswith("application/json"))   # errors always JSON
        self.assertEqual((r.json["ErrorNumber"], r.json["ClientTransactionID"]), (0x40B, 9))
        self.assertIn("image", r.json["ErrorMessage"])
        # without Accept it stays JSON
        self.assertEqual(self.c.simulate_get(BASE + "imagearray").json["ErrorNumber"], 0x40B)
        # ImageBytes only for ImageArray – other members JSON
        r = self.c.simulate_get(BASE + "cameraxsize", headers=IB)
        self.assertEqual(r.json["Value"], 4056)
        # a protocol error stays HTTP 400
        self.assertEqual(self.c.simulate_get(BASE + "imagearray", params={"ClientID": "x"}, headers=IB).status_code, 400)


if __name__ == "__main__":
    unittest.main()
