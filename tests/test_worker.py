"""CameraWorker tests against SimBackend in a separate process."""
import glob
import os
import threading
import time
import unittest

import numpy as np

from camera.backend import SIM, BackendSpec
from camera.limits import LimitError, LimitSet, Range
from camera.modes import load_sensor
from camera.raw import Roi
from camera.sim import synth_image
from camera.worker import BUSY, CameraWorker, InvalidOperationError, NotConnectedError, State

SMALL = "1332x990_12bit"
MODE = load_sensor().mode(SMALL)


def sim(**kw):
    base = dict(include_probed=True, time_scale=1.0, open_s=0.05, read_s=0.02)
    base.update(kw)
    return BackendSpec(SIM, base)


def worker(**kw):
    return CameraWorker(sim(**kw), allow_unverified=True)


def shm_files(w):
    return glob.glob(os.path.join(w.dir, w.prefix + "-*"))


class WorkerTest(unittest.TestCase):
    def setUp(self):
        self.w = worker()
        self.w.connect(timeout=30)

    def tearDown(self):
        self.w.disconnect()
        self.assertEqual(shm_files(self.w), [])

    def expose(self, exp_us=2000, gain=1.0, roi=None, timeout=20):
        fid = self.w.start_exposure(exp_us, gain, mode_id=SMALL, roi=roi)
        return self.w.wait_frame(fid, timeout)

    def test_states_and_frame(self):
        s = self.w.snapshot()
        self.assertEqual(s.state, State.IDLE)
        self.assertFalse(s.image_ready)
        self.assertEqual(s.info.backend, "sim")
        seen = []
        stop = threading.Event()

        def watch():
            while not stop.is_set():
                seen.append(self.w.snapshot().state)
                time.sleep(0.005)

        t = threading.Thread(target=watch)
        t.start()
        fid = self.w.start_exposure(300_000, 2.0, mode_id=SMALL, roi=Roi(10, 20, 64, 48))
        self.assertIn(self.w.snapshot().state, BUSY)
        rec = self.w.wait_frame(fid, 20)
        stop.set()
        t.join()
        self.assertIn(State.EXPOSING, seen)
        order = [st for i, st in enumerate(seen) if i == 0 or seen[i - 1] != st]
        self.assertLess(order.index(State.EXPOSING), len(order))
        self.assertNotIn(State.ERROR, order)
        self.assertEqual(self.w.snapshot().state, State.IDLE)
        s = self.w.snapshot()
        self.assertTrue(s.image_ready)
        self.assertIs(s.last_frame, rec)
        self.assertEqual(rec.frame_id, fid)
        self.assertEqual(rec.pixels.shape, (48, 64))
        self.assertFalse(rec.pixels.flags.writeable)
        self.assertEqual(rec.requested_exposure_us, 300_000)
        self.assertLessEqual(abs(rec.exposure_us - 300_000), 60)
        self.assertEqual(rec.gain, 2.0)   # 2.0 is exactly a register code
        self.assertEqual(rec.bayer_pattern, "BGGR")  # (10,20) even
        expected = synth_image(MODE, Roi(10, 20, 64, 48), rec.exposure_us, 2.0, fid)
        np.testing.assert_array_equal(rec.pixels, expected)
        self.assertGreater(rec.end_utc, rec.start_utc)

    def test_repeated_read_does_not_consume(self):
        rec = self.expose()
        a = self.w.snapshot().last_frame.pixels.copy()
        b = self.w.snapshot().last_frame.pixels
        np.testing.assert_array_equal(a, b)
        self.assertIs(self.w.snapshot().last_frame, rec)
        self.assertTrue(self.w.snapshot().image_ready)

    def test_start_while_busy_rejected(self):
        self.w.start_exposure(500_000, 1.0, mode_id=SMALL, roi=Roi(0, 0, 8, 8))
        with self.assertRaises(InvalidOperationError):
            self.w.start_exposure(1000, 1.0, mode_id=SMALL)
        self.w.wait_state(lambda s: s.state == State.IDLE, 20)

    def test_invalid_values_rejected_without_state_change(self):
        before = self.w.snapshot()
        with self.assertRaises(LimitError):
            self.w.start_exposure(1, 1.0, mode_id=SMALL)
        with self.assertRaises(LimitError):
            self.w.start_exposure(1000, 100.0, mode_id=SMALL)
        with self.assertRaises(ValueError):
            self.w.start_exposure(1000, 1.0, mode_id=SMALL, roi=Roi(1300, 0, 100, 10))
        with self.assertRaises(KeyError):
            self.w.start_exposure(1000, 1.0, mode_id="nope")
        after = self.w.snapshot()
        self.assertEqual(after.state, State.IDLE)
        self.assertEqual(after.frames_completed, before.frames_completed)

    def test_abort_and_next_exposure(self):
        self.expose()
        pid = self.w.child_pid()
        self.w.start_exposure(60_000_000, 1.0, mode_id=SMALL)
        self.w.wait_state(lambda s: s.state == State.EXPOSING, 10)
        t0 = time.monotonic()
        self.assertTrue(self.w.abort_exposure())
        self.assertLess(time.monotonic() - t0, 0.5)
        s = self.w.snapshot()
        self.assertEqual(s.state, State.IDLE)
        self.assertFalse(s.image_ready)
        # new exposure right after the abort (the process is still restarting)
        rec = self.expose(3000)
        self.assertNotEqual(self.w.child_pid(), pid)
        self.assertEqual(rec.requested_exposure_us, 3000)
        self.assertGreaterEqual(self.w.snapshot().restarts, 1)
        self.assertFalse(self.w.abort_exposure())  # nothing running

    def test_many_exposures_no_mixup(self):
        rois = [Roi(0, 0, 32, 16), Roi(5, 3, 17, 9), Roi(100, 200, 64, 64)]
        for i in range(30):
            exp, gain, roi = 1000 + 100 * i, 1.0 + (i % 5), rois[i % 3]
            rec = self.expose(exp, gain, roi)
            self.assertEqual((rec.requested_exposure_us, rec.requested_gain, rec.roi), (exp, gain, roi))
            np.testing.assert_array_equal(rec.pixels, synth_image(MODE, roi, rec.exposure_us, rec.gain, rec.frame_id))
        self.assertEqual(self.w.snapshot().frames_completed, 30)
        self.assertEqual(shm_files(self.w), [])

    def test_concurrent_readers(self):
        errors = []
        stop = threading.Event()

        def reader():
            while not stop.is_set():
                s = self.w.snapshot()
                f = s.last_frame
                if f is not None:
                    if f.pixels.shape != f.roi.shape or int(f.pixels[0, 0]) != 3000:
                        errors.append(f.frame_id)
                    _ = s.percent_completed

        threads = [threading.Thread(target=reader) for _ in range(4)]
        for t in threads:
            t.start()
        try:
            for i in range(10):
                self.expose(1000, 1.0, Roi(0, 0, 40 + i, 30))
        finally:
            stop.set()
            for t in threads:
                t.join()
        self.assertEqual(errors, [])

    def test_percent_completed(self):
        self.w.start_exposure(1_000_000, 1.0, mode_id=SMALL, roi=Roi(0, 0, 8, 8))
        self.w.wait_state(lambda s: s.state == State.EXPOSING, 5)
        time.sleep(0.5)
        p = self.w.snapshot().percent_completed
        self.assertTrue(30 <= p <= 80, p)
        self.w.wait_state(lambda s: s.image_ready, 10)


