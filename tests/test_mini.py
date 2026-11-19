import unittest
from fractions import Fraction as Fr

from pytidal import MiniError, mini, note_to_midi, s, n, note, scale_degree


def vals(p, cycle=0):
    return [e.value for e in p.first_cycle(cycle) if e.has_onset()]


def table(p, cycle=0):
    return [(e.whole.begin, e.whole.end, e.value) for e in p.first_cycle(cycle) if e.has_onset()]


class MiniTests(unittest.TestCase):
    def test_sequence(self):
        self.assertEqual(table(mini("bd sn")), [(0, Fr(1, 2), "bd"), (Fr(1, 2), 1, "sn")])

    def test_numbers_are_numbers(self):
        self.assertEqual(vals(mini("1 2.5 -3")), [1, 2.5, -3])

    def test_a_decimal_may_start_with_the_point(self):
        self.assertEqual(vals(mini("1 .5 -.25 [.75 2]")), [1, 0.5, -0.25, 0.75, 2])      # .5 is 0.5, not a "." and a 5
        self.assertEqual(vals(mini("0 .. 3")), [0, 1, 2, 3])                              # ranges are not decimals
        self.assertEqual(vals(mini("0..3")), [0, 1, 2, 3])
        self.assertEqual(vals(mini("bd*2 . hh hh")), ["bd", "bd", "hh", "hh"])            # a lone dot still splits feet
        self.assertEqual(vals(mini("bd.5 sn")), ["bd.5", "sn"])                           # inside a word it is just a character

    def test_rest(self):
        self.assertEqual(vals(mini("bd ~ sn ~")), ["bd", "sn"])
        self.assertEqual(table(mini("~ bd")), [(Fr(1, 2), 1, "bd")])

    def test_brackets(self):
        self.assertEqual(table(mini("a [b c]")), [(0, Fr(1, 2), "a"), (Fr(1, 2), Fr(3, 4), "b"),
                                                   (Fr(3, 4), 1, "c")])

    def test_fast_slow(self):
        self.assertEqual(vals(mini("bd*2 sn")), ["bd", "bd", "sn"])
        self.assertEqual(table(mini("bd/2")), [(0, 2, "bd")])
        self.assertEqual(vals(mini("bd*<2 3>"), 1), ["bd", "bd", "bd"])
        self.assertEqual(vals(mini("[a b]*2")), ["a", "b", "a", "b"])

    def test_alternation(self):
        p = mini("<a b c>")
        self.assertEqual([vals(p, c) for c in range(4)], [["a"], ["b"], ["c"], ["a"]])
        q = mini("x <a b>")
        self.assertEqual(vals(q, 1), ["x", "b"])
        r = mini("<a b>!2")
        self.assertEqual(vals(r, 0), ["a", "a"])

    def test_alternation_with_steps_inside(self):
        p = mini("<[a a] b>")
        self.assertEqual(vals(p, 0), ["a", "a"])
        self.assertEqual(vals(p, 1), ["b"])

    def test_polymeter(self):
        p = mini("{a b c}%4")
        self.assertEqual(vals(p, 0), ["a", "b", "c", "a"])
        self.assertEqual(vals(p, 1), ["b", "c", "a", "b"])
        q = mini("{a b, c d e}")
        # first sequence has 2 steps, so the 3-step one is also played at 2 steps per cycle
        self.assertEqual(sorted(vals(q, 0)), ["a", "b", "c", "d"])
        self.assertEqual(sorted(vals(q, 1)), ["a", "b", "c", "e"])

    def test_stack(self):
        self.assertEqual(sorted(vals(mini("[a, b c]"))), ["a", "b", "c"])
        self.assertEqual(sorted(vals(mini("a, b"))), ["a", "b"])

    def test_weights_and_elongation(self):
        self.assertEqual(table(mini("a@3 b")), [(0, Fr(3, 4), "a"), (Fr(3, 4), 1, "b")])
        self.assertEqual(table(mini("a _ _ b")), [(0, Fr(3, 4), "a"), (Fr(3, 4), 1, "b")])

    def test_replicate(self):
        self.assertEqual(vals(mini("a!3 b")), ["a", "a", "a", "b"])
        self.assertEqual(vals(mini("a! b")), ["a", "a", "b"])

    def test_euclid(self):
        self.assertEqual([b for b, _, _ in table(mini("bd(3,8)"))], [0, Fr(3, 8), Fr(6, 8)])
        self.assertEqual([b for b, _, _ in table(mini("bd(3,8,2)"))], [Fr(1, 8), Fr(4, 8), Fr(6, 8)])
        self.assertEqual(len(vals(mini("bd(<3 5>,8)"), 1)), 5)

    def test_degrade(self):
        p = mini("hh*64?")
        a = len(vals(p))
        self.assertEqual(a, len(vals(p)))
        self.assertTrue(16 < a < 48, a)
        self.assertEqual(len(vals(mini("hh*64?0.9"))) < 20, True)

    def test_random_choice_is_stable_per_cycle(self):
        p = mini("a | b | c")
        seen = {vals(p, c)[0] for c in range(30)}
        self.assertTrue(seen <= {"a", "b", "c"} and len(seen) > 1)
        self.assertEqual(vals(p, 5), vals(p, 5))

    def test_dot_groups(self):
        self.assertEqual(table(mini("a . b c")), [(0, Fr(1, 2), "a"), (Fr(1, 2), Fr(3, 4), "b"),
                                                  (Fr(3, 4), 1, "c")])

    def test_ranges(self):
        self.assertEqual(vals(mini("0 .. 3")), [0, 1, 2, 3])
        self.assertEqual(vals(mini("3 .. 1")), [3, 2, 1])

    def test_words_with_colons_and_sharps(self):
        self.assertEqual(vals(mini("bd:3 c#4 808bd")), ["bd:3", "c#4", "808bd"])

    def test_errors(self):
        for bad in ("[a b", "a b]", "bd(3)", "a@", "~~~ $", "a, b | c"):
            with self.assertRaises(MiniError, msg=bad):
                mini(bad)


