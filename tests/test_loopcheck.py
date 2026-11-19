"""check_loop and the --check-loop flag."""
import contextlib
import io
import os
import tempfile
import unittest

import numpy as np

from pytidal.audio import render
from pytidal import note
from pytidal.loopcheck import check_loop
from pytidal.repl import main as cli_main

SR = 44100


def tone(freq, seconds=1.0, amp=0.5):
    t = np.arange(int(seconds * SR)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


class CheckLoopTests(unittest.TestCase):
    def test_a_whole_number_of_periods_joins_cleanly(self):
        r = check_loop(tone(100.0), SR)                    # exactly 100 periods: the end meets the start in phase
        self.assertTrue(r.ok)
        self.assertLess(r.ratio, 2.0)

    def test_a_cut_in_mid_wave_is_a_click(self):
        r = check_loop(tone(100.0)[: SR - 110], SR)        # stops a quarter period early: ends at a peak, starts at zero
        self.assertTrue(r.click)
        self.assertFalse(r.ok)
        self.assertIn("click", r.describe())

    def test_a_level_jump_is_reported(self):
        x = tone(100.0)
        x[: SR // 2] *= 0.1                                # quiet start, loud end (both whole periods)
        r = check_loop(x, SR)
        self.assertTrue(r.level_jump)
        self.assertGreater(r.before_db, r.after_db + 6)

    def test_silence_and_stereo_and_short_input(self):
        self.assertTrue(check_loop(np.zeros(SR), SR).ok)
        stereo = np.stack([tone(100.0), tone(200.0)], axis=1)
        self.assertTrue(check_loop(stereo, SR).ok)
        with self.assertRaises(ValueError):
            check_loop(np.zeros(3), SR)


class CliTests(unittest.TestCase):
    def run_cli(self, *extra):
        d = tempfile.mkdtemp()
        song = os.path.join(d, "song.py")
        with open(song, "w") as f:
            f.write('d1(note("c3 e3 g3 c4").s("sine").release(0.3))\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli_main([song, "--render", os.path.join(d, "o.wav"), "--cycles", "2", *extra])
        return code, out.getvalue()

    def test_reports_the_seam_of_a_loop(self):
        code, text = self.run_cli("--loop", "--check-loop")
        self.assertEqual(code, 0)
        self.assertIn("mix: seam", text)

    def test_needs_loop(self):
        with self.assertRaises(SystemExit):
            self.run_cli("--check-loop")

    def test_nothing_printed_without_the_flag(self):
        self.assertNotIn("mix: seam", self.run_cli("--loop")[1])

    def test_a_rendered_loop_is_checkable(self):
        audio = render(note("c3 e3").s("sine").release(0.2), 2, 1.0, loop=True)
        self.assertTrue(np.isfinite(check_loop(audio, SR).ratio))


if __name__ == "__main__":
    unittest.main()
