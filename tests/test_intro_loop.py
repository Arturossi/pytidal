"""arrange(..., loop_from=...): an intro that plays once, then a body that loops."""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from fractions import Fraction as Fr

import numpy as np

from pytidal import Clock, ListSink, Scheduler, arrange, pure
from pytidal.audio import render
from pytidal.repl import main as cli_main


class FakeTime:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def song(loop_from="a"):
    """intro 2 bars of I, a 2 bars of A, b 2 bars of B."""
    return arrange(("intro", 2, pure("I")), ("a", 2, pure("A")), ("b", 2, pure("B")), loop_from=loop_from)


def bars(p, a, b):
    return "".join(e.value for e in sorted(p.query_arc(a, b), key=lambda e: e.whole.begin) if e.has_onset())


class PatternTests(unittest.TestCase):
    def test_the_intro_plays_once_then_the_body_repeats(self):
        p = song()
        self.assertEqual(bars(p, 0, 6), "IIAABB")
        self.assertEqual(bars(p, 6, 10), "AABB")
        self.assertEqual(bars(p, 10, 14), "AABB")
        self.assertEqual(bars(p, 0, 14), "IIAABB" + "AABB" * 2)

    def test_loop_from_a_cycle_number_and_without_it_the_whole_song_loops(self):
        self.assertEqual(bars(song(loop_from=4), 0, 10), "IIAABB" + "BBBB")
        self.assertEqual(bars(song(loop_from=None), 0, 12), "IIAABB" * 2)
        self.assertEqual(bars(song(loop_from=0), 0, 12), "IIAABB" * 2)

    def test_the_marks_and_length_are_kept(self):
        p = song()
        self.assertEqual(p.marks, {"intro": 0, "a": 2, "b": 4})
        self.assertEqual((p.length, p.loop_start), (6, 2))

    def test_wrong_arguments(self):
        with self.assertRaises(ValueError):
            song(loop_from="nope")
        with self.assertRaises(ValueError):
            song(loop_from=6)

    def test_queries_split_anywhere_agree_with_one_big_query(self):
        p = arrange((3, pure("x").fast(3)), (2, pure("y").fast(2)), loop_from=3)
        whole = sorted((e.whole.begin, e.whole.end, e.value) for e in p.query_arc(0, 14) if e.has_onset())
        cuts = [Fr(0), Fr(5, 2), Fr(5), Fr(31, 4), Fr(9), Fr(11), Fr(14)]
        pieces = sorted((e.whole.begin, e.whole.end, e.value)
                        for a, b in zip(cuts, cuts[1:]) for e in p.query_arc(a, b) if e.has_onset())
        self.assertEqual(pieces, whole)

    def test_a_zero_width_query_after_the_intro(self):
        p = song()
        self.assertEqual([e.value for e in p.query_arc(Fr(13, 2), Fr(13, 2))], ["A"])

    def test_inside_a_repeat_the_section_starts_from_its_own_beginning(self):
        p = arrange(("intro", 1, pure("i")), ("body", 2, pure("a")), loop_from="body")
        self.assertEqual(bars(p, 0, 7), "iaaaaaa")


class SchedulerTests(unittest.TestCase):
    def make(self):
        ft = FakeTime()
        sink = ListSink()
        sched = Scheduler(sink, clock=Clock(1.0, now=ft), lookahead=0.1)
        sched.set("d1", song())
        return ft, sink, sched

    def drive(self, ft, sched, seconds, step=0.05):
        for _ in range(round(seconds / step)):
            ft.t += step
            sched.tick()

    def test_it_plays_the_intro_once_then_repeats_the_body(self):
        ft, sink, sched = self.make()
        self.drive(ft, sched, 14)
        self.assertEqual("".join(e.value for e in sink.events)[:14], "IIAABB" + "AABB" * 2)

    def test_where_and_sections_follow_the_body(self):
        ft, sink, sched = self.make()
        self.drive(ft, sched, 7.5)                         # pattern time 7.5: second pass, bar 2 of 'a'
        self.assertIn("section 'a' bar 2 of 2", sched.where())
        self.assertIn(">", sched.sections())

    def test_goto_and_loop_work_in_the_repeating_part(self):
        ft, sink, sched = self.make()
        self.drive(ft, sched, 8)
        sched.loop("b")
        self.drive(ft, sched, 12)
        tail = "".join(e.value for e in sink.events)[-8:]
        self.assertEqual(set(tail), {"B"})
        sched.unloop()
        sched.goto("intro", when="now")
        self.drive(ft, sched, 3)
        self.assertIn("I", "".join(e.value for e in sink.events)[-3:])

    def test_a_song_that_loops_whole_is_unchanged(self):
        ft = FakeTime()
        sink = ListSink()
        sched = Scheduler(sink, clock=Clock(1.0, now=ft), lookahead=0.1)
        sched.set("d1", song(loop_from=None))
        self.drive(ft, sched, 12)
        self.assertEqual("".join(e.value for e in sink.events)[:12], "IIAABB" * 2)


class RenderTests(unittest.TestCase):
    def test_rendering_past_the_song_end_repeats_the_body(self):
        p = arrange(("intro", 1, pure({"s": "sine", "note": 60, "release": 0.05})), ("body", 1, pure({"s": "sine", "note": 72, "release": 0.05})), loop_from="body")
        one = render(p, 2, 1.0, tail=0.5, limit=False)
        three = render(p, 4, 1.0, tail=0.5, limit=False)
        sr = 44100
        self.assertTrue(np.allclose(three[3 * sr: 4 * sr], three[2 * sr: 3 * sr], atol=1e-6))      # cycle 3 = cycle 2 (the body again)
        self.assertFalse(np.allclose(three[0: sr], three[sr: 2 * sr], atol=1e-3))                     # but the intro differs
        self.assertGreater(float(np.abs(one).max()), 0.01)

    def test_a_section_can_be_exported_as_a_loop(self):
        d = tempfile.mkdtemp()
        f = os.path.join(d, "song.py")
        with open(f, "w") as fh:
            fh.write('d1(arrange(("intro", 2, s("bd")), ("body", 4, s("hh*4")), loop_from="body"))\n')
        out = os.path.join(d, "body.wav")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli_main([f, "--render", out, "--section", "body", "--loop", "--cps", "1"]), 0)
        self.assertTrue(os.path.getsize(out) > 44100 * 4 * 4 * 0.9)


if __name__ == "__main__":
    unittest.main()



