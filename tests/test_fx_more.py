"""Flanger, ring modulation, ping-pong echo, reverb damping, and LFOs that run across notes (lfosync)."""
import unittest

import numpy as np

from pytidal import note
from pytidal.audio import Mixer, _Delay, _Reverb, _modulation, render, render_voice

SR = 44100


def rms(x):
    return float(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)))


def band(x, lo, hi):
    """Energy of the part of x between lo and hi Hz."""
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    f = np.fft.rfftfreq(len(x), 1 / SR)
    return float(np.sqrt(np.mean(spec[(f >= lo) & (f <= hi)] ** 2)))


def noise(seconds=2.0, seed=0):
    return np.random.default_rng(seed).standard_normal(int(seconds * SR))


class FlangerTests(unittest.TestCase):
    def test_a_fixed_delay_makes_comb_notches(self):
        x = noise()
        y = _modulation(x, {"flanger": 1.0, "flangerdepth": 0, "flangerdelay": 2.0, "flangerfeedback": 0}, SR)
        # 2 ms: notches at 250, 750, ... and peaks at 500, 1000, ...
        self.assertLess(band(y, 240, 260), 0.2 * band(y, 490, 510))
        self.assertLess(band(y, 740, 760), 0.2 * band(y, 990, 1010))
        self.assertAlmostEqual(band(x, 240, 260) / band(x, 490, 510), 1.0, delta=0.3)       # the dry noise is flat

    def test_feedback_makes_the_peaks_stronger(self):
        x = noise()
        plain = _modulation(x, {"flanger": 1.0, "flangerdepth": 0, "flangerfeedback": 0}, SR)
        fb = _modulation(x, {"flanger": 1.0, "flangerdepth": 0, "flangerfeedback": 0.8}, SR)
        self.assertGreater(band(fb, 490, 510), 1.3 * band(plain, 490, 510))

    def test_the_sweep_moves_the_notches_over_time(self):
        x = noise(4.0)
        y = _modulation(x, {"flanger": 0.5, "flangerdepth": 0.9, "flangerfeedback": 0}, SR)
        spectra = [np.abs(np.fft.rfft(y[int(t * SR): int(t * SR) + 4096] * np.hanning(4096))) for t in (0.0, 1.0)]
        self.assertGreater(float(np.abs(np.log(spectra[0][50:400] + 1e-9) - np.log(spectra[1][50:400] + 1e-9)).mean()), 0.5)

    def test_off_means_untouched_and_it_reaches_the_audio_pipeline(self):
        x = noise(0.2)
        self.assertTrue(np.array_equal(_modulation(x, {}, SR), x))
        a = render_voice({"s": "saw", "note": 48, "gain": 1.0}, 0.5)
        b = render_voice({"s": "saw", "note": 48, "gain": 1.0, "flanger": 0.5}, 0.5)
        self.assertFalse(np.allclose(a, b))
        self.assertTrue(np.isfinite(b).all())
        self.assertEqual(note("c3").flanger(0.5).flangerdepth(0.5).query_arc(0, 1)[0].value["flanger"], 0.5)


class RingTests(unittest.TestCase):
    def test_a_ring_makes_sum_and_difference_tones(self):
        t = np.arange(SR) / SR
        x = np.sin(2 * np.pi * 1000 * t)
        y = _modulation(x, {"ring": 200.0}, SR)
        self.assertGreater(band(y, 790, 810), 20 * band(y, 995, 1005))
        self.assertGreater(band(y, 1190, 1210), 20 * band(y, 995, 1005))

    def test_depth_blends_the_original_back(self):
        t = np.arange(SR) / SR
        x = np.sin(2 * np.pi * 1000 * t)
        half = _modulation(x, {"ring": 200.0, "ringdepth": 0.5}, SR)
        self.assertGreater(band(half, 995, 1005), 0.3 * band(x, 995, 1005))
        none = _modulation(x, {"ring": 200.0, "ringdepth": 0}, SR)
        self.assertTrue(np.allclose(none, x))


