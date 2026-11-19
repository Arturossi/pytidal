"""Per-track compressor and limiter."""
import math
import unittest

import numpy as np

from pytidal import note, s, stack
from pytidal.audio import Mixer, _Dynamics, _dynamics_settings, iter_tracks, render

SR = 44100


def db(x):
    return 20 * math.log10(max(float(x), 1e-12))


def sine(amp, seconds=1.0, freq=200.0):
    t = np.arange(int(seconds * SR)) / SR
    return (amp * np.sin(2 * np.pi * freq * t))[:, None] * np.ones((1, 2))


def run(dyn, x, block=512):
    return np.concatenate([dyn.process(x[i:i + block]) for i in range(0, len(x), block)])


def peak(x):
    return float(np.abs(x).max())


class SettingsTests(unittest.TestCase):
    def test_defaults_and_overrides(self):
        s1 = _dynamics_settings({"compressor": -20})
        self.assertEqual((s1["threshold"], s1["ratio"], s1["attack"], s1["release"], s1["makeup"], s1["ceiling"]),
                         (-20.0, 4.0, 0.01, 0.15, 0.0, None))
        s2 = _dynamics_settings({"compressor": 0, "compressorratio": 10, "compressorattack": 0.002, "compressorrelease": 0.5,
                                 "compressorgain": 3, "limiter": -1})
        self.assertEqual((s2["threshold"], s2["ratio"], s2["attack"], s2["release"], s2["makeup"], s2["ceiling"]),
                         (0.0, 10.0, 0.002, 0.5, 3.0, -1.0))
        self.assertIsNone(_dynamics_settings({"gain": 1}))
        self.assertEqual(_dynamics_settings({"limiter": -3})["threshold"], None)

    def test_a_ratio_below_one_is_raised_to_one(self):
        self.assertEqual(_dynamics_settings({"compressor": -10, "compressorratio": 0.3})["ratio"], 1.0)


