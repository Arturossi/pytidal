"""Vowel filter, phaser, chorus and sidechain ducking."""
import unittest

import numpy as np

from pytidal import note, s, stack
from pytidal.audio import Mixer, _chorus, _phaser, _vowel, render, render_voice

SR = 44100
RNG = np.random.default_rng(7)


def noise(seconds=2.0, level=0.3):
    return RNG.uniform(-1, 1, int(seconds * SR)) * level


def band_power(x, lo, hi, frame=4096):
    """Average power between lo and hi Hz over the whole signal (Welch-style)."""
    w = np.hanning(frame)
    spec = np.zeros(frame // 2 + 1)
    for i in range(0, len(x) - frame, frame // 2):
        spec += np.abs(np.fft.rfft(x[i:i + frame] * w)) ** 2
    f = np.fft.rfftfreq(frame, 1 / SR)
    return float(spec[(f >= lo) & (f <= hi)].mean())


def rms(x):
    return float(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)))


class VowelTests(unittest.TestCase):
    def test_a_has_a_low_peak_and_i_has_a_high_one(self):
        x = noise()
        a, i = _vowel(x, "a", SR), _vowel(x, "i", SR)
        self.assertGreater(band_power(a, 650, 800), 10 * band_power(a, 4000, 5000))
        self.assertGreater(band_power(i, 2200, 2400), 5 * band_power(i, 1000, 1200))
        self.assertGreater(band_power(a, 1000, 1200), 1.5 * band_power(i, 1000, 1200))

    def test_every_vowel_differs_and_keeps_the_loudness(self):
        x = noise()
        outs = {v: _vowel(x, v, SR) for v in "aeiou"}
        for v, y in outs.items():
            self.assertTrue(0.7 < rms(y) / rms(x) < 1.4, v)
            self.assertTrue(np.isfinite(y).all(), v)
        self.assertFalse(np.allclose(outs["a"], outs["u"]))

    def test_unknown_vowel_and_tiny_buffers_pass_through(self):
        x = noise(0.1)
        self.assertTrue(np.array_equal(_vowel(x, "z", SR), x))
        self.assertTrue(np.array_equal(_vowel(x[:8], "a", SR), x[:8]))

    def test_vowel_control_reaches_the_synth(self):
        base = {"s": "white", "gain": 1.0, "release": 0.01}
        plain = render_voice(base, 1.0)[:, 0]
        ooh = render_voice({**base, "vowel": "u"}, 1.0)[:, 0]
        self.assertGreater(band_power(ooh, 250, 400), 10 * band_power(ooh, 4000, 6000))
        self.assertLess(band_power(plain, 250, 400) / band_power(plain, 4000, 6000), 3)
        self.assertEqual(s("x").vowel("<a e>").first_cycle()[0].value["vowel"], "a")


class PhaserTests(unittest.TestCase):
    def test_zero_depth_changes_nothing(self):
        x = noise(0.5)
        self.assertTrue(np.allclose(_phaser(x, 0.5, 0.0, 1000, 1500, SR), x))

    def test_frames_reconstruct_the_signal_when_the_effect_is_off(self):
        # mix=tiny: output is practically the input, so the framing/overlap-add itself is transparent
        x = noise(0.5)
        y = _phaser(x, 0.5, 1e-9, 1000, 1500, SR)
        self.assertLess(float(np.abs(y - x).max()), 1e-6)

    def test_notches_appear_where_the_allpass_phase_crosses_180_degrees(self):
        x = noise(3.0)
        y = _phaser(x, 0.0, 1.0, 1000, 0, SR)       # fixed corner at 1000 Hz -> notches near 414 and 2414 Hz
        self.assertLess(band_power(y, 395, 435), 0.15 * band_power(y, 650, 800))
        self.assertLess(band_power(y, 2300, 2500), 0.15 * band_power(y, 3500, 4000))
        self.assertTrue(0.5 < rms(y) / rms(x) < 1.2)

    def test_notch_sweeps_over_time(self):
        x = noise(1.0)
        y = _phaser(x, 1.0, 1.0, 1000, 1000, SR)    # corner: 1000 at t=0, 1500 at t=0.25, 500 at t=0.75
        early, late = y[int(0.2 * SR): int(0.3 * SR)], y[int(0.7 * SR): int(0.8 * SR)]
        # at t=0.25 the notch sits near 621 Hz, at t=0.75 near 207 Hz
        self.assertLess(band_power(early, 590, 650, 2048), 0.4 * band_power(late, 590, 650, 2048))
        self.assertLess(band_power(late, 190, 225, 2048), 0.4 * band_power(early, 190, 225, 2048))

    def test_phaser_control_reaches_the_synth(self):
        base = {"s": "saw", "note": 48, "gain": 1.0}
        plain = render_voice(base, 1.0)
        swept = render_voice({**base, "phaser": 1.0}, 1.0)
        self.assertEqual(plain.shape, swept.shape)
        self.assertFalse(np.allclose(plain, swept, atol=1e-3))
        self.assertTrue(np.isfinite(swept).all())
        self.assertLessEqual(float(np.abs(swept).max()), 1.2)


