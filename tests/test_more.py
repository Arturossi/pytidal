"""Tests for the extra pattern functions and the lo-fi/drive controls."""
import unittest
from fractions import Fraction as Fr

import numpy as np

from pytidal import cat, mini, note, perlin, pure, randcat, run, s, seq, wchoose
from pytidal.audio import render_voice


def vals(p, cycle=0):
    return [e.value for e in p.first_cycle(cycle) if e.has_onset()]


def table(p, cycle=0):
    return [(e.whole.begin, e.whole.end, e.value) for e in p.first_cycle(cycle) if e.has_onset()]


class StructureTests(unittest.TestCase):
    def test_run(self):
        self.assertEqual(vals(run(4)), [0, 1, 2, 3])
        self.assertEqual(vals(run("<2 3>"), 1), [0, 1, 2])

    def test_inside_outside(self):
        p = seq("a", "b", "c", "d")
        self.assertEqual(vals(p.inside(2, lambda x: x.rev())), ["b", "a", "d", "c"])
        self.assertEqual(vals(p.outside(2, lambda x: x.rev())), ["d", "c", "b", "a"])

    def test_swing_delays_second_half_of_each_slice(self):
        p = pure("x").fast(8).swing_by(Fr(1, 4), 4)   # 4 slices of 2 events; the 2nd of each is delayed
        starts = [b for b, _, _ in table(p)]            # by a quarter of a slice (1/16 of a cycle)
        self.assertEqual(starts, [Fr(k, 16) for k in (0, 3, 4, 7, 8, 11, 12, 15)])

    def test_swing_events_are_not_lost_or_doubled_across_query_windows(self):
        p = pure("x").fast(8).swing(4)
        whole = len([e for e in p.query_arc(0, 2) if e.has_onset()])
        pieces = sum(len([e for e in p.query_arc(Fr(i, 7), Fr(i + 1, 7)) if e.has_onset()]) for i in range(14))
        self.assertEqual(whole, 16)
        self.assertEqual(pieces, 16)

    def test_rolled_staggers_chord(self):
        p = note("[c3,e3,g3,b3]").rolled_by(1)
        ev = [e for e in p.first_cycle() if e.has_onset()]
        self.assertEqual(sorted(e.whole.begin for e in ev), [0, Fr(1, 4), Fr(1, 2), Fr(3, 4)])
        self.assertTrue(all(e.whole.end == 1 for e in ev))
        down = [e.value["note"] for e in sorted(note("[c3,e3,g3]").rolled_by(-1).first_cycle(),
                                                key=lambda e: e.whole.begin)]
        self.assertEqual(down, [55, 52, 48])

    def test_rolled_leaves_single_notes_alone(self):
        self.assertEqual(table(note("c3 e3").rolled()), table(note("c3 e3")))

    def test_press_moves_onsets_into_the_event(self):
        self.assertEqual(table(seq("a", "b").press()), [(Fr(1, 4), Fr(1, 2), "a"), (Fr(3, 4), 1, "b")])
        self.assertEqual(table(seq("a", "b").press_by(Fr(1, 4)))[0][0], Fr(1, 8))

    def test_linger_repeats_the_start_of_each_cycle(self):
        self.assertEqual(vals(seq("a", "b", "c", "d").linger(Fr(1, 4))), ["a", "a", "a", "a"])
        self.assertEqual(vals(seq("a", "b", "c", "d").linger(Fr(1, 2))), ["a", "b", "a", "b"])
        self.assertEqual(vals(seq("a", "b", "c", "d").linger(Fr(-1, 4))), ["d", "d", "d", "d"])

    def test_linger_follows_the_cycle(self):
        p = cat(seq("a", "b"), seq("c", "d")).linger(Fr(1, 2))
        self.assertEqual(vals(p, 0), ["a", "a"])
        self.assertEqual(vals(p, 1), ["c", "c"])

    def test_rot_shifts_values_not_rhythm(self):
        p = seq("a", "b", "c", "d").rot(1)
        self.assertEqual(table(p), [(0, Fr(1, 4), "b"), (Fr(1, 4), Fr(1, 2), "c"),
                                    (Fr(1, 2), Fr(3, 4), "d"), (Fr(3, 4), 1, "a")])
        q = mini("a ~ b c").rot(1)
        self.assertEqual(table(q), [(0, Fr(1, 4), "b"), (Fr(1, 2), Fr(3, 4), "c"), (Fr(3, 4), 1, "a")])
        self.assertEqual(vals(seq("a", "b", "c").rot(-1)), ["c", "a", "b"])

    def test_zoom(self):
        p = seq("a", "b", "c", "d")
        self.assertEqual(table(p.zoom(Fr(1, 4), Fr(3, 4))), [(0, Fr(1, 2), "b"), (Fr(1, 2), 1, "c")])
        self.assertEqual(vals(cat(seq("a", "b"), seq("c", "d")).zoom(0, Fr(1, 2)), 1), ["c"])

    def test_bite(self):
        p = seq("a", "b", "c", "d").bite(4, "3 0")
        self.assertEqual(table(p), [(0, Fr(1, 2), "d"), (Fr(1, 2), 1, "a")])
        q = seq("a", "b", "c", "d").bite(2, "1 0")
        self.assertEqual(vals(q), ["c", "d", "a", "b"])

    def test_ply_with_applies_function_cumulatively(self):
        p = seq(1, 2).ply_with(3, lambda x: x.mul(2))
        self.assertEqual(vals(p), [1, 2, 4, 2, 4, 8])

    def test_brak(self):
        p = seq("a", "b").brak()
        self.assertEqual(table(p, 0), [(0, Fr(1, 2), "a"), (Fr(1, 2), 1, "b")])
        self.assertEqual(table(p, 1), [(Fr(5, 4), Fr(3, 2), "a"), (Fr(3, 2), Fr(7, 4), "b")])

    def test_iter_back(self):
        self.assertEqual(vals(seq("a", "b", "c").iter_back(3), 1), ["c", "a", "b"])

    def test_layer(self):
        p = seq("a", "b").layer(lambda x: x, lambda x: x.fmap(str.upper))
        self.assertEqual(sorted(vals(p)), ["A", "B", "a", "b"])

    def test_ribbon_loops_a_slice_of_cycles(self):
        p = cat("a", "b", "c", "d").ribbon(1, 2)
        self.assertEqual([vals(p, c) for c in range(5)], [["b"], ["c"], ["b"], ["c"], ["b"]])

    def test_euclid_legato_fills_gaps(self):
        p = pure("x").euclid_legato(3, 8)
        self.assertEqual(table(p), [(0, Fr(3, 8), "x"), (Fr(3, 8), Fr(6, 8), "x"), (Fr(6, 8), 1, "x")])
        q = pure("x").euclid_legato(2, 5)
        self.assertEqual([(b, e) for b, e, _ in table(q)], [(0, Fr(2, 5)), (Fr(2, 5), 1)])

    def test_hurry_speeds_up_and_sets_speed(self):
        p = s("bd sn").hurry(2)
        self.assertEqual([v["speed"] for v in vals(p)], [2.0] * 4)

    def test_jux_by(self):
        p = s("bd").jux_by(0.5, lambda x: x.fast(2))
        self.assertEqual(sorted(v["pan"] for v in vals(p)), [0.25, 0.75, 0.75])

    def test_somecycles_is_deterministic_and_mixed(self):
        p = pure("a").somecycles(lambda x: x.fmap(str.upper))
        got = [vals(p, c)[0] for c in range(40)]
        self.assertEqual(got, [vals(p, c)[0] for c in range(40)])
        self.assertTrue(5 < got.count("A") < 35)

    def test_patterned_arguments_work_on_new_functions(self):
        p = seq("a", "b", "c", "d").linger("<0.25 0.5>")
        self.assertEqual(vals(p, 0), ["a"] * 4)
        self.assertEqual(vals(p, 1), ["a", "b", "a", "b"])


