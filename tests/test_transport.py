"""Transport: pause, resume, seek and rewind, and the taps a GUI listens on."""
import unittest
from fractions import Fraction as Fr

import numpy as np

from pytidal import Clock, ListSink, Scheduler, arrange, pure, s
from pytidal.audio import Mixer


class FakeTime:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class HushSink(ListSink):
    def __init__(self):
        super().__init__()
        self.hushed = 0

    def hush(self):
        self.hushed += 1


def make(pattern=None, sink=None):
    ft = FakeTime()
    sink = sink or HushSink()
    sched = Scheduler(sink, clock=Clock(1.0, now=ft), lookahead=0.1)
    sched.set("d1", pattern if pattern is not None else arrange(("a", 2, pure("A")), ("b", 2, pure("B")),
                                                                 ("c", 2, pure("C"))))
    return ft, sink, sched


def run(ft, sched, seconds, step=0.05):
    for _ in range(round(seconds / step)):
        ft.t += step
        sched.tick()


def letters(sink):
    return "".join(e.value for e in sink.events)


class PauseResumeTests(unittest.TestCase):
    def test_pausing_stops_the_notes_and_holds_the_position(self):
        ft, sink, sched = make()
        run(ft, sched, 2.5)
        sched.pause()
        held = sched.position()
        count = len(sink.events)
        run(ft, sched, 5)
        self.assertEqual(len(sink.events), count)
        self.assertEqual(sched.position(), held)
        self.assertTrue(sched.paused)
        self.assertEqual(sink.hushed, 1)                              # what was queued is dropped

    def test_resume_carries_on_from_the_held_cycle_without_skips_or_repeats(self):
        ft, sink, sched = make()
        run(ft, sched, 2.5)
        sched.pause()
        before = letters(sink)
        run(ft, sched, 7)
        sched.resume()
        run(ft, sched, 4)
        self.assertEqual(letters(sink), ("AABBCC" * 2)[: len(letters(sink))])      # still in song order
        self.assertGreater(len(letters(sink)), len(before))
        self.assertFalse(sched.paused)

    def test_position_keeps_moving_after_resume(self):
        ft, sink, sched = make()
        run(ft, sched, 1.5)
        sched.pause()
        held = sched.position()
        run(ft, sched, 3)
        sched.resume()
        run(ft, sched, 2)
        self.assertAlmostEqual(float(sched.position() - held), 2.0, delta=0.1)

    def test_pause_and_resume_twice_are_harmless(self):
        ft, sink, sched = make()
        sched.resume()
        self.assertFalse(sched.paused)
        sched.pause()
        sched.pause()
        self.assertEqual(sink.hushed, 1)
        sched.resume()
        sched.resume()
        self.assertFalse(sched.paused)

    def test_a_sink_without_hush_is_fine(self):
        ft, sink, sched = make(sink=ListSink())
        run(ft, sched, 1)
        sched.pause()
        sched.resume()


class SeekTests(unittest.TestCase):
    def test_seek_while_paused_sets_where_it_resumes(self):
        ft, sink, sched = make()
        sched.pause()
        sched.seek(4)
        self.assertEqual(sched.position(), 4)
        sched.resume()
        run(ft, sched, 2)
        self.assertEqual(letters(sink)[:2], "CC")

    def test_seek_while_playing_jumps_at_once(self):
        ft, sink, sched = make()
        run(ft, sched, 1.2)
        sched.seek(4)
        run(ft, sched, 2)
        self.assertIn("C", letters(sink))
        self.assertGreaterEqual(float(sched.position()), 4)

    def test_rewind_holds_at_the_start_and_plays_from_the_top(self):
        ft, sink, sched = make()
        run(ft, sched, 3.5)
        sched.rewind()
        self.assertEqual(sched.position(), 0)
        self.assertTrue(sched.paused)
        sink.events.clear()
        sched.resume()
        run(ft, sched, 2)
        self.assertEqual(letters(sink)[:2], "AA")

    def test_seek_validates_and_ends_a_loop_that_it_leaves(self):
        ft, sink, sched = make()
        with self.assertRaises(ValueError):
            sched.seek(-1)
        run(ft, sched, 0.2)
        sched.loop("a")
        run(ft, sched, 0.2)
        sched.seek(5)
        self.assertIsNone(sched._loop)

    def test_where_follows_a_held_position(self):
        ft, sink, sched = make()
        sched.pause()
        sched.seek(Fr(5, 2))
        self.assertIn("section 'b'", sched.where())


