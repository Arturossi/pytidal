"""Filter envelope and LFO, tremolo, vibrato, auto-pan and pitch envelope."""
import unittest

import numpy as np

from pytidal import s
from pytidal.audio import _stft_apply, render, render_voice

SR = 44100


def rms(x):
    return float(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)))


def band_power(x, lo, hi):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    f = np.fft.rfftfreq(len(x), 1 / SR)
    return float(spec[(f >= lo) & (f <= hi)].sum())


def seg(buf, t0, t1, ch=0):
    return buf[int(t0 * SR): int(t1 * SR), ch]


def peak_freq(x):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)), n=SR))     # zero-padded: 1 Hz bins
    return float(np.argmax(spec))


def steady(**extra):
    """A voice whose own envelope stays flat, so any change in level or tone comes from the effect."""
    return {"gain": 1.0, "attack": 0.001, "release": 0.01, **extra}


class FrameFilterTests(unittest.TestCase):
    def test_an_all_ones_response_is_transparent(self):
        x = np.random.default_rng(1).uniform(-1, 1, 20000)
        y = _stft_apply(x, lambda f, t: np.ones((len(t), len(f))), SR)
        self.assertLess(float(np.abs(y - x).max()), 1e-9)
        self.assertEqual(len(y), len(x))


class FilterEnvelopeTests(unittest.TestCase):
    def test_lpenv_opens_the_filter_at_the_start_and_closes_it(self):
        buf = render_voice(steady(s="white", cutoff=300, lpenv=4, lpdecay=0.3, lpsustain=0), 1.0)
        early, late = seg(buf, 0.0, 0.1), seg(buf, 0.7, 0.9)
        self.assertGreater(band_power(early, 2000, 6000) / len(early),
                           50 * band_power(late, 2000, 6000) / len(late))

    def test_negative_lpenv_starts_dark_and_opens(self):
        buf = render_voice(steady(s="white", cutoff=300, lpenv=-4, lpdecay=0.3, lpsustain=0), 1.0)
        early, late = seg(buf, 0.0, 0.1), seg(buf, 0.7, 0.9)
        self.assertGreater(band_power(late, 100, 250) / len(late), 20 * band_power(early, 100, 250) / len(early))

    def test_without_lpenv_the_tone_does_not_move(self):
        buf = render_voice(steady(s="white", cutoff=300), 1.0)
        # long windows and a normalised band power: noise in a short, narrow band is too random to compare
        a = band_power(seg(buf, 0.05, 0.35), 100, 250) / 0.3
        b = band_power(seg(buf, 0.6, 0.95), 100, 250) / 0.35
        self.assertTrue(0.5 < a / b < 2.0, a / b)

    def test_sustain_level_holds_the_filter_partly_open(self):
        closed = render_voice(steady(s="white", cutoff=300, lpenv=4, lpdecay=0.05, lpsustain=0), 1.0)
        half = render_voice(steady(s="white", cutoff=300, lpenv=4, lpdecay=0.05, lpsustain=0.5), 1.0)
        self.assertGreater(band_power(seg(half, 0.6, 0.9), 1000, 5000),
                           30 * band_power(seg(closed, 0.6, 0.9), 1000, 5000))

    def test_lplfo_wobbles_the_cutoff(self):
        buf = render_voice(steady(s="white", cutoff=500, lplfo=2, lplfodepth=2), 1.0)
        open_, shut = seg(buf, 0.1, 0.15), seg(buf, 0.35, 0.4)     # LFO at +1 (2 kHz) and -1 (125 Hz)
        self.assertGreater(band_power(open_, 1000, 3000), 20 * band_power(shut, 1000, 3000))

    def test_works_on_drums_and_through_a_pattern(self):
        plain = render_voice({"s": "sn", "gain": 1.0}, 0.5)
        swept = render_voice({"s": "sn", "gain": 1.0, "cutoff": 400, "lpenv": 3}, 0.5)
        self.assertTrue(np.isfinite(swept).all())
        self.assertFalse(np.allclose(plain, swept))
        audio = render(s("white").cutoff(300).lpenv(4).lpdecay(0.3).lpsustain(0).attack(0.001).release(0.01),
                       1, 1.0, tail=0.1)[:, 0]
        self.assertGreater(band_power(audio[:4410], 2000, 6000) / 4410,
                           20 * band_power(audio[int(0.7 * SR): int(0.7 * SR) + 4410], 2000, 6000) / 4410)


