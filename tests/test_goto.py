"""Scene jumper: named sections, goto, loop, where, and rendering a single section."""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from fractions import Fraction as Fr
from pathlib import Path

import numpy as np

from pytidal import Clock, ListSink, Scheduler, arrange, pure, s, stack
from pytidal.repl import build_namespace, main as cli_main, run_file

SR = 44100


class FakeTime:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def song(d1_extra=None):
    """Three 2-bar sections; every bar plays its section's letter once."""
    return arrange(("a", 2, pure("A")), ("b", 2, pure("B")), ("c", 2, pure("C")))


def make(step=0.05, lookahead=0.1):
    ft = FakeTime()
    sink = ListSink()
    sched = Scheduler(sink, clock=Clock(1.0, now=ft), lookahead=lookahead)
    sched.set("d1", song())
    return ft, sink, sched, step


def run(ft, sched, seconds, step=0.05):
    for _ in range(round(seconds / step)):
        ft.t += step
        sched.tick()


def letters(sink):
    """The notes in the order they were sent, with their song position."""
    return [(e.value, round(e.cycle, 3)) for e in sink.events]


def bars(sink):
    return "".join(e.value for e in sink.events)


class ArrangeMarksTests(unittest.TestCase):
    def test_arrange_records_names_and_length(self):
        p = song()
        self.assertEqual(p.marks, {"a": 0, "b": 2, "c": 4})
        self.assertEqual(p.length, 6)

    def test_unnamed_sections_still_work_and_can_be_mixed(self):
        p = arrange((2, pure("x")), ("y", 3, pure("y")))
        self.assertEqual(p.marks, {"y": 2})
        self.assertEqual(p.length, 5)
        self.assertEqual(arrange((1, pure("x"))).marks, {})

    def test_duplicate_names_are_refused(self):
        with self.assertRaises(ValueError):
            arrange(("a", 1, pure("x")), ("a", 1, pure("y")))

    def test_the_song_itself_is_unchanged(self):
        p = song()
        got = "".join(e.value for c in range(6) for e in p.first_cycle(c) if e.has_onset())
        self.assertEqual(got, "AABBCC")

    def test_scheduler_picks_the_sections_up_from_set(self):
        ft, sink, sched, _ = make()
        self.assertEqual(sched.marks, {"a": 0, "b": 2, "c": 4})
        self.assertEqual(sched.length, 6)