class ChorusTests(unittest.TestCase):
    def test_widens_the_stereo_image_without_getting_louder(self):
        base = {"s": "saw", "note": 55, "gain": 1.0, "pan": 0.5}
        dry = render_voice(base, 1.0)
        wet = render_voice({**base, "chorus": 0.8}, 1.0)
        self.assertTrue(np.allclose(dry[:, 0], dry[:, 1], atol=1e-6))         # centred: identical channels
        corr = float(np.corrcoef(wet[:, 0], wet[:, 1])[0, 1])
        self.assertLess(corr, 0.97)
        self.assertTrue(0.6 < rms(wet) / rms(dry) < 1.2)
        self.assertEqual(dry.shape, wet.shape)

    def test_zero_amount_is_a_bypass(self):
        base = {"s": "tri", "note": 55}
        self.assertTrue(np.array_equal(render_voice(base, 0.5), render_voice({**base, "chorus": 0}, 0.5)))

    def test_rate_changes_the_result(self):
        st = np.stack([noise(0.5), noise(0.5)], axis=1)
        slow, fast = _chorus(st, 0.7, 0.3, 0.5, SR), _chorus(st, 0.7, 4.0, 0.5, SR)
        self.assertFalse(np.allclose(slow, fast))
        self.assertTrue(np.isfinite(slow).all() and np.isfinite(fast).all())


def sine_voice(**extra):
    return {"s": "sine", "note": 69, "gain": 1.0, "legato": 1.0, "attack": 0.001, "release": 0.01, **extra}


def run_mixer(m, seconds):
    out = [m.process(512) for _ in range(int(seconds * SR / 512))]
    return np.concatenate(out)


def win(a, t0, t1):
    return rms(a[int(t0 * SR): int(t1 * SR)])


class DuckTests(unittest.TestCase):
    def setUp(self):
        self.m = Mixer(master=1.0)
        self.m.add(0, sine_voice(ducked=1), 2.0)
        self.m.add(int(0.5 * SR), {"s": "bd", "gain": 0, "duck": 0.9, "duckrelease": 0.3}, 0.1)  # silent trigger
        self.out = run_mixer(self.m, 1.6)

    def test_ducked_sound_dips_on_the_trigger_and_recovers(self):
        steady = win(self.out, 0.3, 0.45)
        dip = win(self.out, 0.505, 0.52)
        recovered = win(self.out, 1.0, 1.2)
        self.assertLess(dip, 0.3 * steady)
        self.assertGreater(recovered, 0.95 * steady)

    def test_voices_without_ducked_are_untouched(self):
        m = Mixer(master=1.0)
        m.add(0, sine_voice(), 2.0)                                            # no `ducked`
        m.add(int(0.5 * SR), {"s": "bd", "gain": 0, "duck": 0.9}, 0.1)
        out = run_mixer(m, 1.2)
        self.assertAlmostEqual(win(out, 0.505, 0.52) / win(out, 0.3, 0.45), 1.0, delta=0.05)

    def test_ducked_amount_scales_the_dip(self):
        results = []
        for amount in (1.0, 0.5):
            m = Mixer(master=1.0)
            m.add(0, sine_voice(ducked=amount), 2.0)
            m.add(int(0.5 * SR), {"s": "bd", "gain": 0, "duck": 1.0, "duckrelease": 0.5}, 0.1)
            out = run_mixer(m, 1.0)
            results.append(win(out, 0.506, 0.516) / win(out, 0.3, 0.45))
        self.assertLess(results[0], 0.2)
        self.assertAlmostEqual(results[1], 0.5, delta=0.1)

    def test_triggers_expire_and_hush_clears_them(self):
        self.assertEqual(self.m.ducks, [])          # finished during the 1.6 s run
        m = Mixer()
        m.add(0, {"s": "bd", "duck": 1.0, "duckrelease": 5.0}, 0.1)
        self.assertEqual(len(m.ducks), 1)
        m.clear()
        self.assertEqual(m.ducks, [])

    def test_reverb_sends_are_ducked_too(self):
        from pytidal.audio import mix_voices

        key = ("r", 0.5)
        buf = np.ones((256, 2), dtype=np.float32)
        voice = lambda amount: [[0, buf, 0.5, 0.0, key, None, amount]]
        for curve, expected_dry, expected_send in ((np.ones(256), 1.0, 0.5), (np.zeros(256), 0.0, 0.0)):
            sends = {}
            out = mix_voices(voice(1.0), 0, 256, sends=sends, duck=curve)
            self.assertAlmostEqual(float(out[100, 0]), expected_dry, places=5)
            self.assertAlmostEqual(float(sends[key][100, 0]), expected_send, places=5)
        sends = {}                                    # a voice that is not ducked ignores the curve
        out = mix_voices(voice(0.0), 0, 256, sends=sends, duck=np.zeros(256))
        self.assertAlmostEqual(float(out[100, 0]), 1.0, places=5)

    def test_pattern_level_sidechain_pumps(self):
        song = stack(note("a3").s("sine").gain(1).legato(1).ducked(1).slow(1),
                     s("bd*4").gain(0).duck(0.9).duckrelease(0.2))
        audio = render(song, 2, 1.0, tail=0.2, master=1.0)[:, 0]
        self.assertGreater(rms(audio), 0.05)
        # 4 kicks per cycle: the level must drop right after each kick and recover before the next
        after = np.mean([rms(audio[int((k * 0.25 + 0.006) * SR): int((k * 0.25 + 0.016) * SR)]) for k in range(1, 7)])
        between = np.mean([rms(audio[int((k * 0.25 + 0.2) * SR): int((k * 0.25 + 0.24) * SR)]) for k in range(1, 7)])
        self.assertLess(after, 0.35 * between)

    def test_control_names(self):
        v = s("x").duck(0.8).duckattack(0.01).duckrelease(0.3).ducked(1).chorus(0.5).phaser(1).first_cycle()[0].value
        self.assertEqual((v["duck"], v["ducked"], v["chorus"], v["phaser"]), (0.8, 1, 0.5, 1))


if __name__ == "__main__":
    unittest.main()
