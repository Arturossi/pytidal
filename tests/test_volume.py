"""The volume knob, the per-track faders and the track meters."""
import http.client
import json
import unittest

import numpy as np

from pytidal import ListSink, Scheduler
from pytidal.audio import Mixer
from pytidal.repl import build_namespace
from pytidal.web import Gui

SR = 44100
NOTE = {"s": "sine", "note": 69, "gain": 1.0, "attack": 0.001, "release": 0.01}


def level(out, a=0.1, b=0.4):
    return float(np.sqrt(np.mean(out[int(a * SR): int(b * SR)] ** 2)))


def run(mixer, seconds=0.6):
    return np.concatenate([mixer.process(512) for _ in range(int(seconds * SR) // 512)])


def one(extra=None, track="d1", **kw):
    m = Mixer(SR, master=1.0, limit=False)
    for k, v in kw.items():
        getattr(m, k)(v) if callable(getattr(m, k, None)) else setattr(m, k, v)
    m.add(0, {**NOTE, **(extra or {})}, 1.0, track=track)
    return m


class MasterVolumeTests(unittest.TestCase):
    def test_the_knob_scales_the_whole_output(self):
        full = level(run(one()))
        half = level(run(one(set_volume=0.5)))
        self.assertAlmostEqual(half / full, 0.5, delta=0.02)
        louder = level(run(one(set_volume=1.5)))
        self.assertAlmostEqual(louder / full, 1.5, delta=0.03)

    def test_zero_is_silent_and_values_are_clamped(self):
        self.assertEqual(float(np.abs(run(one(set_volume=0.0))[512:]).max()), 0.0)          # after the one-block ramp
        m = Mixer(SR)
        m.set_volume(9)
        self.assertEqual(m.volume, 2.0)
        m.set_volume(-1)
        self.assertEqual(m.volume, 0.0)

    def test_a_change_while_playing_is_smooth(self):
        m = one()
        run(m, 0.2)
        m.set_volume(0.0)
        out = m.process(512)[:, 0]
        self.assertLess(float(np.abs(np.diff(out)).max()), 0.2)           # a ramp over the block, not a cut
        self.assertLess(abs(float(out[-1])), 0.05)

    def test_the_default_is_as_written(self):
        self.assertEqual(Mixer(SR).volume, 1.0)
        a, b = run(one()), run(one(set_volume=1.0))
        self.assertTrue(np.array_equal(a, b))


class TrackFaderTests(unittest.TestCase):
    def two(self, **volumes):
        m = Mixer(SR, master=1.0, limit=False)
        m.add(0, {**NOTE, "note": 57}, 1.0, track="d1")                # 220 Hz
        m.add(0, {**NOTE, "note": 76}, 1.0, track="d2")                # ~659 Hz
        for track, v in volumes.items():
            m.set_track_volume(track, v)
        return run(m)

    def spec(self, out, f):
        n = 8192
        seg = out[int(0.2 * SR): int(0.2 * SR) + n, 0] * np.hanning(n)
        return float(np.abs(np.fft.rfft(seg))[int(round(f * n / SR))])

    def test_only_that_track_changes(self):
        plain = self.two()
        softer = self.two(d1=0.25)
        self.assertAlmostEqual(self.spec(softer, 220) / self.spec(plain, 220), 0.25, delta=0.03)
        self.assertAlmostEqual(self.spec(softer, 659) / self.spec(plain, 659), 1.0, delta=0.03)

    def test_a_fader_also_scales_what_the_track_sends_to_the_reverb(self):
        def tail(volume):
            m = Mixer(SR, master=1.0, limit=False)
            m.add(0, {**NOTE, "room": 1, "release": 0.05}, 0.2, track="d1")
            m.set_track_volume("d1", volume)
            return level(run(m, 1.0), 0.5, 0.9)

        self.assertAlmostEqual(tail(0.5) / tail(1.0), 0.5, delta=0.05)

    def test_the_fader_works_with_mute_and_solo(self):
        m = Mixer(SR, master=1.0, limit=False)
        m.add(0, NOTE, 1.0, track="d1")
        m.set_track_volume("d1", 0.5)
        m.set_silenced({"d1"})
        self.assertEqual(float(np.abs(run(m, 0.3)[int(0.1 * SR):]).max()), 0.0)
        m.set_silenced(set())
        self.assertGreater(float(np.abs(run(m, 0.3)).max()), 0.05)

    def test_clamping_and_the_default(self):
        m = Mixer(SR)
        m.set_track_volume("d1", 7)
        self.assertEqual(m.track_volume["d1"], 2.0)
        m.set_track_volume("d1", -3)
        self.assertEqual(m.track_volume["d1"], 0.0)
        a = self.two()
        b = self.two(d1=1.0, d2=1.0)
        self.assertTrue(np.array_equal(a, b))


class MeterTests(unittest.TestCase):
    def test_levels_follow_each_track(self):
        m = Mixer(SR, master=1.0, limit=False)
        m.add(0, {**NOTE, "gain": 1.0}, 1.0, track="d1")
        m.add(0, {**NOTE, "gain": 0.3, "note": 76}, 1.0, track="d2")
        for _ in range(20):
            m.process(512)
        lv = m.levels()
        self.assertGreater(lv["d1"], 3 * lv["d2"])
        self.assertGreater(lv["d2"], 0.01)
        self.assertLessEqual(lv["d1"], 1.1)

    def test_levels_include_the_master_and_the_faders(self):
        def d1(volume, track_volume):
            m = Mixer(SR, master=1.0, limit=False)
            m.set_volume(volume)
            m.set_track_volume("d1", track_volume)
            m.add(0, NOTE, 1.0, track="d1")
            for _ in range(20):
                m.process(512)
            return m.levels()["d1"]

        self.assertAlmostEqual(d1(0.5, 1.0) / d1(1.0, 1.0), 0.5, delta=0.05)
        self.assertAlmostEqual(d1(1.0, 0.5) / d1(1.0, 1.0), 0.5, delta=0.05)

    def test_they_rise_at_once_fall_slowly_and_then_disappear(self):
        m = Mixer(SR, master=1.0, limit=False)
        m.add(0, {**NOTE, "release": 0.01}, 0.1, track="d1")
        for _ in range(4):
            m.process(512)
        peak = m.levels()["d1"]
        for _ in range(15):
            m.process(512)
        later = m.levels().get("d1", 0.0)
        self.assertLess(later, peak)
        self.assertGreater(later, 0.0)                                      # still falling, not cut off
        for _ in range(200):
            m.process(512)
        self.assertEqual(m.levels(), {})

    def test_notes_without_a_track_are_reported_under_an_underscore(self):
        m = Mixer(SR, master=1.0)
        m.add(0, NOTE, 1.0)
        for _ in range(10):
            m.process(512)
        self.assertIn("_", m.levels())


class SinkMethodTests(unittest.TestCase):
    def test_live_and_pulse_sinks_pass_the_calls_to_their_mixer(self):
        from pytidal.audio import LiveAudioSink, PulseSink

        for cls in (LiveAudioSink, PulseSink):
            sink = cls.__new__(cls)
            sink.mixer = Mixer(SR)
            sink.set_volume(0.3)
            sink.set_track_volume("d1", 0.4)
            self.assertEqual((sink.mixer.volume, sink.mixer.track_volume["d1"]), (0.3, 0.4))
            self.assertEqual(sink.levels(), {})


class Sink(ListSink):
    def __init__(self):
        super().__init__()
        self.mixer = Mixer(SR, master=1.0)


class PageTests(unittest.TestCase):
    def make(self, sink=None):
        self.sink = sink or Sink()
        self.sched = Scheduler(self.sink, cps=0.5)
        self.gui = Gui(self.sched, build_namespace(self.sched), None, port=0, token="t")
        self.gui.start()

    def tearDown(self):
        self.gui.stop()
        self.sched.stop()

    def post(self, path, body):
        conn = http.client.HTTPConnection("127.0.0.1", self.gui.port, timeout=5)
        conn.request("POST", path, json.dumps(body), {"Host": f"127.0.0.1:{self.gui.port}", "X-Pytidal-Token": "t",
                                                       "Content-Type": "application/json"})
        r = conn.getresponse()
        data = json.loads(r.read())
        conn.close()
        return r.status, data

    def test_the_page_sets_the_master_volume_and_the_faders(self):
        self.make()
        status, st = self.post("/api/volume", {"track": None, "value": 0.6})
        self.assertEqual(status, 200)
        self.assertEqual(st["volume"]["master"], 0.6)
        self.assertEqual(self.sink.mixer.volume, 0.6)
        st = self.post("/api/volume", {"track": "d2", "value": 1.25})[1]
        self.assertEqual(st["volume"]["tracks"], {"d2": 1.25})
        self.assertEqual(self.sink.mixer.track_volume["d2"], 1.25)
        self.assertTrue(st["volume"]["available"])

    def test_values_are_checked(self):
        self.make()
        self.assertEqual(self.post("/api/volume", {"track": None, "value": "loud"})[0], 400)
        self.assertEqual(self.post("/api/volume", {"track": None})[0], 400)
        self.assertEqual(self.post("/api/volume", {"track": None, "value": 99})[1]["volume"]["master"], 2.0)

    def test_without_an_audio_sink_it_is_remembered_but_flagged_unavailable(self):
        self.make(sink=ListSink())
        st = self.post("/api/volume", {"track": None, "value": 0.4})[1]
        self.assertEqual(st["volume"]["master"], 0.4)
        self.assertFalse(st["volume"]["available"])
        self.assertEqual(self.gui.levels(), {})

    def test_the_event_stream_carries_the_track_levels(self):
        self.make()
        self.sink.mixer.add(0, NOTE, 1.0, track="d1")
        for _ in range(20):
            self.sink.mixer.process(512)
        conn = http.client.HTTPConnection("127.0.0.1", self.gui.port, timeout=5)
        conn.request("GET", "/api/events?t=t", headers={"Host": f"127.0.0.1:{self.gui.port}"})
        r = conn.getresponse()
        r.fp.readline()
        payload = json.loads(r.fp.readline()[len(b"data: "):])
        conn.close()
        self.assertGreater(payload["levels"]["d1"], 0.05)
        self.assertEqual(payload["volume"]["master"], 1.0)


if __name__ == "__main__":
    unittest.main()
