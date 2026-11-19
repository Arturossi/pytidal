"""Soundfont drum kits (bank 128), tested on a small generated font."""
import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from sf2_builder import SF2Builder, sine
from pytidal import s
from pytidal.audio import render, render_voice, set_soundfont
from pytidal.sf2 import DRUM_BANK, KITS, PIECES, SoundFont, kit_for, kit_program

SR = 44100


def dominant(x, sr=SR):
    x = np.asarray(x, dtype=np.float64)
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)), n=len(x) * 8))
    return float(np.argmax(spec)) * sr / (len(x) * 8)


def build_drum_font():
    """Standard kit (program 0): kick 100 Hz, snare 300 Hz, low tom 150 Hz. 808 kit (25): kick 50 Hz only."""
    b = SF2Builder("Drum Test Font")
    one = lambda name, hz, key: b.add_sample(name, sine(hz, 44100, 0.3), rate=44100, root=key)
    long_hat = b.add_sample("oh", sine(800, 44100, 1.5), rate=44100, root=46)
    std_gens = {57: 1}                                   # exclusive class 1: the hats cut each other off
    std = b.add_instrument("Std", [
        {"sample": one("k", 100, 36), "key": (36, 36)},
        {"sample": one("s", 300, 38), "key": (38, 38)},
        {"sample": one("t", 150, 41), "key": (41, 41)},
        {"sample": one("hh", 600, 42), "key": (42, 42), "gens": std_gens},
        {"sample": long_hat, "key": (46, 46), "gens": std_gens},
        {"sample": long_hat, "key": (49, 49)},           # a crash that nothing cuts off
    ])
    tr808 = b.add_instrument("808", [{"sample": one("k8", 50, 36), "key": (36, 36)}])
    b.add_preset("Standard", 0, [{"instrument": std}], bank=DRUM_BANK)
    b.add_preset("TR-808", 25, [{"instrument": tr808}], bank=DRUM_BANK)
    b.add_preset("Piano", 0, [{"instrument": std}])                 # an ordinary preset too
    path = os.path.join(tempfile.mkdtemp(), "drums.sf2")
    b.save(path)
    return path


def hit(**params):
    return render_voice({"gain": 1.0, **params}, 0.5)


def mono(v):
    return v[:, 0] + v[:, 1]


class KitNameTests(unittest.TestCase):
    def test_names_and_numbers(self):
        self.assertEqual(kit_program("808"), 25)
        self.assertEqual(kit_program(808), 25)                     # mini-notation turns "808" into a number
        self.assertEqual(kit_program("Jazz"), 32)
        self.assertEqual(kit_program(8), 8)
        self.assertEqual(kit_program("24.0"), 24)
        with self.assertRaises(ValueError):
            kit_program("banjo")

    def test_tables(self):
        self.assertTrue(set(KITS.values()) >= {0, 8, 16, 24, 25, 32, 40, 48, 56})
        self.assertTrue(all(35 <= k <= 81 for k in PIECES.values()))
        self.assertEqual(len(set(PIECES.values())), len(PIECES))


class KitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = build_drum_font()

    def setUp(self):
        set_soundfont(None)
        set_soundfont(self.path, quiet=True)

    def tearDown(self):
        set_soundfont(None)

    def test_kit_for_falls_back_to_the_standard_kit(self):
        font = SoundFont.load(self.path)
        self.assertEqual(kit_for(font, "808"), 25)
        self.assertEqual(kit_for(font, "jazz"), 0)                 # the font has no jazz kit
        self.assertEqual(kit_for(font, 27), 0)

    def test_builtin_drums_are_untouched_without_kit(self):
        plain = hit(s="bd")
        set_soundfont(None)
        self.assertTrue(np.allclose(plain, hit(s="bd")))           # the soundfont changes nothing until kit(...) is set

    def test_kit_plays_the_fonts_drum_instead_of_the_synth(self):
        self.assertAlmostEqual(dominant(mono(hit(s="bd", kit="standard"))[:8000]), 100, delta=3)
        self.assertAlmostEqual(dominant(mono(hit(s="sn", kit=0))[:8000]), 300, delta=3)

    def test_kits_differ_and_808_is_found_by_number_too(self):
        self.assertAlmostEqual(dominant(mono(hit(s="bd", kit="808"))[:8000]), 50, delta=3)
        self.assertAlmostEqual(dominant(mono(hit(s="bd", kit=808))[:8000]), 50, delta=3)

    def test_a_drum_the_kit_lacks_falls_back_to_the_builtin_one(self):
        set_soundfont(None)
        builtin = hit(s="sn")
        set_soundfont(self.path, quiet=True)
        fallback = hit(s="sn", kit="808")                                   # the 808 kit of the test font has no snare
        self.assertEqual(fallback.shape, builtin.shape)                     # the synthesised snare (noisy, 0.25 s)
        self.assertGreater(abs(dominant(mono(fallback)[:8000]) - 300), 5)   # not the standard kit's 300 Hz sine
        self.assertIsNone(hit(s="cr", kit="808"))                           # no built-in crash to fall back to

    def test_extra_drum_names_always_use_the_font(self):
        self.assertAlmostEqual(dominant(mono(hit(s="lt"))[:8000]), 150, delta=3)       # no kit(...) needed
        set_soundfont(None)
        self.assertIsNone(hit(s="lt"))                                                  # nothing to play it without a font

    def test_gm_drums_takes_the_key_from_note(self):
        self.assertAlmostEqual(dominant(mono(hit(s="gm_drums", note=38))[:8000]), 300, delta=3)
        self.assertAlmostEqual(dominant(mono(hit(s="gm_drums"))[:8000]), 100, delta=3)  # default: the kick
        set_soundfont(None)
        self.assertIsNone(hit(s="gm_drums", note=38))

    def test_drums_play_out_whatever_the_note_length(self):
        short = render_voice({"s": "bd", "kit": 0, "gain": 1.0}, 0.01)
        longer = render_voice({"s": "bd", "kit": 0, "gain": 1.0}, 1.0)
        self.assertEqual(len(short), len(longer))
        self.assertGreater(len(short), int(0.25 * SR))

    def test_gain_pan_speed_and_reverse_still_work(self):
        base = hit(s="bd", kit=0)
        self.assertAlmostEqual(float(np.abs(hit(s="bd", kit=0, gain=0.5)).max()) / float(np.abs(base).max()), 0.25, places=2)
        left = hit(s="bd", kit=0, pan=0.0)
        self.assertAlmostEqual(float(np.abs(left[:, 1]).max()), 0.0, places=4)
        self.assertAlmostEqual(dominant(mono(hit(s="bd", kit=0, speed=2))[:6000]), 200, delta=8)
        rev = hit(s="bd", kit=0, reverse=1)
        self.assertEqual(len(rev), len(base))

    def test_a_kit_pattern_renders_and_the_kit_control_chains(self):
        audio = render(s("bd sn lt").kit("standard"), 1, 1.0, limit=False)
        self.assertGreater(float(np.abs(audio).max()), 0.01)
        self.assertEqual(s("bd").kit(25).query_arc(0, 1)[0].value["kit"], 25)

    def test_loudness_matches_the_builtin_drums_roughly(self):
        built_in = float(np.abs(hit(s="bd")).max())
        kit = float(np.abs(hit(s="bd", kit=0)).max())
        self.assertTrue(0.2 < kit / built_in < 5, (kit, built_in))