class GotoTests(unittest.TestCase):
    def test_plays_straight_through_and_loops_with_no_jump(self):
        ft, sink, sched, _ = make()
        run(ft, sched, 13.5)
        self.assertEqual(bars(sink), ("AABBCC" * 4)[:len(sink.events)])
        self.assertGreaterEqual(len(sink.events), 13)

    def test_goto_waits_for_the_next_bar_then_plays_that_section(self):
        ft, sink, sched, _ = make()
        run(ft, sched, 0.5)                               # half way through the first bar
        sched.goto("c")
        run(ft, sched, 6)
        self.assertTrue(bars(sink).startswith("ACCAABB"), bars(sink))      # the A bar finishes, then C C, then on

    def test_the_clock_does_not_hiccup_when_jumping(self):
        ft, sink, sched, _ = make()
        run(ft, sched, 1.2)
        sched.goto("c")
        run(ft, sched, 5)
        times = [e.time for e in sink.events]
        self.assertTrue(all(abs((b - a) - 1.0) < 1e-6 for a, b in zip(times, times[1:])), times)
        self.assertEqual([round(e.cycle) for e in sink.events[:4]], [0, 1, 4, 5])      # song position jumps, clock does not

    def test_when_now_jumps_at_once_and_when_section_waits_for_the_section_end(self):
        for when, expected in (("now", "AC"), ("section", "AAC")):
            ft, sink, sched, _ = make()
            run(ft, sched, 0.3)
            sched.goto("c", when=when)
            run(ft, sched, 5)
            self.assertTrue(bars(sink).startswith(expected), (when, bars(sink)))

    def test_section_waits_even_when_asked_mid_section(self):
        ft, sink, sched, _ = make()
        run(ft, sched, 2.3)                               # inside section b
        sched.goto("a", when="section")
        run(ft, sched, 6)
        self.assertTrue(bars(sink).startswith("AABBAA"), bars(sink))

    def test_cycle_numbers_start_and_relative_moves(self):
        # at 2.3 the notes A A B (cycles 0-2) are queued; a jump lands on the next bar line, cycle 3
        for target, expected in (("next", "AABCC"),          # on to section c
                                 ("prev", "AABAA"),          # back to section a
                                 ("again", "AABBBC"),        # section b once more, then c
                                 (5, "AABCA"),               # a plain cycle number: cycle 5 is C, then the song wraps to A
                                 ("start", "AABAA")):
            ft, sink, sched, _ = make()
            run(ft, sched, 2.3)
            sched.goto(target)
            run(ft, sched, 4)
            self.assertEqual(bars(sink)[:len(expected)], expected, (target, bars(sink)))

    def test_start_from_the_middle_of_a_later_section(self):
        ft, sink, sched, _ = make()
        run(ft, sched, 4.3)                               # A A B B C queued
        sched.goto("start")
        run(ft, sched, 4)
        self.assertTrue(bars(sink).startswith("AABBCAA"), bars(sink))

    def test_the_last_goto_before_it_happens_wins(self):
        ft, sink, sched, _ = make()
        run(ft, sched, 0.3)
        sched.goto("b")
        sched.goto("c")
        run(ft, sched, 4)
        self.assertTrue(bars(sink).startswith("ACC"), bars(sink))

    def test_the_result_does_not_depend_on_how_often_the_scheduler_ticks(self):
        # the jumps are asked for at moments every step size reaches (1.2 s, 3.6 s), so the queued music is
        # the same; only the size of the windows differs, and with big ones a jump falls in the middle of one
        results = set()
        for step in (0.05, 0.1, 0.2, 0.3, 0.4, 0.6):
            ft, sink, sched, _ = make(lookahead=0.1)
            run(ft, sched, 1.2, step)
            sched.goto("c")
            run(ft, sched, 2.4, step)
            sched.goto("a", when="section")
            run(ft, sched, 6.0, step)
            results.add(tuple((e.value, round(e.time - 100.0, 6)) for e in sink.events if e.time < 100 + 8.0))
        self.assertEqual(len(results), 1, results)
        self.assertGreaterEqual(len(next(iter(results))), 7)

    def test_how_far_ahead_the_scheduler_looks_only_changes_when_a_jump_can_land(self):
        # notes already queued cannot be taken back: with a long look-ahead the jump lands later,
        # but it still lands on a bar line and the sequence stays musical
        for lookahead in (0.1, 0.6, 1.3):
            ft, sink, sched, _ = make(lookahead=lookahead)
            run(ft, sched, 1.2)
            sched.goto("c")
            run(ft, sched, 6)
            text = bars(sink)
            self.assertIn("CC", text)
            self.assertTrue(text.startswith("AA"), text)
            cycles = [e.cycle for e in sink.events]
            self.assertTrue(all(float(c).is_integer() for c in cycles))

    def test_mid_window_jumps_are_cut_exactly_at_the_boundary(self):
        # one big tick that spans the jump point still sends the old notes, then the new ones
        ft, sink, sched, _ = make(lookahead=3.0)
        sched.goto("c")                                   # at the next bar, i.e. at cycle 0 right away
        ft.t += 0.0
        sched.tick()
        self.assertTrue(bars(sink).startswith("CC"), bars(sink))
        ft2, sink2, sched2, _ = make(lookahead=3.0)
        ft2.t += 0.5
        sched2.tick()                                     # the first 3.5 cycles are queued: A A B B...
        self.assertTrue(bars(sink2).startswith("AABB"))

    def test_bad_requests(self):
        ft, sink, sched, _ = make()
        with self.assertRaisesRegex(ValueError, "no section called 'nope'"):
            sched.goto("nope")
        with self.assertRaises(ValueError):
            sched.goto("a", when="whenever")
        with self.assertRaises(ValueError):
            sched.goto(-1)
        empty = Scheduler(ListSink())
        with self.assertRaises(ValueError):
            empty.goto("next")
        with self.assertRaisesRegex(ValueError, "name them"):
            empty.goto("verse")

    def test_a_cycle_number_works_without_any_named_sections(self):
        ft = FakeTime()
        sink = ListSink()
        sched = Scheduler(sink, clock=Clock(1.0, now=ft), lookahead=0.1)
        sched.set("d1", s("a b c d"))
        run(ft, sched, 1.0)
        sched.goto(8)
        run(ft, sched, 2.0)
        self.assertIn(8.0, [round(e.cycle) for e in sink.events])
        self.assertLess(max(e.cycle for e in sink.events[:4]), 2)