class ControlTests(unittest.TestCase):
    def test_s_splits_sample_index(self):
        self.assertEqual(vals(s("bd:3 sn")), [{"s": "bd", "n": 3}, {"s": "sn"}])

    def test_chaining_keeps_structure_from_left(self):
        p = s("bd sn").gain("<1 0.5>").pan(0.25)
        self.assertEqual(vals(p, 1), [{"s": "bd", "gain": 0.5, "pan": 0.25}, {"s": "sn", "gain": 0.5, "pan": 0.25}])

    def test_note_names(self):
        self.assertEqual(note_to_midi("c3"), 48)
        self.assertEqual(note_to_midi("a4"), 69)
        self.assertEqual(note_to_midi("ef3"), 51)
        self.assertEqual(note_to_midi("cs4"), 61)
        self.assertEqual(note_to_midi("bb2"), 46)
        self.assertEqual(vals(note("c3 e3")), [{"note": 48}, {"note": 52}])

    def test_scale(self):
        self.assertEqual(scale_degree("c3", "major", 2), 52)
        self.assertEqual(scale_degree("c3", "minor", 9), 48 + 12 + 3)
        self.assertEqual(vals(n("0 2 -1").scale("C:major")), [{"note": 48}, {"note": 52}, {"note": 47}])

    def test_dict_add(self):
        p = n("0 1").add(n(2))
        self.assertEqual(vals(p), [{"n": 2}, {"n": 3}])

    def test_number_on_controls_acts_on_pitch(self):
        self.assertEqual(vals(note("c3").add(7)), [{"note": 55}])
        self.assertEqual(vals(n("0 1").add(2)), [{"n": 2}, {"n": 3}])
        self.assertEqual(vals(12 + note("c3")), [{"note": 60}])

    def test_camel_case_aliases(self):
        self.assertEqual(len(vals(mini("a*16").degradeBy(1))), 0)
        self.assertEqual(len(vals(mini("a").fastGap(2))), 1)


if __name__ == "__main__":
    unittest.main()