class SilenceTests(unittest.TestCase):
    """Pause and stop must really be quiet: the notes, the notes still being made, and the reverb and echo tails."""

    def mixer(self):
        m = Mixer(44100, master=1.0, limit=False)
        m.add(0, {"s": "saw", "note": 48, "gain": 1.0, "room": 1, "size": 1, "delay": 1, "delayfeedback": 0.8,
                  "delaytime": 0.2, "attack": 0.001, "release": 0.5}, 2.0)
        return m

    def test_silence_fades_out_quickly_and_leaves_nothing_ringing(self):
        m = self.mixer()
        for _ in range(60):
            m.process(512)
        before = float(np.abs(m.process(512)).max())
        self.assertGreater(before, 0.05)
        m.silence()
        blocks = [m.process(512) for _ in range(40)]
        tail = np.concatenate(blocks[4:])                          # ~50 ms after the call
        self.assertEqual(float(np.abs(tail).max()), 0.0)           # no reverb or echo left, however long it was
        self.assertEqual((m.voices, m._buses), ([], {}))

    def test_the_fade_has_no_click(self):
        m = Mixer(44100, master=1.0, limit=False)                    # a sine, whose own steps are tiny
        m.add(0, {"s": "sine", "note": 57, "gain": 1.0, "room": 1, "attack": 0.001, "release": 0.5}, 2.0)
        for _ in range(60):
            m.process(512)
        m.silence()
        out = np.concatenate([m.process(512) for _ in range(4)])[:, 0]
        self.assertLess(float(np.abs(np.diff(out)).max()), 0.2)
        self.assertLess(abs(float(out[-1])), 0.01)

    def test_notes_still_being_synthesised_are_dropped(self):
        import concurrent.futures
        import threading

        for stop in ("silence", "clear"):
            m = Mixer(44100, master=1.0, limit=False)
            m._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            gate = threading.Event()
            m._pool.submit(gate.wait)                               # holds the only worker
            m.add_async(0, {"s": "saw", "note": 48, "gain": 1.0}, 1.0)
            getattr(m, stop)()
            gate.set()
            m._pool.shutdown(wait=True)
            out = np.concatenate([m.process(512) for _ in range(20)])
            self.assertEqual(float(np.abs(out).max()), 0.0, stop)

    def test_the_mixer_works_normally_after_a_silence(self):
        m = self.mixer()
        m.silence()
        for _ in range(10):
            m.process(512)
        m.add(m.pos, {"s": "sine", "note": 69, "gain": 1.0}, 0.5)
        self.assertGreater(float(np.abs(m.process(512)).max()), 0.05)

    def test_pause_uses_the_sinks_stop_all_when_it_has_one_and_hush_otherwise(self):
        class Both(HushSink):
            def __init__(self):
                super().__init__()
                self.stopped = 0

            def stop_all(self):
                self.stopped += 1

        ft, sink, sched = make(sink=Both())
        run(ft, sched, 1)
        sched.pause()
        self.assertEqual((sink.stopped, sink.hushed), (1, 0))
        ft, sink, sched = make(sink=HushSink())
        run(ft, sched, 1)
        sched.pause()
        self.assertEqual(sink.hushed, 1)

    def test_a_pause_waits_for_the_tick_that_is_running_so_no_note_follows_it(self):
        import threading
        import time

        order = []
        started = threading.Event()

        class Slow(ListSink):
            def handle(self, ev):
                started.set()
                time.sleep(0.15)
                order.append("note")

            def stop_all(self):
                order.append("stopped")

        ft, sink, sched = make(sink=Slow())
        ft.t += 0.5
        runner = threading.Thread(target=sched.tick)
        runner.start()
        self.assertTrue(started.wait(2))
        sched.pause()                                              # the tick is half way through its notes
        runner.join()
        self.assertEqual(order[-1], "stopped")                     # nothing was sent after the pause took effect
        self.assertGreaterEqual(order.count("note"), 1)


class VersionAndTapTests(unittest.TestCase):
    def test_the_version_counts_pattern_changes(self):
        ft, sink, sched = make()
        v = sched.version
        sched.set("d2", s("bd"))
        self.assertEqual(sched.version, v + 1)
        sched.clear("d2")
        sched.hush()
        self.assertEqual(sched.version, v + 3)

    def test_a_tap_hears_every_block_and_a_broken_tap_does_nothing(self):
        m = Mixer(44100, master=1.0)
        seen = []
        m.taps.append(lambda block: seen.append(block.copy()))
        m.taps.append(lambda block: 1 / 0)
        m.add(0, {"s": "sine", "note": 69, "gain": 1.0}, 0.1)
        out = [m.process(512) for _ in range(4)]
        self.assertEqual(len(seen), 4)
        self.assertTrue(np.array_equal(seen[0], out[0]))
        self.assertGreater(float(np.abs(seen[1]).max()), 0.01)


if __name__ == "__main__":
    unittest.main()