class TremoloVibratoTests(unittest.TestCase):
    def test_tremolo_dips_the_volume_in_time(self):
        dry = render_voice(steady(s="sine", note=69), 1.0)
        trem = render_voice(steady(s="sine", note=69, tremolo=4, tremolodepth=1), 1.0)
        for t in (0.125, 0.375):   # half periods: amplitude at its lowest
            self.assertLess(rms(seg(trem, t - 0.005, t + 0.005)), 0.15 * rms(seg(dry, t - 0.005, t + 0.005)))
        for t in (0.25, 0.5):      # full periods: back to full level
            self.assertGreater(rms(seg(trem, t - 0.005, t + 0.005)), 0.9 * rms(seg(dry, t - 0.005, t + 0.005)))

    def test_tremolo_depth_scales_the_dip(self):
        dry = render_voice(steady(s="sine", note=69), 1.0)
        half = render_voice(steady(s="sine", note=69, tremolo=4, tremolodepth=0.5), 1.0)
        ratio = rms(seg(half, 0.12, 0.13)) / rms(seg(dry, 0.12, 0.13))
        self.assertAlmostEqual(ratio, 0.5, delta=0.08)

    def test_vibrato_moves_the_pitch_up_and_down(self):
        buf = render_voice(steady(s="sine", note=69, vibrato=5, vibratodepth=100), 1.0)   # 440 Hz
        self.assertAlmostEqual(peak_freq(seg(buf, 0.04, 0.06)), 465, delta=8)             # LFO at +1
        self.assertAlmostEqual(peak_freq(seg(buf, 0.14, 0.16)), 415, delta=8)             # LFO at -1
        self.assertAlmostEqual(peak_freq(seg(buf, 0.09, 0.11)), 440, delta=8)             # crossing the centre
        self.assertAlmostEqual(peak_freq(seg(buf, 0.24, 0.26)), 465, delta=8)             # next cycle: +1 again

    def test_vibrato_keeps_the_length_and_the_loudness(self):
        dry = render_voice(steady(s="tri", note=57), 1.0)
        vib = render_voice(steady(s="tri", note=57, vibrato=6), 1.0)
        self.assertEqual(dry.shape, vib.shape)
        self.assertTrue(0.8 < rms(vib) / rms(dry) < 1.1)

    def test_pitch_envelope_starts_high_and_settles(self):
        buf = render_voice(steady(s="sine", note=57, penv=12, pdecay=0.2), 1.5)           # 220 Hz
        self.assertGreater(peak_freq(seg(buf, 0.0, 0.02)), 380)
        self.assertAlmostEqual(peak_freq(seg(buf, 0.8, 0.9)), 220, delta=4)

    def test_negative_pitch_envelope_starts_low(self):
        buf = render_voice(steady(s="sine", note=57, penv=-12, pdecay=0.2), 1.5)
        self.assertLess(peak_freq(seg(buf, 0.0, 0.03)), 160)
        self.assertAlmostEqual(peak_freq(seg(buf, 0.8, 0.9)), 220, delta=4)


class AutoPanTests(unittest.TestCase):
    def test_the_sound_swings_between_the_speakers(self):
        buf = render_voice(steady(s="sine", note=60, pan=0.5, panlfo=2, pandepth=1), 1.0)
        right_time, left_time = (0.12, 0.13), (0.37, 0.38)          # LFO at +1 (hard right) and -1 (hard left)
        self.assertGreater(rms(seg(buf, *right_time, ch=1)), 10 * rms(seg(buf, *right_time, ch=0)))
        self.assertGreater(rms(seg(buf, *left_time, ch=0)), 10 * rms(seg(buf, *left_time, ch=1)))

    def test_without_panlfo_pan_is_fixed(self):
        buf = render_voice(steady(s="sine", note=60, pan=0.5), 0.5)
        self.assertTrue(np.allclose(buf[:, 0], buf[:, 1], atol=1e-6))


class CombinationTests(unittest.TestCase):
    def test_everything_at_once_stays_sane(self):
        buf = render_voice(steady(s="saw", note=48, lpenv=3, lplfo=3, tremolo=5, vibrato=6, penv=5,
                                  panlfo=1, phaser=0.5, chorus=0.4, vowel="a", room=0.5), 1.0)
        self.assertTrue(np.isfinite(buf).all())
        self.assertLessEqual(float(np.abs(buf).max()), 1.5)
        self.assertGreater(rms(buf), 0.001)
        self.assertEqual(buf.shape[1], 2)

    def test_control_names_and_patterned_values(self):
        v = s("x").lpenv("<2 4>").lpattack(0.01).lplfo(3).tremolo(5).vibrato(6).penv(7).panlfo(1).first_cycle()[0].value
        self.assertEqual((v["lpenv"], v["lplfo"], v["tremolo"], v["vibrato"], v["penv"], v["panlfo"]),
                         (2, 3, 5, 6, 7, 1))
        self.assertEqual(s("x").lpenv("<2 4>").first_cycle(1)[0].value["lpenv"], 4)


if __name__ == "__main__":
    unittest.main()