class PingPongTests(unittest.TestCase):
    def echoes(self, ping):
        m = Mixer(SR, master=1.0, limit=False)
        m.add(0, {"s": "sine", "note": 72, "gain": 1.0, "delay": 1, "delaytime": 0.2, "delayfeedback": 0.7,
                  "pingpong": ping, "attack": 0.001, "release": 0.01}, 0.08)
        out = np.concatenate([m.process(512) for _ in range(int(1.2 * SR) // 512)])
        window = lambda k: out[int((0.2 * k + 0.01) * SR): int((0.2 * k + 0.07) * SR)]
        return [(rms(window(k)[:, 0]), rms(window(k)[:, 1])) for k in (1, 2, 3)]

    def test_the_echoes_alternate_between_the_ears(self):
        e = self.echoes(1)
        self.assertGreater(e[0][0], 5 * e[0][1])                 # first echo on the left
        self.assertGreater(e[1][1], 5 * e[1][0])                 # second on the right
        self.assertGreater(e[2][0], 5 * e[2][1])                 # third on the left again

    def test_a_normal_echo_stays_centred(self):
        e = self.echoes(0)
        for left, right in e:
            self.assertAlmostEqual(left / right, 1.0, delta=0.15)

    def test_the_two_kinds_use_separate_buses(self):
        m = Mixer(SR, master=1.0)
        for ping in (0, 1):
            m.add(0, {"s": "sine", "note": 60, "delay": 0.5, "pingpong": ping}, 0.1)
        self.assertEqual(len({v[5] for v in m.voices}), 2)

    def test_the_delay_class_alone(self):
        d = _Delay(SR, 0.1, 0.5, pingpong=True)
        x = np.zeros((SR // 2, 2))
        x[0] = [1.0, 1.0]
        out = d.process(x)
        self.assertGreater(abs(out[int(0.1 * SR), 0]), 0.5)
        self.assertEqual(float(abs(out[int(0.1 * SR), 1])), 0.0)


class EchoOfShortSoundsTests(unittest.TestCase):
    """A bus must not be switched off while its first echo or reverb tail has yet to come out."""

    def test_the_echo_of_a_short_hit_arrives(self):
        m = Mixer(SR, master=1.0, limit=False)
        m.add(0, {"s": "hh", "gain": 1.0, "delay": 1, "delaytime": 0.25, "delayfeedback": 0.5}, 0.05)
        out = np.concatenate([m.process(512) for _ in range(SR // 512)])
        self.assertGreater(rms(out[int(0.25 * SR): int(0.30 * SR)]), 0.01)         # the first echo
        self.assertGreater(rms(out[int(0.50 * SR): int(0.55 * SR)]), 0.002)        # and the second

    def test_the_reverb_of_a_tiny_click_arrives(self):
        m = Mixer(SR, master=1.0, limit=False)
        m.add(0, {"s": "noise", "gain": 1.0, "room": 1, "attack": 0.0005, "release": 0.0005, "sustain": 1}, 0.0005)
        out = np.concatenate([m.process(512) for _ in range(SR // 512)])
        self.assertGreater(rms(out[2000: 12000]), 1e-4)

    def test_a_finished_bus_is_still_switched_off(self):
        m = Mixer(SR, master=1.0, limit=False)
        m.add(0, {"s": "hh", "gain": 1.0, "delay": 1, "delaytime": 0.05, "delayfeedback": 0.2}, 0.05)
        for _ in range(3 * SR // 512):
            m.process(512)
        self.assertTrue(all(bus.quiet for bus in m._buses.values()))


class DampTests(unittest.TestCase):
    def tail(self, damp):
        r = _Reverb(SR, 0.9, damp)
        x = np.zeros(SR)
        x[:200] = np.random.default_rng(3).standard_normal(200)
        return r.process(x)[:, 0]

    def test_damping_darkens_the_tail(self):
        bright, dark = self.tail(0.0), self.tail(1.0)
        high = lambda y: band(y[2000:], 6000, 12000) / band(y[2000:], 100, 1000)
        self.assertLess(high(dark), 0.25 * high(bright))

    def test_zero_damping_is_the_old_reverb(self):
        a, b = _Reverb(SR, 0.9), _Reverb(SR, 0.9, 0.0)
        x = np.random.default_rng(4).standard_normal(4096)
        self.assertTrue(np.array_equal(a.process(x), b.process(x)))

    def test_the_filter_state_carries_over_between_blocks(self):
        x = np.random.default_rng(5).standard_normal(4096)
        one = _Reverb(SR, 0.9, 0.7).process(x)
        two = _Reverb(SR, 0.9, 0.7)
        pieces = np.concatenate([two.process(x[i:i + 512]) for i in range(0, 4096, 512)])
        self.assertTrue(np.allclose(one, pieces, atol=1e-9))

    def test_the_control_works_through_the_mixer(self):
        def tail(damp):
            m = Mixer(SR, master=1.0, limit=False)
            m.add(0, {"s": "noise", "gain": 1.0, "room": 1, "damp": damp, "release": 0.01, "decay": 0.05, "sustain": 0}, 0.05)
            out = np.concatenate([m.process(512) for _ in range(SR // 512)])
            return out[SR // 4:, 0]

        a, b = tail(0), tail(1)
        self.assertLess(band(b, 6000, 12000) / band(b, 100, 1000), 0.3 * band(a, 6000, 12000) / band(a, 100, 1000))


class FreeLfoTests(unittest.TestCase):
    BASE = {"s": "sine", "note": 69, "gain": 1.0, "tremolo": 1.0, "tremolodepth": 1.0, "attack": 0.001, "release": 0.01}

    def test_without_lfosync_every_note_starts_loud(self):
        a = render_voice({**self.BASE, "_t0": 0.5}, 0.5)
        self.assertGreater(rms(a[: SR // 50]), 0.1)                # the LFO restarts: full volume at the start

    def test_with_lfosync_a_note_starts_where_the_clock_is(self):
        start = render_voice({**self.BASE, "lfosync": 1, "_t0": 0.0}, 0.5)
        half = render_voice({**self.BASE, "lfosync": 1, "_t0": 0.5}, 0.5)      # half way round a 1 Hz wave: the quietest point
        self.assertGreater(rms(start[: SR // 50]), 10 * rms(half[: SR // 50]))

    def test_the_mixer_passes_the_start_time_in(self):
        def first_ms(at_seconds):
            m = Mixer(SR, master=1.0, limit=False)
            m.add(int(at_seconds * SR), {**self.BASE, "lfosync": 1}, 0.3)
            out = np.concatenate([m.process(512) for _ in range(int((at_seconds + 0.5) * SR) // 512)])
            a = int(at_seconds * SR)
            return rms(out[a: a + SR // 50])

        self.assertGreater(first_ms(0.0), 10 * first_ms(0.5))     # the same note, two moments of a 1 Hz tremolo

    def test_a_pattern_with_lfosync_keeps_one_wobble_across_its_notes(self):
        base = note("c4*4").s("sine").tremolo(1).tremolodepth(1).attack(0.001).release(0.01)
        synced = render(base.lfosync(1), 1, 1.0, tail=0.2, master=1.0)[:, 0]
        restarted = render(base, 1, 1.0, tail=0.2, master=1.0)[:, 0]
        ms = lambda audio, t: rms(audio[int(t * SR): int(t * SR) + SR // 50])
        self.assertGreater(ms(synced, 0.0), 0.05)                              # the first note starts at the top of the wave
        self.assertGreater(ms(restarted, 0.5), 0.05)                           # the third note restarts it...
        self.assertLess(ms(synced, 0.5), 0.1 * ms(restarted, 0.5))             # ...or finds the 1 Hz wave at its trough

    def test_other_lfos_follow_the_clock_too(self):
        for extra in ({"vibrato": 5.0}, {"panlfo": 2.0}, {"lplfo": 2.0, "cutoff": 800}, {"flanger": 1.0}, {"ring": 50}):
            a = render_voice({"s": "saw", "note": 48, "gain": 1.0, "lfosync": 1, "_t0": 0.013, **extra}, 0.4)
            b = render_voice({"s": "saw", "note": 48, "gain": 1.0, "lfosync": 1, "_t0": 0.0, **extra}, 0.4)
            self.assertFalse(np.allclose(a, b), extra)
            self.assertTrue(np.isfinite(a).all())


if __name__ == "__main__":
    unittest.main()