class RandomTests(unittest.TestCase):
    def test_randcat_picks_one_per_cycle(self):
        p = randcat("a", "b", "c")
        picks = [vals(p, c) for c in range(30)]
        self.assertTrue(all(len(x) == 1 for x in picks))
        self.assertEqual(picks, [vals(p, c) for c in range(30)])
        self.assertEqual({x[0] for x in picks}, {"a", "b", "c"})

    def test_wchoose_respects_weights(self):
        got = vals(wchoose(("hi", 9), ("lo", 1)).segment(400))
        share = got.count("hi") / len(got)
        self.assertTrue(0.8 < share < 0.97, share)

    def test_perlin_is_smooth_and_bounded(self):
        v = [e.value for e in perlin.segment(200).first_cycle()]
        self.assertTrue(all(0 <= x <= 1 for x in v))
        self.assertLess(max(abs(a - b) for a, b in zip(v, v[1:])), 0.1)
        self.assertGreater(max(v) - min(v), 0.01)


class SynthControlTests(unittest.TestCase):
    def test_crush_reduces_the_number_of_levels(self):
        clean = render_voice({"s": "sine", "note": 60, "gain": 1.0}, 0.3)[:, 0]
        crushed = render_voice({"s": "sine", "note": 60, "gain": 1.0, "crush": 3}, 0.3)[:, 0]
        self.assertGreater(len(np.unique(np.round(clean, 5))), 200)
        self.assertLessEqual(len(np.unique(np.round(crushed, 5))), 9)

    def test_coarse_holds_samples(self):
        buf = render_voice({"s": "saw", "note": 60, "coarse": 8, "gain": 1.0}, 0.2)[:, 0]
        held = buf[2000:2064].reshape(-1, 8)
        self.assertTrue(np.allclose(held, held[:, :1], atol=1e-6))

    def test_shape_adds_harmonics_without_clipping(self):
        def third_harmonic(extra):
            x = render_voice({"s": "sine", "note": 57, "gain": 1.0, **extra}, 1.0)[:, 0]
            spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
            f = np.fft.rfftfreq(len(x), 1 / 44100)
            return spec[(f > 650) & (f < 670)].max() / spec.max()   # 3rd harmonic of 220 Hz = 660 Hz

        self.assertGreater(third_harmonic({"shape": 0.8}), 3 * third_harmonic({}) + 1e-3)
        loud = render_voice({"s": "sine", "note": 57, "gain": 1.0, "shape": 0.9}, 0.5)
        self.assertLessEqual(float(np.abs(loud).max()), 1.0)

    def test_speed_changes_drum_length(self):
        normal = render_voice({"s": "bd"}, 0.5)
        fast = render_voice({"s": "bd", "speed": 2}, 0.5)
        slow = render_voice({"s": "bd", "speed": 0.5}, 0.5)
        self.assertAlmostEqual(len(fast) / len(normal), 0.5, delta=0.01)
        self.assertAlmostEqual(len(slow) / len(normal), 2.0, delta=0.01)
        self.assertEqual(len(render_voice({"s": "sn", "speed": -1}, 0.5)), len(render_voice({"s": "sn"}, 0.5)))


if __name__ == "__main__":
    unittest.main()
