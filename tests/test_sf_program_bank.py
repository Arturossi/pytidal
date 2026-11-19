"""program(n) / bank(n) controls and per-key loudness balancing."""
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from sf2_builder import SAMPLE_MODES, SF2Builder, sine_cycle
from pytidal import note, s
from pytidal.audio import render_voice, set_soundfont

SR = 44100
LOOP = {SAMPLE_MODES: 1}


def rms(x):
    return float(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)))


def build():
    b = SF2Builder("Program Test")
    loud = b.add_sample("loud", sine_cycle(100, 20000), rate=44000, root=69, loop=(0, 100))      # 440 Hz
    quiet = b.add_sample("quiet", sine_cycle(100, 2000), rate=44000, root=69, loop=(0, 100))
    high = b.add_sample("high", sine_cycle(50, 20000), rate=44000, root=69, loop=(0, 50))        # 880 Hz
    inst = lambda name, zones: b.add_instrument(name, zones)
    # program 5 in bank 0: loud below key 60, ten times quieter from key 60 up
    uneven = inst("Uneven", [{"sample": loud, "key": (0, 59), "gens": LOOP}, {"sample": quiet, "key": (60, 127), "gens": LOOP}])
    b.add_preset("Uneven", 5, [{"instrument": uneven}])
    # program 5 in bank 3: an octave higher
    b.add_preset("Other bank", 5, [{"instrument": inst("High", [{"sample": high, "gens": LOOP}])}], bank=3)
    # program 77: a plain instrument with no General MIDI name in this test
    b.add_preset("Plain", 77, [{"instrument": inst("Plain", [{"sample": loud, "gens": LOOP}])}])
    path = os.path.join(tempfile.mkdtemp(), "prog.sf2")
    b.save(path)
    return path


def freq_of(x):
    x = np.asarray(x, dtype=np.float64)
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)), n=len(x) * 8))
    return float(np.argmax(spec)) * SR / (len(x) * 8)


class ProgramBankTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = build()

    def setUp(self):
        with redirect_stdout(io.StringIO()):
            set_soundfont(None)
            set_soundfont(self.path)

    def tearDown(self):
        set_soundfont(None)

    def voice(self, **p):
        return render_voice({"note": 69, "gain": 1.0, **p}, 1.0)

    def test_program_picks_a_preset_by_number(self):
        v = self.voice(program=77)
        self.assertAlmostEqual(freq_of((v[:, 0] + v[:, 1])[: SR // 2]), 440, delta=4)

    def test_bank_picks_another_bank_of_the_same_program(self):
        b0 = self.voice(program=5)
        b3 = self.voice(program=5, bank=3)
        self.assertAlmostEqual(freq_of((b0[:, 0] + b0[:, 1])[: SR // 2]), 440, delta=4)
        self.assertAlmostEqual(freq_of((b3[:, 0] + b3[:, 1])[: SR // 2]), 880, delta=8)

    def test_it_works_with_any_sound_name_or_none(self):
        for params in ({"s": "gm_piano"}, {"s": "saw"}, {}):
            v = self.voice(program=77, **params)
            self.assertAlmostEqual(freq_of((v[:, 0] + v[:, 1])[: SR // 2]), 440, delta=4)

    def test_a_missing_preset_falls_back_to_the_built_in_sound(self):
        v = self.voice(program=99, s="sine")                     # the font has no program 99
        self.assertIsNotNone(v)
        v = self.voice(program=5, bank=9, s="sine")
        self.assertIsNotNone(v)
        self.assertIsNone(render_voice({"program": 99, "s": "no_such_sound"}, 0.5))

    def test_text_in_bank_is_ignored_so_songs_written_for_superdirt_still_play(self):
        v = self.voice(program=5, bank="RolandTR808", s="sine")
        self.assertIsNotNone(v)

    def test_drums_ignore_program(self):
        a = render_voice({"s": "sn", "gain": 1.0}, 0.5)
        self.assertEqual(a.shape, render_voice({"s": "sn", "program": 5, "gain": 1.0}, 0.5).shape)

    def test_controls_chain_and_reach_the_event(self):
        v = note("c3").program(5).bank(3).query_arc(0, 1)[0].value
        self.assertEqual((v["program"], v["bank"]), (5, 3))
        self.assertEqual(s("sine").program("<5 77>").query_arc(1, 2)[0].value["program"], 77)


class PerKeyLoudnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = build()

    def tearDown(self):
        set_soundfont(None)

    def level(self, key, **load):
        with redirect_stdout(io.StringIO()):
            set_soundfont(None)
            set_soundfont(self.path, **load)
        v = render_voice({"program": 5, "note": key, "gain": 1.0}, 1.0)
        return rms(v[: SR // 2])

    def test_by_default_every_key_comes_out_equally_loud(self):
        low, high = self.level(48), self.level(72)
        self.assertLess(abs(20 * np.log10(low / high)), 1.0)

    def test_the_old_one_measurement_per_instrument_leaves_the_difference(self):
        low, high = self.level(48, normalize="instrument"), self.level(72, normalize="instrument")
        self.assertGreater(20 * np.log10(low / high), 15)       # 20 dB apart in the font; middle C is in the quiet zone

    def test_no_normalising_keeps_the_fonts_own_levels(self):
        low, high = self.level(48, normalize=False), self.level(72, normalize=False)
        self.assertAlmostEqual(20 * np.log10(low / high), 20.0, delta=1.0)


if __name__ == "__main__":
    unittest.main()