class CompressorTests(unittest.TestCase):
    def make(self, **kw):
        d = _Dynamics(SR)
        d.settings = _dynamics_settings({"compressor": -20, **kw})
        return d

    def test_a_loud_steady_tone_is_brought_down_by_the_ratio(self):
        out = run(self.make(), sine(0.5, 1.5))                         # -6 dB, 14 dB over the threshold
        settled = peak(out[int(1.0 * SR):])
        expected = -6.0 - 14.0 * (1 - 1 / 4)                           # 4:1 leaves a quarter of the excess
        self.assertAlmostEqual(db(settled), expected, delta=0.7)

    def test_a_quiet_tone_below_the_threshold_is_untouched(self):
        x = sine(0.05)                                                 # -26 dB
        self.assertTrue(np.allclose(run(self.make(), x), x, atol=1e-6))

    def test_a_higher_ratio_squeezes_more(self):
        a = peak(run(self.make(compressorratio=2), sine(0.5, 1.5))[int(SR):])
        b = peak(run(self.make(compressorratio=20), sine(0.5, 1.5))[int(SR):])
        self.assertLess(b, a)

    def test_attack_and_release_times(self):
        d = self.make(compressorattack=0.05, compressorrelease=0.3)
        loud = run(d, sine(0.5, 0.5))
        early, late = peak(loud[: SR // 100]), peak(loud[-SR // 20:])
        self.assertGreater(early, 1.6 * late)                          # it takes a moment to clamp down
        quiet = run(d, sine(0.02, 1.0))
        self.assertLess(peak(quiet[: SR // 50]), 0.02 * 0.9)           # still turned down right after the loud part
        self.assertAlmostEqual(peak(quiet[-SR // 20:]), 0.02, delta=0.002)   # and recovered a second later

    def test_makeup_gain_lifts_the_result(self):
        plain = peak(run(self.make(), sine(0.5, 1.5))[int(SR):])
        lifted = peak(run(self.make(compressorgain=6), sine(0.5, 1.5))[int(SR):])
        self.assertAlmostEqual(db(lifted) - db(plain), 6.0, delta=0.3)

    def test_the_state_carries_across_blocks(self):
        x = sine(0.5, 1.0)
        one = _Dynamics(SR)
        one.settings = self.make().settings
        a = one.process(x)
        two = self.make()
        b = np.concatenate([two.process(x[i:i + 512]) for i in range(0, len(x), 512)])
        self.assertTrue(np.allclose(a[: len(b)], b[: len(a)], atol=1e-9))

    def test_gain_changes_are_smooth_not_steps(self):
        out = run(self.make(compressorattack=0.001), np.concatenate([sine(0.01, 0.2), sine(0.9, 0.2)]))
        steps = np.abs(np.diff(out[:, 0]))
        self.assertLess(float(steps.max()), 0.15)


class LimiterTests(unittest.TestCase):
    def make(self, ceiling):
        d = _Dynamics(SR)
        d.settings = _dynamics_settings({"limiter": ceiling})
        return d

    def test_nothing_passes_the_ceiling(self):
        x = np.concatenate([sine(0.1, 0.2), sine(3.0, 0.2), sine(0.1, 0.2)])
        out = run(self.make(-3), x)
        self.assertLessEqual(peak(out), 10 ** (-3 / 20) + 1e-9)
        self.assertGreater(peak(out), 10 ** (-3 / 20) * 0.9)           # it limits, it does not squash everything

    def test_quiet_sound_passes_unchanged(self):
        x = sine(0.2)
        self.assertTrue(np.allclose(run(self.make(-1), x), x))

    def test_it_lets_go_afterwards(self):
        x = np.concatenate([sine(4.0, 0.1), sine(0.3, 0.6)])
        out = run(self.make(-6), x)
        self.assertAlmostEqual(peak(out[-SR // 20:]), 0.3, delta=0.01)

    def test_a_compressor_and_a_limiter_work_together(self):
        d = _Dynamics(SR)
        d.settings = _dynamics_settings({"compressor": -18, "compressorratio": 3, "limiter": -2})
        out = run(d, sine(2.0, 1.0))
        self.assertLessEqual(peak(out), 10 ** (-2 / 20) + 1e-9)


class PerTrackTests(unittest.TestCase):
    LOUD = {"s": "sine", "note": 69, "gain": 1.0}

    def levels(self, extra_first):
        m = Mixer(SR, master=1.0, limit=False)
        m.add(0, {**self.LOUD, **extra_first}, 1.5, track="d1")
        m.add(0, {**self.LOUD, "note": 76, "gain": 0.6}, 1.5, track="d2")
        out = np.concatenate([m.process(512) for _ in range(int(1.5 * SR) // 512)])
        return out

    def test_only_the_track_that_asks_is_compressed(self):
        plain = self.levels({})
        squeezed = self.levels({"compressor": -30, "compressorratio": 10})
        # d1 (440 Hz) gets quieter, d2 (659 Hz) is untouched
        spec = lambda x, f: float(abs(np.fft.rfft(x[SR:SR + 8192, 0] * np.hanning(8192)))[int(f * 8192 / SR)])
        self.assertLess(spec(squeezed, 440), 0.6 * spec(plain, 440))
        self.assertAlmostEqual(spec(squeezed, 659) / spec(plain, 659), 1.0, delta=0.05)

    def test_sounds_without_the_control_on_that_track_are_compressed_with_it(self):
        m = Mixer(SR, master=1.0, limit=False)
        m.add(0, {**self.LOUD, "compressor": -30, "compressorratio": 10}, 1.0, track="d1")
        m.add(int(0.5 * SR), {**self.LOUD, "note": 76}, 1.0, track="d1")          # no control, same track
        self.assertEqual(list(m.track_fx), ["d1"])

    def test_the_limiter_holds_a_whole_track(self):
        m = Mixer(SR, master=1.0, limit=False)
        for k in range(4):
            m.add(0, {**self.LOUD, "note": 60 + 7 * k, "limiter": -6, "gain": 1.2}, 1.0, track="d1")
        out = np.concatenate([m.process(512) for _ in range(SR // 512)])
        self.assertLessEqual(peak(out), 10 ** (-6 / 20) + 1e-6)

    def test_offline_render_of_named_tracks_compresses_each_one(self):
        loud = note("a4").s("sine").gain(1).legato(1)
        quiet = note("e5").s("sine").gain(0.6)
        separate = render({"d1": loud.compressor(-30).compressorratio(10), "d2": quiet}, 1, 1.0, tail=0.2, master=1.0)
        together = render({"d1": loud, "d2": quiet}, 1, 1.0, tail=0.2, master=1.0)
        spec = lambda x, f: float(abs(np.fft.rfft(x[SR // 2:SR // 2 + 8192, 0] * np.hanning(8192)))[int(f * 8192 / SR)])
        self.assertLess(spec(separate, 440), 0.6 * spec(together, 440))
        self.assertAlmostEqual(spec(separate, 659) / spec(together, 659), 1.0, delta=0.05)

    def test_stems_get_their_own_compressor_and_the_pattern_form_still_works(self):
        loud = note("a4").s("sine").gain(1).compressor(-30).compressorratio(10)
        stems = dict(iter_tracks({"d1": loud, "d2": s("hh*4")}, 1, 1.0))
        plain = dict(iter_tracks({"d1": note("a4").s("sine").gain(1), "d2": s("hh*4")}, 1, 1.0))
        late = lambda x: float(np.sqrt(np.mean(x[SR // 2: SR] ** 2)))
        self.assertLess(late(stems["d1"]), 0.6 * late(plain["d1"]))
        self.assertTrue(np.allclose(stems["d2"], plain["d2"]))
        anonymous = render(stack(loud, s("hh*4")), 1, 1.0)               # a plain pattern still renders
        self.assertTrue(np.isfinite(anonymous).all())

    def test_the_controls_chain(self):
        v = note("c3").compressor(-18).compressorratio(6).compressorattack(0.02).compressorrelease(0.2) \
            .compressorgain(2).limiter(-1).query_arc(0, 1)[0].value
        self.assertEqual((v["compressor"], v["compressorratio"], v["limiter"]), (-18, 6, -1))

    def test_clear_forgets_the_settings(self):
        m = Mixer(SR)
        m.add(0, {**self.LOUD, "compressor": -20}, 0.5, track="d1")
        m.clear()
        self.assertEqual(m.track_fx, {})


if __name__ == "__main__":
    unittest.main()