class WorkerFaultTest(unittest.TestCase):
    def test_not_connected(self):
        w = worker()
        with self.assertRaises(NotConnectedError):
            w.start_exposure(1000, 1.0)
        self.assertEqual(w.snapshot().state, State.DISCONNECTED)

    def test_open_failure(self):
        w = worker(faults={"open_error": [1]})
        with self.assertRaises(NotConnectedError) as c:
            w.connect(timeout=30)
        self.assertIn("simulated", str(c.exception))
        self.assertEqual(w.snapshot().state, State.DISCONNECTED)
        w.disconnect()

    def test_backend_error_then_recover(self):
        w = worker(faults={"error_on": [1]})
        w.connect(timeout=30)
        try:
            fid = w.start_exposure(1000, 1.0, mode_id=SMALL)
            with self.assertRaises(RuntimeError):
                w.wait_frame(fid, 10)
            s = w.snapshot()
            self.assertEqual(s.state, State.ERROR)
            self.assertIn("simulated", s.error)
            self.assertFalse(s.image_ready)
            rec = w.wait_frame(w.start_exposure(1000, 1.0, mode_id=SMALL, roi=Roi(0, 0, 8, 8)), 10)
            self.assertEqual(rec.frame_id, 2)
            self.assertIsNone(w.snapshot().error)
        finally:
            w.disconnect()
        self.assertEqual(shm_files(w), [])

    def test_crash_during_exposure(self):
        w = worker(faults={"crash_on": [2]})
        w.connect(timeout=30)
        try:
            w.wait_frame(w.start_exposure(1000, 1.0, mode_id=SMALL, roi=Roi(0, 0, 8, 8)), 10)
            pid = w.child_pid()
            fid = w.start_exposure(400_000, 1.0, mode_id=SMALL)
            with self.assertRaises(RuntimeError):
                w.wait_frame(fid, 10)
            s = w.snapshot()
            self.assertEqual(s.state, State.ERROR)
            self.assertIn("code 17", s.error)
            # the last valid frame remains, but ImageReady is False
            self.assertEqual(s.last_frame.frame_id, 1)
            self.assertFalse(s.image_ready)
            w.wait_state(lambda s: not s.restarting, 30)
            self.assertNotEqual(w.child_pid(), pid)
            rec = w.wait_frame(w.start_exposure(2000, 1.0, mode_id=SMALL, roi=Roi(0, 0, 8, 8)), 10)
            self.assertEqual(rec.frame_id, 3)
        finally:
            w.disconnect()
        self.assertEqual(shm_files(w), [])

    def test_disconnect_during_exposure_and_reconnect(self):
        w = worker()
        w.connect(timeout=30)
        w.start_exposure(30_000_000, 1.0, mode_id=SMALL)
        w.wait_state(lambda s: s.state == State.EXPOSING, 10)
        pid = w.child_pid()
        t0 = time.monotonic()
        w.disconnect()
        self.assertLess(time.monotonic() - t0, 3)
        self.assertEqual(w.snapshot().state, State.DISCONNECTED)
        with self.assertRaises(ProcessLookupError):
            for _ in range(50):
                os.kill(pid, 0)
                time.sleep(0.05)
        w.connect(timeout=30)
        rec = w.wait_frame(w.start_exposure(1000, 1.0, mode_id=SMALL, roi=Roi(0, 0, 8, 8)), 10)
        self.assertIsNotNone(rec)
        w.disconnect()
        self.assertEqual(shm_files(w), [])

    def test_rapid_connect_disconnect(self):
        # ConformU: Connect/Disconnect in quick succession, also concurrently (regression: two supervisors)
        w = worker()
        try:
            for _ in range(5):
                w.connect(wait=False)
                w.disconnect()
            def quiet(f):
                def run():
                    try:
                        f()
                    except NotConnectedError:
                        pass   # connect interrupted by a concurrent disconnect – expected
                return run

            threads = [threading.Thread(target=quiet(f)) for f in (w.connect, w.disconnect, w.connect) * 3]
            for t in threads:
                t.start()
            for t in threads:
                t.join(60)
            w.connect(timeout=30)
            rec = w.wait_frame(w.start_exposure(1000, 1.0, mode_id=SMALL, roi=Roi(0, 0, 8, 8)), 10)
            self.assertIsNotNone(rec)
            supervisors = [t for t in threading.enumerate() if t.name == "camera-supervisor"]
            self.assertEqual(len(supervisors), 1)
        finally:
            w.disconnect()
        self.assertEqual(shm_files(w), [])
        self.assertEqual([t for t in threading.enumerate() if t.name == "camera-supervisor"], [])

    def test_release_previous_on_start(self):
        w = CameraWorker(sim(), allow_unverified=True, release_previous_on_start=True)
        w.connect(timeout=30)
        try:
            rec = w.wait_frame(w.start_exposure(1000, 1.0, mode_id=SMALL, roi=Roi(0, 0, 8, 8)), 10)
            self.assertIs(w.snapshot().last_frame, rec)
            w.start_exposure(300_000, 1.0, mode_id=SMALL, roi=Roi(0, 0, 8, 8))
            self.assertIsNone(w.snapshot().last_frame)      # released right at start
            w.wait_state(lambda s: s.image_ready, 10)
        finally:
            w.disconnect()

    def test_forkserver_start_method(self):
        w = CameraWorker(sim(), allow_unverified=True, mp_context="forkserver")
        try:
            for _ in range(2):                               # repeated connect through the forkserver
                w.connect(timeout=30)
                rec = w.wait_frame(w.start_exposure(1000, 1.0, mode_id=SMALL, roi=Roi(0, 0, 8, 8)), 10)
                self.assertIsNotNone(rec)
                w.disconnect()
        finally:
            w.disconnect()
        self.assertEqual(shm_files(w), [])

    def test_keep_open_standby(self):
        w = CameraWorker(sim(open_s=0.5), allow_unverified=True, keep_open=True)
        try:
            w.prewarm()                                      # open into standby: disconnected from outside
            self.assertFalse(w.snapshot().connected)
            with self.assertRaises(NotConnectedError):
                w.start_exposure(1000, 1.0, mode_id=SMALL)
            w.connect(timeout=30)                            # waits for the open to finish
            pid = w.child_pid()
            rec = w.wait_frame(w.start_exposure(1000, 1.0, mode_id=SMALL, roi=Roi(0, 0, 8, 8)), 10)
            self.assertIsNotNone(rec)
            w.disconnect()                                   # the process stays, the session ends
            s = w.snapshot()
            self.assertEqual(s.state, State.DISCONNECTED)
            self.assertFalse(s.image_ready)
            self.assertIsNone(s.last_frame)
            self.assertEqual(w.child_pid(), pid)
            t0 = time.monotonic()
            w.connect(timeout=30)                            # immediately, without opening the camera
            self.assertLess(time.monotonic() - t0, 0.3)
            self.assertEqual(w.child_pid(), pid)
            self.assertIsNone(w.snapshot().last_frame)
            # disconnect during an exposure: abort, new process in standby, the next session works
            w.start_exposure(5_000_000, 1.0, mode_id=SMALL, roi=Roi(0, 0, 8, 8))
            w.wait_state(lambda s: s.state == State.EXPOSING, 10)
            w.disconnect()
            self.assertFalse(w.snapshot().connected)
            w.connect(timeout=30)
            rec = w.wait_frame(w.start_exposure(1000, 1.0, mode_id=SMALL, roi=Roi(0, 0, 8, 8)), 20)
            self.assertIsNotNone(rec)
            self.assertNotEqual(w.child_pid(), pid)
        finally:
            w.shutdown()
        self.assertIsNone(w.child_pid())
        self.assertEqual(shm_files(w), [])
        self.assertEqual([t for t in threading.enumerate() if t.name == "camera-supervisor"], [])

    def test_user_limits(self):
        w = CameraWorker(sim(), allow_unverified=True,
                         user_limits={SMALL: LimitSet(Range(1000, 2_000_000), Range(1.0, 4.0))})
        w.connect(timeout=30)
        try:
            with self.assertRaises(LimitError) as c:
                w.start_exposure(3_000_000, 1.0, mode_id=SMALL)
            self.assertEqual(c.exception.layer, "user")
            self.assertEqual(w.limits(SMALL).effective.gain, Range(1.0, 4.0))
        finally:
            w.disconnect()

    def test_unverified_mode_rejected_by_default(self):
        w = CameraWorker(sim(include_probed=False))
        w.connect(timeout=30)
        try:
            # the simulator without include_probed offers only the verified modes
            self.assertEqual([m.id for m in w.snapshot().info.sensor.modes], ["2028x1520_12bit", "4056x3040_12bit"])
            with self.assertRaises(KeyError):
                w.start_exposure(1000, 1.0, mode_id=SMALL)
        finally:
            w.disconnect()


if __name__ == "__main__":
    unittest.main()