class LoopTests(unittest.TestCase):
    def test_loop_repeats_a_section_until_unloop(self):
        ft, sink, sched, _ = make()
        run(ft, sched, 2.3)                               # inside b
        sched.loop()
        run(ft, sched, 7)
        self.assertTrue(set(bars(sink)[2:]) <= {"B"}, bars(sink))
        mark = len(sink.events)
        sched.unloop()
        run(ft, sched, 5)
        after = bars(sink)[mark:].lstrip("B")             # a bar of B may already have been queued
        self.assertTrue(after.startswith("CCAA"), bars(sink)[mark:])

    def test_loop_by_name_waits_for_the_section_to_come_round(self):
        ft, sink, sched, _ = make()
        run(ft, sched, 0.3)
        sched.loop("c")
        run(ft, sched, 8)
        self.assertTrue(bars(sink).startswith("ACC"), bars(sink))
        self.assertTrue(set(bars(sink)[1:]) <= {"C"})

    def test_going_somewhere_else_ends_the_loop_but_staying_inside_keeps_it(self):
        ft, sink, sched, _ = make()
        run(ft, sched, 2.3)
        sched.loop()
        sched.goto("b")                                   # still inside: loop stays
        self.assertIsNotNone(sched._loop)
        sched.goto("c")                                   # outside: loop ends
        self.assertIsNone(sched._loop)
        run(ft, sched, 6)
        self.assertIn("CC", bars(sink))
        self.assertIn("A", bars(sink)[bars(sink).index("CC"):])

    def test_loop_needs_a_section_and_a_known_length(self):
        ft = FakeTime()
        sched = Scheduler(ListSink(), clock=Clock(1.0, now=ft))
        with self.assertRaises(ValueError):
            sched.loop()
        sched.add_marks({"x": 0})                         # a name but no song length
        with self.assertRaisesRegex(ValueError, "length"):
            sched.loop("x")

    def test_loop_is_steady_across_tick_sizes(self):
        outs = set()
        for step, ahead in ((0.02, 0.1), (0.3, 0.6), (0.11, 0.05)):
            ft, sink, sched, _ = make(lookahead=ahead)
            run(ft, sched, 2.3, step)
            sched.loop()
            run(ft, sched, 9.0, step)
            outs.add(tuple((e.value, round(e.time - 100, 6)) for e in sink.events if e.time < 111))
        self.assertEqual(len(outs), 1)


