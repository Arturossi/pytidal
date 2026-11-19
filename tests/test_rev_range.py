import unittest
from fractions import Fraction as Fr

import numpy as np

from pytidal import cat, note, pure, s, seq, stack
from pytidal.audio import render_voice


def vals(p, cycle=0):
    return [e.value for e in p.first_cycle(cycle) if e.has_onset()]


def per_cycle(p, n):
    return [vals(p, c)[0] if vals(p, c) else None for c in range(n)]


class RevRangeTests(unittest.TestCase):
    def test_reverses_a_stretch_of_whole_cycles(self):
        p = cat("a", "b", "c", "d", "e", "f").rev_range(1, 4)
        self.assertEqual(per_cycle(p, 6), ["a", "d", "c", "b", "e", "f"])

    def test_reverses_inside_a_cycle(self):
        p = seq("a", "b", "c", "d").rev_range(Fr(1, 4), Fr(3, 4))
        self.assertEqual(vals(p), ["a", "c", "b", "d"])

    def test_whole_cycle_range_equals_rev(self):
        p = seq("a", "b", "c")
        self.assertEqual(vals(p.rev_range(0, 1)), vals(p.rev()))

    def test_outside_the_range_is_untouched(self):
        base = cat("a", "b", "c", "d", "e", "f")
        p = base.rev_range(2, 4)
        for c in (0, 1, 4, 5, 6, 7):
            self.assertEqual(vals(p, c), vals(base, c))

    def test_reversing_twice_gives_the_original(self):
        base = cat("a", "b", "c", "d", "e", "f")
        self.assertEqual(per_cycle(base.rev_range(1, 5).rev_range(1, 5), 6), per_cycle(base, 6))

    def test_event_times_are_mirrored(self):
        p = seq("a", "b", "c", "d").rev_range(0, 1)
        ev = [(e.whole.begin, e.whole.end, e.value) for e in p.first_cycle() if e.has_onset()]
        self.assertEqual(ev, [(0, Fr(1, 4), "d"), (Fr(1, 4), Fr(1, 2), "c"),
                              (Fr(1, 2), Fr(3, 4), "b"), (Fr(3, 4), 1, "a")])

    def test_no_events_lost_or_doubled_when_queried_in_small_windows(self):
        p = cat("a", "b", "c", "d", "e", "f").rev_range(1, 5)
        whole = sorted((e.whole.begin, e.value) for e in p.query_arc(0, 6) if e.has_onset())
        pieces = sorted((e.whole.begin, e.value)
                        for i in range(60) for e in p.query_arc(Fr(i, 10), Fr(i + 1, 10)) if e.has_onset())
        self.assertEqual(len(whole), 6)
        self.assertEqual(pieces, whole)

    def test_events_straddling_the_edge_are_kept_once(self):
        # a note spanning cycles 0.5..1.5 with the stretch starting at 1: still exactly one onset
        p = pure("x").slow(2).late(Fr(1, 2)).rev_range(1, 3)
        onsets = [e for e in p.query_arc(0, 4) if e.has_onset()]
        self.assertEqual(len(onsets), len({e.whole.begin for e in onsets}))

    def test_stacks_and_chords_move_together(self):
        p = cat(stack("a", "A"), "b", "c").rev_range(0, 3)
        self.assertEqual(sorted(vals(p, 2)), ["A", "a"])
        self.assertEqual(vals(p, 0), ["c"])

    def test_every_repeats_the_stretch_on_each_loop(self):
        p = cat("a", "b", "c", "d").rev_range(1, 3, every=4)
        self.assertEqual(per_cycle(p, 8), ["a", "c", "b", "d", "a", "c", "b", "d"])

    def test_without_every_only_the_first_pass_changes(self):
        p = cat("a", "b", "c", "d").rev_range(1, 3)
        self.assertEqual(per_cycle(p, 8), ["a", "c", "b", "d", "a", "b", "c", "d"])

    def test_empty_or_backwards_range_does_nothing(self):
        base = cat("a", "b", "c")
        self.assertEqual(per_cycle(base.rev_range(2, 2), 3), ["a", "b", "c"])
        self.assertEqual(per_cycle(base.rev_range(3, 1), 3), ["a", "b", "c"])

    def test_zero_width_queries_work(self):
        p = pure("x").rev_range(0, 2)
        self.assertEqual(len(p.query_arc(Fr(1, 2), Fr(1, 2))), 1)
        self.assertEqual(len(p.query_arc(5, 5)), 1)

    def test_camel_case_alias(self):
        self.assertEqual(per_cycle(cat("a", "b", "c").revRange(0, 3), 3), ["c", "b", "a"])


class ReverseSoundTests(unittest.TestCase):
    def test_sound_flag_marks_only_the_stretch(self):
        p = cat(s("a"), s("b"), s("c"), s("d")).rev_range(1, 3, sound=True)
        flags = [vals(p, c)[0].get("reverse") for c in range(4)]
        self.assertEqual(flags, [None, 1, 1, None])

    def test_reversed_bell_swells_into_the_end(self):
        fwd = render_voice({"s": "gm_celesta", "note": 60, "gain": 1.0}, 1.0)[:, 0]
        rev = render_voice({"s": "gm_celesta", "note": 60, "gain": 1.0, "reverse": 1}, 1.0)[:, 0]
        self.assertLess(int(np.argmax(np.abs(fwd))), 0.1 * len(fwd))
        self.assertGreater(int(np.argmax(np.abs(rev))), 0.8 * len(rev))
        self.assertAlmostEqual(len(rev) / 44100, 1.0, delta=0.01)   # ends where the note ends

    def test_reversed_drum_is_the_mirror_image(self):
        fwd = render_voice({"s": "sn", "gain": 1.0}, 0.5)
        rev = render_voice({"s": "sn", "gain": 1.0, "reverse": 1}, 0.5)
        # sn is random noise per hit, so compare the shape: loud at the end instead of the start
        self.assertGreater(float(np.abs(rev[-2000:]).max()), float(np.abs(rev[:2000]).max()))
        self.assertGreater(float(np.abs(fwd[:2000]).max()), float(np.abs(fwd[-2000:]).max()))


if __name__ == "__main__":
    unittest.main()
