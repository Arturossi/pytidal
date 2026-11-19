import unittest
from fractions import Fraction as Fr

from pytidal import (bjorklund, fastcat, pure, rand, saw, seq, silence, sine, slowcat, stack,
                     timecat, mini, irand)


def vals(p, cycle=0):
    return [e.value for e in p.first_cycle(cycle) if e.has_onset()]


def table(p, cycle=0):
    return [(e.whole.begin, e.whole.end, e.value) for e in p.first_cycle(cycle) if e.has_onset()]


class CoreTests(unittest.TestCase):
    def test_pure_has_one_event_per_cycle(self):
        self.assertEqual(table(pure("a")), [(0, 1, "a")])
        self.assertEqual(table(pure("a"), 3), [(3, 4, "a")])

    def test_fastcat_and_slowcat(self):
        self.assertEqual(table(fastcat("a", "b")), [(0, Fr(1, 2), "a"), (Fr(1, 2), 1, "b")])
        p = slowcat("a", "b", "c")
        self.assertEqual([vals(p, c) for c in range(4)], [["a"], ["b"], ["c"], ["a"]])

    def test_fast_slow(self):
        self.assertEqual(vals(pure("a").fast(3)), ["a", "a", "a"])
        self.assertEqual(table(seq("a", "b").slow(2)), [(0, 1, "a")])
        self.assertEqual(vals(seq("a", "b").slow(2), 1), ["b"])

    def test_rev(self):
        self.assertEqual(vals(seq("a", "b", "c").rev()), ["c", "b", "a"])

    def test_early_late(self):
        self.assertEqual(vals(seq("a", "b").early(Fr(1, 2))), ["b", "a"])
        self.assertEqual(vals(seq("a", "b").late(Fr(1, 2))), ["b", "a"])

    def test_every(self):
        p = pure("a").every(3, lambda x: x.fmap(str.upper))
        self.assertEqual([vals(p, c) for c in range(4)], [["A"], ["a"], ["a"], ["A"]])

    def test_patterned_arguments(self):
        p = pure("a").fast("<1 2>")
        self.assertEqual(len(vals(p, 0)), 1)
        self.assertEqual(len(vals(p, 1)), 2)

    def test_stack_and_timecat(self):
        self.assertEqual(sorted(vals(stack("a", "b"))), ["a", "b"])
        self.assertEqual(table(timecat((3, "a"), (1, "b"))), [(0, Fr(3, 4), "a"), (Fr(3, 4), 1, "b")])

    def test_off_and_superimpose(self):
        p = seq("a", "b").off(Fr(1, 4), lambda x: x.fmap(str.upper))
        self.assertEqual(len(vals(p)), 4)
        self.assertEqual(len(vals(pure(1).superimpose(lambda x: x.fmap(lambda v: v + 1)))), 2)

    def test_ply_and_segment(self):
        self.assertEqual(vals(seq("a", "b").ply(2)), ["a", "a", "b", "b"])
        self.assertEqual(len(vals(sine.segment(4))), 4)
        self.assertTrue(all(0 <= v <= 1 for v in vals(saw.segment(8))))

    def test_iter_palindrome(self):
        p = seq("a", "b", "c").iter(3)
        self.assertEqual(vals(p, 1), ["b", "c", "a"])
        q = seq("a", "b").palindrome()
        self.assertEqual(vals(q, 1), ["b", "a"])

    def test_chunk_and_within(self):
        p = seq("a", "b", "c", "d").chunk(4, lambda x: x.fmap(str.upper))
        self.assertEqual(vals(p, 0), ["A", "b", "c", "d"])
        self.assertEqual(vals(p, 1), ["a", "B", "c", "d"])

    def test_arithmetic(self):
        self.assertEqual(vals(seq(1, 2) + 10), [11, 12])
        self.assertEqual(vals(100 - seq(1, 2)), [99, 98])
        self.assertEqual(vals(seq(1, 2).mul("<2 3>"), 1), [3, 6])
        self.assertEqual(vals(seq(0, 1).range(10, 20)), [10, 20])

    def test_struct_and_mask(self):
        expected = [(0, Fr(1, 4), "x"), (Fr(1, 2), Fr(3, 4), "x"), (Fr(3, 4), 1, "x")]
        self.assertEqual(table(pure("x").struct("t f t t")), expected)
        self.assertEqual(table(pure("x").struct("1 0 1 1")), expected)
        self.assertEqual(table(pure("x").struct(seq(True, False, True, True))), expected)
        self.assertEqual(vals(seq("a", "b", "c", "d").mask("1 0")), ["a", "b"])

    def test_bjorklund_matches_tidal(self):
        def s(k, n):
            return "".join("x" if b else "." for b in bjorklund(k, n))

        self.assertEqual(s(3, 8), "x..x..x.")
        self.assertEqual(s(5, 8), "x.xx.xx.")
        self.assertEqual(s(2, 5), "x.x..")
        self.assertEqual(s(4, 4), "xxxx")
        self.assertEqual(s(0, 4), "....")
        self.assertEqual(s(7, 16), "x..x.x.x..x.x.x.")

    def test_euclid_method(self):
        self.assertEqual([b for _, _, b in table(pure("bd").euclid(3, 8))].__len__(), 3)
        starts = [b for b, _, _ in table(pure("bd").euclid(3, 8))]
        self.assertEqual(starts, [0, Fr(3, 8), Fr(6, 8)])
        rot = [b for b, _, _ in table(pure("bd").euclid(3, 8, 2))]
        self.assertEqual(rot, [Fr(1, 8), Fr(4, 8), Fr(6, 8)])


class RandomTests(unittest.TestCase):
    def test_rand_is_deterministic_and_in_range(self):
        a = [e.value for e in rand.segment(16).first_cycle(0)]
        b = [e.value for e in rand.segment(16).first_cycle(0)]
        self.assertEqual(a, b)
        self.assertTrue(all(0 <= v < 1 for v in a))
        self.assertGreater(len(set(a)), 8)

    def test_irand_range(self):
        v = vals(irand(8).segment(32))
        self.assertTrue(all(isinstance(x, int) and 0 <= x < 8 for x in v))

    def test_degrade_drops_roughly_half_and_is_stable(self):
        p = pure("a").fast(64).degrade()
        n = len(vals(p))
        self.assertEqual(n, len(vals(p)))
        self.assertTrue(16 < n < 48, n)

    def test_sometimes_keeps_every_event_once(self):
        p = pure("a").fast(32).sometimes(lambda x: x.fmap(str.upper))
        v = vals(p)
        self.assertEqual(len(v), 32)
        self.assertTrue(0 < v.count("A") < 32)

    def test_degrade_by_zero_and_one(self):
        self.assertEqual(len(vals(pure("a").fast(8).degrade_by(0))), 8)
        self.assertEqual(len(vals(pure("a").fast(8).degrade_by(1))), 0)


class WholeFragmentTests(unittest.TestCase):
    def test_onset_only_once_across_split_queries(self):
        p = seq("a", "b")
        first = [e for e in p.query_arc(0, Fr(1, 4)) if e.has_onset()]
        second = [e for e in p.query_arc(Fr(1, 4), Fr(3, 4)) if e.has_onset()]
        self.assertEqual([e.value for e in first], ["a"])
        self.assertEqual([e.value for e in second], ["b"])

    def test_silence(self):
        self.assertEqual(silence.first_cycle(), [])


if __name__ == "__main__":
    unittest.main()
