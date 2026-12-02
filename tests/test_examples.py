"""The generated example song must stay listenable: no clipping, a sensible level, whatever the seed."""
import os
import subprocess
import sys
import tempfile
import unittest
import wave

import numpy as np

ROOT = os.path.join(os.path.dirname(__file__), "..")


def render(seed: str, cycles: int = 14) -> np.ndarray:
    out = os.path.join(tempfile.mkdtemp(), "song.wav")
    env = dict(os.environ, PYTIDAL_SEED=seed)
    subprocess.run([sys.executable, "-m", "pytidal", os.path.join("examples", "dark_phonk.py"), "--render", out,
                    "--cycles", str(cycles), "--samplerate", "22050"],
                   cwd=ROOT, env=env, check=True, capture_output=True, timeout=120)
    with wave.open(out) as w:
        raw = w.readframes(w.getnframes())
        return np.frombuffer(raw, dtype="<i2") / 32768.0


class DarkPhonkTests(unittest.TestCase):
    def test_a_few_seeds_are_loud_enough_and_never_clip(self):
        for seed in ("7", "21", "99"):
            x = render(seed)
            self.assertLess(float(np.abs(x).max()), 0.95, seed)                       # no clipping
            self.assertEqual(float((np.abs(x) > 0.99).mean()), 0.0, seed)
            rms = float(np.sqrt((x ** 2).mean()))
            self.assertGreater(rms, 0.05, seed)                                        # not silent
            self.assertLess(rms, 0.25, seed)                                           # not "exploded"

    def test_the_same_seed_gives_the_same_song(self):
        a, b = render("5", 6), render("5", 6)
        self.assertEqual(len(a), len(b))
        self.assertTrue(np.allclose(a, b, atol=1e-4))


if __name__ == "__main__":
    unittest.main()