class InfoTests(unittest.TestCase):
    def test_where_and_sections_text(self):
        ft, sink, sched, _ = make()
        run(ft, sched, 2.6)
        text = sched.where()
        self.assertIn("section 'b' bar 1 of 2", text)
        sched.goto("c")
        sched.loop("a")
        self.assertIn("jump to a queued", sched.where())
        self.assertIn("looping", sched.where())
        table = sched.sections()
        self.assertRegex(table, r">\s+b\s+from cycle 2\s+2 bars|\s+b\s+from cycle 2\s+2 bars")
        self.assertEqual(Scheduler(ListSink()).sections().startswith("(no named sections"), True)

    def test_position_is_where_the_music_is_now_not_where_the_scheduler_has_got_to(self):
        # the jump is planned a look-ahead early; "where" must keep counting normally until it really happens
        ft, sink, sched, _ = make(lookahead=1.0)
        run(ft, sched, 0.5)
        sched.goto("c", when="now")
        seen, texts = [], []
        for _ in range(60):
            ft.t += 0.05
            sched.tick()
            seen.append(float(sched.position()))
            texts.append(sched.where())
        self.assertTrue(all(p >= 0 for p in seen), seen)
        steps = [round(b - a, 3) for a, b in zip(seen, seen[1:])]
        jumps = [i for i, st in enumerate(steps) if abs(st - 0.05) > 0.01]
        self.assertEqual(len(jumps), 1, steps)                        # one discontinuity, not two
        i = jumps[0]
        self.assertGreater(seen[i + 1], 3.9)                          # it lands in section c (cycle 4 on)
        self.assertAlmostEqual(0.05 * (i + 1), 1.0, delta=0.15)       # about one look-ahead after the call
        self.assertIn("section 'c'", texts[i + 1])
        self.assertNotIn("section 'c'", texts[i])

    def test_position_follows_jumps(self):
        ft, sink, sched, _ = make()
        run(ft, sched, 0.5)
        sched.goto("c", when="now")
        run(ft, sched, 1.0)
        self.assertGreaterEqual(float(sched.position()), 4.0)

    def test_the_repl_has_the_commands_and_a_new_run_resets_the_sections(self):
        sched = Scheduler(ListSink())
        ns = build_namespace(sched)
        d = tempfile.mkdtemp()
        song_file = os.path.join(d, "song.py")
        Path(song_file).write_text('d1(arrange(("verse", 4, s("bd")), ("chorus", 4, s("sn"))))\n')
        run_file(song_file, ns)
        self.assertEqual(set(sched.marks), {"verse", "chorus"})
        buf = io.StringIO()
        with redirect_stdout(buf):
            ns["sections"]()
            ns["where"]()
        self.assertIn("chorus", buf.getvalue())
        ns["goto"]("chorus")
        self.assertIsNotNone(sched._jump)
        Path(song_file).write_text('d1(arrange(("intro", 2, s("bd")), ("drop", 2, s("sn"))))\n')
        run_file(song_file, ns)
        self.assertEqual(set(sched.marks), {"intro", "drop"})        # the old names are gone


class RenderSectionTests(unittest.TestCase):
    def song_file(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "song.py")
        Path(path).write_text(
            "setcps(1)\n"
            'd1(arrange(("low", 2, note("c3").s("sine").gain(1).attack(.001).release(.01)),'
            ' ("high", 4, note("c7").s("sine").gain(1).attack(.001).release(.01))))\n')
        return d, path

    @staticmethod
    def bands(path):
        import wave
        with wave.open(path) as w:
            n, sr = w.getnframes(), w.getframerate()
            x = np.frombuffer(w.readframes(n), dtype="<i2").reshape(-1, 2)[:, 0].astype(float)
        spec = np.abs(np.fft.rfft(x))
        f = np.fft.rfftfreq(len(x), 1 / sr)
        return n / sr, spec[(f > 100) & (f < 200)].sum(), spec[(f > 1900) & (f < 2300)].sum()

    def test_only_the_named_section_is_rendered(self):
        d, song_file = self.song_file()
        high, low = os.path.join(d, "high.wav"), os.path.join(d, "low.wav")
        self.assertEqual(cli_main([song_file, "--render", high, "--section", "high"]), 0)
        self.assertEqual(cli_main([song_file, "--render", low, "--section", "low"]), 0)
        seconds, lo, hi = self.bands(high)
        self.assertAlmostEqual(seconds, 4 + 2, delta=0.1)           # 4 bars + the default 2 s tail
        self.assertLess(lo, 0.02 * hi)
        seconds, lo, hi = self.bands(low)
        self.assertAlmostEqual(seconds, 2 + 2, delta=0.1)
        self.assertLess(hi, 0.02 * lo)

    def test_a_section_can_be_exported_as_an_exact_loop_with_stems(self):
        d, song_file = self.song_file()
        out = os.path.join(d, "stems")
        self.assertEqual(cli_main([song_file, "--stems", out, "--section", "high", "--loop"]), 0)
        import wave
        with wave.open(os.path.join(out, "d1.wav")) as w:
            self.assertEqual(w.getnframes(), 4 * SR)

    def test_unknown_section_is_a_clear_error(self):
        d, song_file = self.song_file()
        with self.assertRaises(SystemExit) as ctx:
            cli_main([song_file, "--render", os.path.join(d, "x.wav"), "--section", "bridge"])
        self.assertIn("low, high", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
