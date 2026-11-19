"""SoundFont 3 (.sf3): the samples are Ogg Vorbis files inside the font."""
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from sf2_builder import SAMPLE_MODES, SF2Builder, sine, sine_cycle
from pytidal.audio import render_voice, set_soundfont
from pytidal.sf2 import SoundFont, SoundFontError

try:
    import soundfile  # noqa: F401
except ImportError:                       # pragma: no cover
    soundfile = None

SR = 44100
LOOP = {SAMPLE_MODES: 1}


def dominant(x):
    x = np.asarray(x, dtype=np.float64)
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)), n=len(x) * 8))
    return float(np.argmax(spec)) * SR / (len(x) * 8)


def build_sf3():
    b = SF2Builder("Compressed Test")
    cyc = b.add_ogg_sample("cycle", np.tile(sine_cycle(100), 40), rate=44000, root=69, loop=(100, 3900))   # 440 Hz, looped
    shot = b.add_ogg_sample("shot", sine(880, 44100, 0.3), rate=44100, root=69)                            # a one-shot
    b.add_preset("Loop", 0, [{"instrument": b.add_instrument("L", [{"sample": cyc, "gens": LOOP}])}])
    b.add_preset("Shot", 1, [{"instrument": b.add_instrument("S", [{"sample": shot}])}])
    path = os.path.join(tempfile.mkdtemp(), "test.sf3")
    b.save(path)
    return path


@unittest.skipUnless(soundfile, "reading .sf3 fonts needs the soundfile package")
class Sf3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = build_sf3()
        cls.font = SoundFont.load(cls.path)

    def tearDown(self):
        set_soundfont(None)

    def test_it_loads_and_knows_it_is_compressed(self):
        self.assertTrue(self.font.compressed)
        self.assertEqual(self.font.info["version"][0], 3)
        self.assertTrue(self.font.has_program(0) and self.font.has_program(1))

    def test_a_looped_compressed_sample_plays_in_tune_for_a_long_note(self):
        v = self.font.render(0, 69, 100, 1.5, SR)
        x = v[:, 0] + v[:, 1]
        self.assertGreater(len(x), int(1.4 * SR))
        self.assertAlmostEqual(dominant(x[int(0.5 * SR): int(1.2 * SR)]), 440, delta=4)
        self.assertGreater(float(np.abs(x[int(1.0 * SR): int(1.3 * SR)]).max()), 0.05)      # the loop keeps it sounding

    def test_a_compressed_one_shot_plays_and_ends_with_its_sample(self):
        v = self.font.render(1, 69, 100, 0.2, SR)
        x = v[:, 0] + v[:, 1]
        self.assertAlmostEqual(dominant(x[: int(0.15 * SR)]), 880, delta=8)
        self.assertLess(len(v) / SR, 1.0)

    def test_transposing_works_like_any_font(self):
        a = self.font.render(0, 69, 100, 1.0, SR)
        b = self.font.render(0, 81, 100, 1.0, SR)                                           # an octave up
        fa = dominant((a[:, 0] + a[:, 1])[int(0.3 * SR): int(0.8 * SR)])
        fb = dominant((b[:, 0] + b[:, 1])[int(0.3 * SR): int(0.8 * SR)])
        self.assertAlmostEqual(fb / fa, 2.0, delta=0.05)

    def test_it_plays_through_the_synth_pipeline(self):
        with redirect_stdout(io.StringIO()):
            set_soundfont(self.path)
        v = render_voice({"program": 0, "note": 69, "gain": 1.0, "room": 0.3}, 1.0)
        self.assertGreater(float(np.abs(v).max()), 0.01)
        self.assertTrue(np.isfinite(v).all())

    def test_decoded_samples_are_kept_so_a_second_note_is_quick(self):
        self.font.render(0, 60, 100, 0.5, SR)
        self.assertTrue(self.font._decoded)

    def test_a_damaged_sample_is_reported_not_a_crash(self):
        b = SF2Builder("Broken")
        s0 = b.add_ogg_sample("s", sine_cycle(100), rate=44000, root=69, loop=(0, 100))
        b.ogg[0] = b"not an ogg file at all " * 4           # the bytes are no longer a Vorbis stream
        b.add_preset("P", 0, [{"instrument": b.add_instrument("I", [{"sample": s0, "gens": LOOP}])}])
        font = SoundFont.load(b.save(os.path.join(tempfile.mkdtemp(), "broken.sf3")))
        with self.assertRaises(SoundFontError):
            font.render(0, 69, 100, 0.2, SR)


if __name__ == "__main__":
    unittest.main()