class ChokeTests(unittest.TestCase):
    """A closed hi-hat cuts off an open one that is still ringing (the font gives both exclusive class 1)."""

    @classmethod
    def setUpClass(cls):
        cls.path = build_drum_font()

    def setUp(self):
        set_soundfont(None)
        set_soundfont(self.path, quiet=True)

    def tearDown(self):
        set_soundfont(None)

    def run_mixer(self, hits, seconds=2.0, track=None):
        """hits: [(start seconds, params)]; the mixed (frames, 2) audio, no limiter, master 1."""
        from pytidal.audio import Mixer

        m = Mixer(SR, master=1.0, limit=False)
        for t, p in hits:
            m.add(int(t * SR), {"gain": 1.0, **p}, 0.5, track=track)
        out = np.concatenate([m.process(1024) for _ in range(int(seconds * SR) // 1024)])
        return out

    def energy(self, out, a, b):
        return float(np.sqrt(np.mean(out[int(a * SR): int(b * SR)] ** 2)))

    def test_the_font_reports_the_class(self):
        font = SoundFont.load(self.path)
        self.assertEqual(font.exclusive_class(0, 42), 1)
        self.assertEqual(font.exclusive_class(0, 46), 1)
        self.assertEqual(font.exclusive_class(0, 49), 0)
        self.assertEqual(font.exclusive_class(0, 36), 0)
        self.assertEqual(font.exclusive_class(5, 42), 0)                    # no such kit

    def test_a_closed_hat_stops_the_open_one(self):
        out = self.run_mixer([(0.0, {"s": "oh", "kit": 0}), (0.5, {"s": "hh", "kit": 0, "gain": 0})])
        before = self.energy(out, 0.3, 0.45)
        after_cut = self.energy(out, 0.6, 0.75)          # the closed hat is 0.3 s long; its tail is silent by now
        self.assertGreater(before, 0.02)
        self.assertLess(after_cut, 0.01 * before)

    def test_without_the_closed_hat_the_open_one_rings_on(self):
        out = self.run_mixer([(0.0, {"s": "oh", "kit": 0})])
        self.assertGreater(self.energy(out, 0.6, 0.75), 0.02)

    def test_other_drums_do_not_choke(self):
        crash = self.run_mixer([(0.0, {"s": "cr"}), (0.5, {"s": "hh", "kit": 0, "gain": 0})])
        self.assertGreater(self.energy(crash, 0.8, 0.95), 0.02)           # crash has no class
        kick = self.run_mixer([(0.0, {"s": "oh", "kit": 0}), (0.5, {"s": "bd", "kit": 0, "gain": 0})])
        self.assertGreater(self.energy(kick, 0.8, 0.95), 0.02)

    def test_the_cut_is_quick_but_not_a_click(self):
        out = self.run_mixer([(0.0, {"s": "oh", "kit": 0}), (0.5, {"s": "hh", "kit": 0, "gain": 0})])[:, 0]
        k = int(0.5 * SR)
        steps = np.abs(np.diff(out[k - 200: k + 600]))
        self.assertLess(float(steps.max()), 0.25)                           # a fade, not a jump to zero
        self.assertLess(self.energy(out[:, None], 0.51, 0.52), 0.5 * self.energy(out[:, None], 0.3, 0.4))

    def test_tracks_do_not_choke_each_other(self):
        from pytidal.audio import Mixer

        m = Mixer(SR, master=1.0, limit=False)
        m.add(0, {"s": "oh", "kit": 0, "gain": 1.0}, 0.5, track="d1")
        m.add(int(0.5 * SR), {"s": "hh", "kit": 0, "gain": 0.0}, 0.5, track="d2")
        out = np.concatenate([m.process(1024) for _ in range(int(1.5 * SR) // 1024)])
        self.assertGreater(self.energy(out, 0.8, 0.95), 0.02)

    def test_a_later_start_is_what_counts_not_the_order_notes_were_added(self):
        a = self.run_mixer([(0.5, {"s": "hh", "kit": 0, "gain": 0}), (0.0, {"s": "oh", "kit": 0})])
        self.assertLess(self.energy(a, 0.6, 0.75), 0.01 * self.energy(a, 0.3, 0.45))

    def test_offline_render_chokes_too_and_without_a_font_nothing_changes(self):
        audio = render(s("oh ~ ~ ~ hh ~ ~ ~").kit(0).gain("1 1 1 1 0 1 1 1"), 1, 1.0, limit=False)
        self.assertLess(self.energy(audio, 0.6, 0.8), 0.02)
        set_soundfont(None)
        plain = render(s("oh ~ ~ ~ hh ~ ~ ~"), 1, 1.0, limit=False)
        self.assertGreater(float(np.abs(plain).max()), 0.0)


if __name__ == "__main__":
    unittest.main()

