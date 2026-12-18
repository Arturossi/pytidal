"""Per-track reverb size, echo time and echo feedback."""
import unittest

import numpy as np

from pytidal import note, s
from pytidal.audio import Mixer, _Reverb, _size_to_feedback, render

SR = 44100


def decay_time(size, threshold=1e-3):
    """Seconds until a reverb impulse response falls below `threshold` of its early peak."""
    rv = _Reverb(SR, _size_to_feedback(size))
    imp = np.zeros(512)
    imp[0] = 1.0
    sig = np.concatenate([rv.process(imp)] + [rv.process(np.zeros(512)) for _ in range(900)])
    mag = np.abs(sig).max(axis=1)
    peak = mag[:2000].max()
    idx = np.nonzero(mag > threshold * peak)[0]
    return idx[-1] / SR


def energy(audio, a, b):
    return float(np.sum(audio[int(a * SR): int(b * SR)] ** 2))


class ReverbSizeTests(unittest.TestCase):
    def test_bigger_size_means_longer_tail(self):
        t = [decay_time(x) for x in (0.0, 0.5, 1.0)]
        self.assertLess(t[0], t[1])
        self.assertLess(t[1], t[2])
        self.assertLess(t[0], 1.5)
        self.assertGreater(t[2], 2.5)

    def test_every_size_is_stable(self):
        for size in (0.0, 0.25, 0.5, 0.75, 1.0, 5.0, -3.0):   # out-of-range values are clamped
            rv = _Reverb(SR, _size_to_feedback(size))
            x = np.random.default_rng(0).uniform(-1, 1, 512 * 400) * 0.1
            y = np.concatenate([rv.process(x[i:i + 512]) for i in range(0, len(x), 512)])
            self.assertTrue(np.isfinite(y).all(), size)
            self.assertLess(float(np.abs(y).max()), 2.0, size)

    def test_sizes_stay_short_of_endless_ringing(self):
        self.assertAlmostEqual(_size_to_feedback(0.5), 0.855)
        self.assertAlmostEqual(_size_to_feedback(1.0), 0.93)

    def test_size_control_changes_the_rendered_tail(self):
        base = note("c4").s("sine").release(0.01).room(0.8)
        small = render(base.size(0.0), 1, 1.0, tail=4.0)
        large = render(base.size(1.0), 1, 1.0, tail=4.0)
        self.assertGreater(energy(large, 2.0, 4.0), 20 * energy(small, 2.0, 4.0) + 1e-9)

    def test_size_aliases_and_default(self):
        self.assertEqual(s("x").size(0.3).first_cycle()[0].value["size"], 0.3)
        self.assertEqual(s("x").roomsize(0.7).first_cycle()[0].value["size"], 0.7)
        self.assertEqual(s("x").sz(0.2).first_cycle()[0].value["size"], 0.2)


class EchoTests(unittest.TestCase):
    def blip(self, **extra):
        p = note("c4").s("sine").decay(0.03).sustain(0).delay(0.8)
        for k, v in extra.items():
            p = getattr(p, k)(v)
        return render(p, 1, 1.0, tail=3.0)

    def test_delaytime_sets_the_echo_position(self):
        quick = self.blip(delaytime=0.1)
        slow = self.blip(delaytime=0.4)
        self.assertGreater(energy(quick, 0.1, 0.16), 1e-4)
        self.assertLess(energy(slow, 0.1, 0.16), 1e-9)
        self.assertGreater(energy(slow, 0.4, 0.46), 1e-4)
        self.assertLess(energy(quick, 0.4, 0.46) , energy(quick, 0.1, 0.16))

    def test_default_echo_is_still_a_quarter_second(self):
        audio = self.blip()
        self.assertGreater(energy(audio, 0.25, 0.31), 1e-4)
        self.assertLess(energy(audio, 0.1, 0.16), 1e-9)

    def test_feedback_controls_how_many_echoes_follow(self):
        low = self.blip(delaytime=0.2, delayfeedback=0.1)
        high = self.blip(delaytime=0.2, delayfeedback=0.8)
        third_echo = (0.6, 0.66)
        self.assertGreater(energy(high, *third_echo), 100 * energy(low, *third_echo) + 1e-12)

    def test_feedback_never_runs_away(self):
        audio = self.blip(delaytime=0.05, delayfeedback=5.0)   # clamped to 0.95
        self.assertTrue(np.isfinite(audio).all())
        self.assertLessEqual(float(np.abs(audio).max()), 1.0)


class BusManagementTests(unittest.TestCase):
    def test_different_sizes_get_separate_reverbs(self):
        m = Mixer()
        m.add(0, {"s": "sine", "note": 60, "room": 0.5, "size": 0.1}, 0.2)
        m.add(0, {"s": "sine", "note": 60, "room": 0.5, "size": 0.9}, 0.2)
        m.add(0, {"s": "sine", "note": 64, "room": 0.5, "size": 0.9}, 0.2)
        m.process(512)
        self.assertEqual(len([k for k in m._buses if k[0] == "r"]), 2)

    def test_modulated_settings_cannot_create_endless_buses(self):
        m = Mixer()
        for i in range(60):
            m.add(0, {"s": "sine", "note": 60, "room": 0.5, "size": i / 60,
                      "delay": 0.5, "delaytime": 0.01 + i * 0.03, "delayfeedback": i / 70}, 0.1)
        m.process(512)
        self.assertLessEqual(len([k for k in m._buses if k[0] == "r"]), Mixer.MAX_BUSES)
        self.assertLessEqual(len([k for k in m._buses if k[0] == "d"]), Mixer.MAX_BUSES)

    def test_idle_buses_go_quiet_and_are_skipped(self):
        m = Mixer()
        m.add(0, {"s": "sine", "note": 60, "room": 0.8, "size": 0.0, "delay": 0.5}, 0.1)
        for _ in range(900):           # ~10 s
            m.process(512)
        self.assertTrue(all(b.quiet for b in m._buses.values()))
        out = m.process(512)
        self.assertEqual(float(np.abs(out).max()), 0.0)

    def test_a_quiet_bus_wakes_up_for_new_notes(self):
        m = Mixer()
        for _ in range(3):
            m.add(m.pos, {"s": "sine", "note": 60, "room": 0.8, "size": 0.0}, 0.05)
            for _ in range(700):
                m.process(512)
            self.assertTrue(all(b.quiet for b in m._buses.values()))
        m.add(m.pos, {"s": "sine", "note": 60, "room": 0.8, "size": 0.0}, 0.2)
        out = m.process(512)
        self.assertGreater(float(np.abs(out).max()), 0.01)
        self.assertFalse(any(b.quiet for b in m._buses.values()))


class RenderTailTests(unittest.TestCase):
    def test_tail_is_sized_to_the_effects_used(self):
        dry = render(s("bd"), 1, 1.0)
        big = render(s("bd").room(0.5).size(1.0), 1, 1.0)
        echoes = render(s("bd").delay(0.5).delaytime(1.0).delayfeedback(0.9), 1, 1.0)
        self.assertAlmostEqual(len(dry) / SR, 3.0, delta=0.01)       # 1 s of music + 2 s default tail
        self.assertGreater(len(big) / SR, 6.5)
        self.assertGreater(len(echoes) / SR, 8.0)

    def test_explicit_tail_is_respected(self):
        self.assertAlmostEqual(len(render(s("bd").room(1).size(1), 1, 1.0, tail=0.5)) / SR, 1.5, delta=0.01)


if __name__ == "__main__":
    unittest.main()
