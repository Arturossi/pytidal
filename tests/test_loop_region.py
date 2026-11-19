"""Looping any stretch of the song (Shift+drag on the browser timeline), not only a named section."""
import unittest
from fractions import Fraction

from pytidal import ListSink, Scheduler, s
from pytidal.scheduler import Clock


class Fixture(unittest.TestCase):
    def setUp(self):
        self.now = [0.0]
        self.sink = ListSink()
        self.sched = Scheduler(self.sink, clock=Clock(1.0, now=lambda: self.now[0]), lookahead=0.25)
        self.sched.set("d1", s("bd"))

    def play(self, seconds, step=0.25):
        end = self.now[0] + seconds
        while self.now[0] < end:
            self.now[0] += step
            self.sched.tick(self.now[0])

    def cycles(self):
        return [e.cycle for e in self.sink.events]


class LoopRegionTests(Fixture):
    def test_the_stretch_repeats_until_it_is_stopped(self):
        self.sched.loop_region(2, 4, "now")
        self.play(14)
        self.assertEqual(self.sched.loop_range(), (Fraction(2), Fraction(4)))
        tail = self.cycles()[-6:]
        self.assertEqual(set(tail), {2.0, 3.0})                            # always inside the loop ...
        self.assertTrue(all(a != b for a, b in zip(tail, tail[1:])))      # ... round and round
        self.sched.unloop()
        self.assertIsNone(self.sched.loop_range())
        self.sink.events.clear()
        self.play(5)
        self.assertGreater(max(self.cycles()), 4.0)                          # and on past it once the loop is off

    def test_a_loop_that_starts_where_the_song_is_does_not_jump(self):
        self.sched.loop_region(0, 2)
        self.play(6)
        self.assertEqual(sorted(set(self.cycles())), [0.0, 1.0])

    def test_a_held_song_stays_held(self):
        self.sched.pause()
        self.sched.loop_region(4, 6)
        self.sched.seek(4)
        self.assertTrue(self.sched.paused)
        self.assertEqual(self.sched.position(), Fraction(4))

    def test_bad_ranges_are_refused(self):
        for start, end in ((4, 4), (5, 3), (-1, 2)):
            with self.assertRaises(ValueError):
                self.sched.loop_region(start, end)
        self.assertIsNone(self.sched.loop_range())

    def test_seeking_out_of_the_loop_ends_it(self):
        self.sched.loop_region(2, 4, "now")
        self.sched.seek(10)
        self.assertIsNone(self.sched.loop_range())


if __name__ == "__main__":
    unittest.main()
