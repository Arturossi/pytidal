"""stutWith, chooseCycles and nrpn: the last of the Tidal functions that were missing."""
import time
import unittest

from pytidal import chooseCycles, choose_cycles, gain, note, nrpn, s, stack
from pytidal.audio import render_voice
from pytidal.controls import as_params, is_control_only
from fractions import Fraction

from pytidal.midi import MidiSink, midi_bytes, nrpn_messages, nrpn_of, read_midi
from pytidal.scheduler import SchedEvent
from pytidal.viz import collect_notes
from pytidal.web import roll_notes


class FakePort:
    def __init__(self):
        self.sent, self.closed = [], False

    def write(self, data):
        self.sent.append(bytes(data))

    def close(self):
        self.closed = True


def onsets(p, cycle=0):
    return [(str(b), v) for b, v in sorted(((e.whole.begin, e.value) for e in p.first_cycle(cycle) if e.has_onset()), key=lambda x: x[0])]


class StutWithTests(unittest.TestCase):
    def test_each_copy_is_changed_once_more_than_the_one_before(self):
        p = note("c3").stut_with(3, 0.25, lambda x: x.add(note(12)))
        self.assertEqual([(t, v["note"]) for t, v in onsets(p)], [("0", 48), ("1/4", 60), ("1/2", 72)])

    def test_one_copy_is_the_pattern_itself_and_camel_case_works(self):
        self.assertEqual(onsets(note("c3 e3").stut_with(1, 0.25, lambda x: x.add(note(12)))), onsets(note("c3 e3")))
        a = note("c3").stutWith(2, 0.125, lambda x: x.add(note(7)))
        self.assertEqual([v["note"] for _, v in onsets(a)], [48, 55])

    def test_echo_with_is_the_same_function(self):
        f = lambda x: x.add(note(12))
        self.assertEqual(onsets(note("c3").echo_with(3, 0.25, f)), onsets(note("c3").stut_with(3, 0.25, f)))

    def test_the_count_can_be_a_pattern(self):
        p = note("c3").stut_with("<2 3>", 0.25, lambda x: x.add(note(12)))
        self.assertEqual(len(onsets(p, 0)), 2)
        self.assertEqual(len(onsets(p, 1)), 3)


class ChooseCyclesTests(unittest.TestCase):
    def test_one_pick_per_cycle_and_the_same_every_time(self):
        p = choose_cycles("a b", "c d", "e f")
        for c in range(8):
            self.assertEqual(len(p.first_cycle(c)), 2)
            self.assertEqual([e.value for e in p.first_cycle(c)], [e.value for e in p.first_cycle(c)])

    def test_every_option_turns_up_and_the_alias_exists(self):
        self.assertIs(chooseCycles, choose_cycles)
        seen = {onsets(choose_cycles("a", "b", "c"), c)[0][1] for c in range(40)}
        self.assertEqual(seen, {"a", "b", "c"})


class NrpnTests(unittest.TestCase):
    def test_the_control_splits_into_number_and_value(self):
        self.assertEqual([as_params(e.value) for e in nrpn("10:64").first_cycle()], [{"nrpnn": 10, "nrpv": 64}])
        self.assertEqual(as_params(nrpn("<1:2 3:4>").first_cycle(1)[0].value), {"nrpnn": 3, "nrpv": 4})

    def test_a_bad_form_says_what_it_wants(self):
        with self.assertRaises(ValueError) as caught:
            nrpn("10").first_cycle()
        self.assertIn("number:value", str(caught.exception))

    def test_messages_are_the_four_controllers_in_order(self):
        self.assertEqual([tuple(m) for m in nrpn_messages(2, 130, 1000)],
                         [(0xB2, 99, 1), (0xB2, 98, 2), (0xB2, 6, 7), (0xB2, 38, 104)])
        self.assertEqual(nrpn_of({"nrpnn": 99999, "nrpv": -3}), (16383, 0))
        self.assertIsNone(nrpn_of({"s": "bd"}))

    def test_an_nrpn_alone_is_a_message_and_makes_no_sound(self):
        self.assertTrue(is_control_only({"nrpnn": 1, "nrpv": 2}))
        self.assertFalse(is_control_only({"nrpnn": 1, "nrpv": 2, "note": 60}))
        self.assertIsNone(render_voice({"nrpnn": 1, "nrpv": 2}, 0.5, 22050))
        self.assertEqual(collect_notes({"d1": nrpn("10:64")}, 0, 1), [])
        self.assertEqual(roll_notes({"d1": nrpn("10:64")}, 0, 1)["notes"], [])

    def test_the_sink_sends_the_message_on_its_own(self):
        clock, port = {"t": 1000.0}, FakePort()
        sink = MidiSink(output=port, now=lambda: clock["t"])
        sink.handle(SchedEvent(1000.0, 0.0, 0.5, 0.5, {"nrpnn": 130, "nrpv": 1000}, "d1"))
        end = time.time() + 2
        while len(port.sent) < 4 and time.time() < end:
            time.sleep(0.005)
        sent = list(port.sent)
        sink.close()
        self.assertEqual([m[1:] for m in sent], [bytes([99, 1]), bytes([98, 2]), bytes([6, 7]), bytes([38, 104])])
        self.assertFalse([m for m in sent if m[0] & 0xF0 in (0x90, 0xC0)])      # no note, no program change

    def test_with_a_note_the_message_goes_just_before_it(self):
        clock, port = {"t": 1000.0}, FakePort()
        sink = MidiSink(output=port, now=lambda: clock["t"])
        sink.handle(SchedEvent(1000.0, 0.0, 0.5, 0.5, {"note": 60, "s": "gm_flute", "nrpnn": 5, "nrpv": 6}, "d1"))
        end = time.time() + 2
        while len(port.sent) < 6 and time.time() < end:
            time.sleep(0.005)
        sent = list(port.sent)
        sink.close()
        kinds = [m[0] & 0xF0 for m in sent]
        self.assertLess(max(i for i, k in enumerate(kinds) if k == 0xB0), kinds.index(0x90))

    def test_the_midi_file_carries_the_message(self):
        data = midi_bytes({"d1": stack(nrpn("10:64"), note("c3").s("gm_flute"))}, 1, cps=1)
        self.assertIn(bytes([0xB0, 99, 0]), data)
        self.assertIn(bytes([0xB0, 38, 64]), data)
        _, tracks = read_midi(data)
        notes = [e for _, events in tracks for e in events if e[1] == "on"]
        self.assertEqual(len(notes), 1)


if __name__ == "__main__":
    unittest.main()


class MidiClockTests(unittest.TestCase):
    def run_song(self, cps=1.0, seconds=1.0, clock=True, steps=None):
        from pytidal.scheduler import Clock, Scheduler
        now = {"t": 1000.0}
        port = FakePort()
        sink = MidiSink(output=port, now=lambda: now["t"], clock=clock)
        sched = Scheduler(sink, clock=Clock(cps, now=lambda: now["t"]), lookahead=seconds)
        sched.set("d1", note("c4"))
        sched.tick(now["t"])
        return now, port, sink, sched

    def flush(self, now, port, sink, until):
        now["t"] = until
        end = time.time() + 2
        while sink._queue and time.time() < end and sink._queue[0][0] <= until:
            time.sleep(0.005)
        time.sleep(0.02)

    def test_a_cycle_has_ninety_six_pulses_after_a_start(self):
        now, port, sink, sched = self.run_song(cps=1.0, seconds=1.0)
        self.flush(now, port, sink, 1002.0)
        sent = list(port.sent)
        sink.close()
        self.assertEqual([m for m in sent if m[0] >= 0xF0][0], bytes([0xFA]))
        self.assertEqual(sum(1 for m in sent if m == bytes([0xF8])), 96)

    def test_clock_is_off_by_default(self):
        now, port, sink, sched = self.run_song(clock=False)
        self.flush(now, port, sink, 1002.0)
        sent = list(port.sent)
        sink.close()
        self.assertFalse([m for m in sent if m[0] >= 0xF0])

    def test_pause_sends_stop_and_resume_continues_at_the_song_position(self):
        now, port, sink, sched = self.run_song(cps=1.0, seconds=0.5)
        self.flush(now, port, sink, 1000.6)
        sched.pause()
        self.assertEqual(port.sent[-1], bytes([0xFC]))
        sched.seek(2)                                             # held at cycle 2, which is 32 sixteenths
        now["t"] = 1001.0
        sched.resume()
        sched.tick(now["t"])
        self.flush(now, port, sink, 1002.0)
        sent = list(port.sent)
        sink.close()
        self.assertIn(bytes([0xF2, 32, 0]), sent)
        self.assertLess(sent.index(bytes([0xF2, 32, 0])), sent.index(bytes([0xFB])))

    def test_close_stops_a_running_receiver(self):
        now, port, sink, sched = self.run_song()
        self.flush(now, port, sink, 1000.5)
        sink.close()
        self.assertIn(bytes([0xFC]), port.sent)


class OperatorTests(unittest.TestCase):
    def vals(self, p):
        return sorted((str(e.whole.begin), tuple(sorted(e.value.items()))) for e in p.first_cycle())

    def test_hash_keeps_the_left_rhythm_and_the_right_values_win(self):
        p = s("bd sn").op("#", s("hh"))
        self.assertEqual([(str(e.whole.begin), e.value["s"]) for e in p.first_cycle()], [("0", "hh"), ("1/2", "hh")])
        self.assertEqual(self.vals(s("bd sn") >> note("1")), self.vals(s("bd sn").op("|>", note("1"))))

    def test_bars_choose_where_the_rhythm_comes_from(self):
        a, b = note("1 2"), note("10 20 30 40")
        starts = lambda p: {str(e.whole.begin) for e in p.first_cycle()}
        self.assertEqual(starts(a.op("|+|", b)), {"0", "1/4", "1/2", "3/4"})
        self.assertEqual(starts(a.op("|+", b)), {"0", "1/2"})
        self.assertEqual(starts(a.op("+|", b)), {"0", "1/4", "1/2", "3/4"})
        self.assertEqual(starts(a.op("+", b)), starts(a.op("|+|", b)))

    def test_calculations_work_key_by_key(self):
        p = note("1 2").op("|*|", note("10"))
        self.assertEqual(sorted(e.value["note"] for e in p.first_cycle()), [10, 20])
        q = s("bd").gain(0.5).op("|+", gain(0.25))
        self.assertEqual([e.value["gain"] for e in q.first_cycle()], [0.75])

    def test_left_and_right_value_choice(self):
        self.assertEqual([e.value["note"] for e in (note("1 2") << note("9")).first_cycle()], [1, 2])
        self.assertEqual([e.value["note"] for e in note("1 2").op("|>", note("9")).first_cycle()], [9, 9])
        self.assertEqual([e.value for e in s("bd").set(s("sn")).first_cycle()], [{"s": "sn"}])

    def test_unknown_operators_are_refused(self):
        with self.assertRaises(ValueError):
            note("1").op("|?|", note("2"))


class SampleCuttingTests(unittest.TestCase):
    def test_chop_cuts_each_event_into_consecutive_pieces(self):
        p = s("break").chop(4)
        ev = sorted(p.first_cycle(), key=lambda e: e.whole.begin)
        self.assertEqual([(e.value["begin"], e.value["end"]) for e in ev], [(0.0, 0.25), (0.25, 0.5), (0.5, 0.75), (0.75, 1.0)])
        self.assertEqual([str(e.whole.begin) for e in ev], ["0", "1/4", "1/2", "3/4"])

    def test_chop_stays_inside_an_existing_begin_and_end(self):
        ev = sorted(s("a").begin(0.5).end(1).chop(2).first_cycle(), key=lambda e: e.whole.begin)
        self.assertEqual([(e.value["begin"], e.value["end"]) for e in ev], [(0.5, 0.75), (0.75, 1.0)])

    def test_chop_takes_a_pattern_and_refuses_zero(self):
        p = s("a b").chop("<2 3>")
        self.assertEqual((len(p.first_cycle(0)), len(p.first_cycle(1))), (4, 6))
        with self.assertRaises(ValueError):
            s("a").chop(0).first_cycle()

    def test_striate_plays_the_first_piece_of_everything_first(self):
        ev = sorted(s("a b").striate(2).first_cycle(), key=lambda e: e.whole.begin)
        self.assertEqual([(e.value["s"], e.value["begin"]) for e in ev], [("a", 0.0), ("b", 0.0), ("a", 0.5), ("b", 0.5)])

    def test_loop_at_stretches_a_sample_over_n_cycles(self):
        ev = s("break").loop_at(2).first_cycle()
        self.assertEqual([(e.whole.end - e.whole.begin, e.value["splice"]) for e in ev], [(2, 1)])
        self.assertEqual(len(s("break").loopAt(4).first_cycle()), 1)


class MidiControlInTests(unittest.TestCase):
    def tearDown(self):
        from pytidal.midi import set_cc
        for n in (74, 1):
            set_cc(n, 0)
            set_cc(n, 0, 2)

    def test_cc_follows_the_knob_and_scales(self):
        from pytidal import cc
        from pytidal.midi import set_cc
        self.assertEqual([e.value for e in cc(74).segment(1).first_cycle()], [0.0])        # nothing moved yet
        set_cc(74, 127)
        self.assertEqual([e.value for e in cc(74).range(200, 2200).segment(1).first_cycle()], [2200.0])
        set_cc(74, 64)
        self.assertAlmostEqual(cc(74).segment(1).first_cycle()[0].value, 64 / 127)

    def test_a_control_can_follow_a_knob(self):
        from pytidal import cc
        from pytidal.midi import set_cc
        set_cc(74, 127)
        p = s("bd*2").lpf(cc(74).range(200, 2200))
        self.assertEqual([e.value["cutoff"] for e in p.first_cycle()], [2200.0, 2200.0])
        set_cc(74, 0)
        self.assertEqual([e.value["cutoff"] for e in p.first_cycle()], [200.0, 200.0])

    def test_a_channel_can_be_picked(self):
        from pytidal import cc
        from pytidal.midi import set_cc
        set_cc(1, 127, 2)
        self.assertEqual(cc(1, channel=2).segment(1).first_cycle()[0].value, 1.0)
        self.assertEqual(cc(1, channel=3).segment(1).first_cycle()[0].value, 0.0)

    def test_the_listener_reads_control_changes_from_a_device(self):
        from types import SimpleNamespace as Msg
        from pytidal import cc
        from pytidal.midi import MidiControlIn

        class Device:
            def __init__(self):
                self.queue = [Msg(type="note_on", note=60, velocity=90, channel=0),
                              Msg(type="control_change", control=74, value=100, channel=2)]
                self.closed = False

            def iter_pending(self):
                out, self.queue = self.queue, []
                return out

            def close(self):
                self.closed = True

        device = Device()
        listener = MidiControlIn(opener=lambda name: device, interval=0.001)
        end = time.time() + 2
        while device.queue and time.time() < end:
            time.sleep(0.005)
        time.sleep(0.02)
        self.assertAlmostEqual(cc(74).segment(1).first_cycle()[0].value, 100 / 127)
        self.assertAlmostEqual(cc(74, channel=2).segment(1).first_cycle()[0].value, 100 / 127)
        listener.close()
        self.assertTrue(device.closed)


class MidiClockInTests(unittest.TestCase):
    def make(self):
        from pytidal.midi import MidiClockIn
        from pytidal.scheduler import Clock, ListSink, Scheduler
        clock = {"t": 0.0}
        sched = Scheduler(ListSink(), clock=Clock(0.5, now=lambda: clock["t"]))

        class Quiet:
            def iter_pending(self):
                return []

            def close(self):
                pass

        follower = MidiClockIn(sched, opener=lambda name: Quiet(), now=lambda: clock["t"], interval=0.5)
        return clock, sched, follower

    def pulses(self, clock, follower, count, gap):
        for _ in range(count):
            clock["t"] += gap
            follower.handle("clock")

    def test_the_tempo_follows_the_pulses(self):
        clock, sched, follower = self.make()
        gap = 1 / (96 * 1.0)                                   # 96 pulses a second is one cycle a second
        self.pulses(clock, follower, 60, gap)
        self.assertAlmostEqual(sched.clock.cps, 1.0, places=2)
        self.pulses(clock, follower, 60, gap / 2)               # twice as fast
        self.assertAlmostEqual(sched.clock.cps, 2.0, places=2)
        follower.close()

    def test_start_stop_and_continue_drive_the_transport(self):
        clock, sched, follower = self.make()
        follower.handle("stop")
        self.assertTrue(sched.paused)
        follower.handle("start")
        self.assertFalse(sched.paused)
        follower.handle("stop")
        follower.handle("continue")
        self.assertFalse(sched.paused)
        follower.close()

    def test_a_fake_device_is_read(self):
        from types import SimpleNamespace as Msg
        from pytidal.midi import MidiClockIn
        from pytidal.scheduler import ListSink, Scheduler

        class Device:
            def __init__(self):
                self.queue = [Msg(type="stop"), Msg(type="note_on")]

            def iter_pending(self):
                out, self.queue = self.queue, []
                return out

            def close(self):
                pass

        sched = Scheduler(ListSink())
        follower = MidiClockIn(sched, opener=lambda name: Device(), interval=0.001)
        end = time.time() + 2
        while not sched.paused and time.time() < end:
            time.sleep(0.005)
        follower.close()
        self.assertTrue(sched.paused)


class LinkTests(unittest.TestCase):
    """Ableton Link with a fake session whose beat grid runs on a fake clock."""

    class FakeSession:
        def __init__(self, now, bpm=120.0, start=100.0):
            self.now, self.bpm, self.start, self.t0 = now, bpm, start, now()
            self.sent, self.closed = [], False

        def read(self):
            return self.start + (self.now() - self.t0) * self.bpm / 60.0, self.bpm

        def set_tempo(self, bpm):
            beat = self.read()[0]
            self.start, self.t0, self.bpm = beat, self.now(), bpm
            self.sent.append(bpm)

        def peers(self):
            return 2

        def close(self):
            self.closed = True

    def make(self, bpm=120.0, start=100.3):
        from pytidal.linksync import LinkSync
        from pytidal.scheduler import Clock, ListSink, Scheduler
        t = {"v": 50.0}
        now = lambda: t["v"]
        sched = Scheduler(ListSink(), clock=Clock(0.5, now=now), lookahead=0.1)
        session = self.FakeSession(now, bpm, start)
        sync = LinkSync(sched, session=session, interval=3600)          # polled by hand, no thread work
        return t, sched, session, sync

    def advance(self, t, sync, seconds, step=0.005):
        for _ in range(int(round(seconds / step))):
            t["v"] += step
            sync.poll()

    def test_the_tempo_and_the_beat_follow_the_session(self):
        t, sched, session, sync = self.make(bpm=90.0)
        self.assertAlmostEqual(sched.clock.cps, 90 / 240, places=6)
        self.advance(t, sync, 1.0)
        beat = session.read()[0]
        self.assertAlmostEqual(sched.clock.cycle_at(t["v"]), beat / 4, places=3)
        session.bpm, session.start, session.t0 = 150.0, session.read()[0], t["v"]          # a peer speeds up
        self.advance(t, sync, 0.5)
        self.assertAlmostEqual(sched.clock.cps, 150 / 240, places=3)
        sync.close()

    def test_the_song_waits_for_the_next_bar_then_starts_at_cycle_zero(self):
        t, sched, session, sync = self.make(bpm=120.0, start=100.3)             # bar 25 began 0.3 beats ago
        self.assertTrue(sched.paused)
        self.advance(t, sync, 0.2)
        self.assertTrue(sched.paused)                                           # next bar is 3.7 beats away (1.85 s)
        self.advance(t, sync, 2.0)
        self.assertFalse(sched.paused)
        beat = session.read()[0]
        self.assertAlmostEqual(float(sched.position(t["v"])), beat / 4 - 26, places=2)          # bar 26 is song cycle 0
        sync.close()

    def test_a_tempo_set_here_is_shared_and_a_stopped_song_restarts_on_a_bar(self):
        t, sched, session, sync = self.make()
        self.advance(t, sync, 3.0)
        sched.set_cps(0.6)
        self.advance(t, sync, 0.05)
        self.assertEqual(session.sent[-1], 144.0)
        self.assertAlmostEqual(sched.clock.cps, 0.6, places=3)
        sched.pause()
        sched.resume()                                                           # waits for a bar
        self.assertTrue(sched.paused)
        self.advance(t, sync, 2.0)
        self.assertFalse(sched.paused)
        sync.close()
        self.assertTrue(session.closed)
        self.assertIsNone(sched.link)

    def test_a_drifting_clock_is_pulled_back_without_a_jump(self):
        t, sched, session, sync = self.make()
        self.advance(t, sync, 3.0)
        sched.clock.align(sched.clock.cycle_at(t["v"]) + 0.05, None)             # 0.05 cycles ahead
        before = sched.clock.cycle_at(t["v"])
        sync.poll()
        self.assertAlmostEqual(sched.clock.cycle_at(t["v"]), before, places=6)    # no jump
        self.advance(t, sync, 8.0)
        self.assertLess(abs(session.read()[0] / 4 - sched.clock.cycle_at(t["v"])), 0.002)
        sync.close()

    def test_without_the_package_the_error_says_what_to_install(self):
        import sys
        from unittest import mock
        from pytidal.linksync import LinkSession
        with mock.patch.dict(sys.modules, {"link": None}):
            with self.assertRaises(RuntimeError) as caught:
                LinkSession(120.0)
        self.assertIn("LinkPython-extern", str(caught.exception))


class TailDuckTests(unittest.TestCase):
    """``tailducked``: the reverb tail dips with the sidechain trigger, not just what goes into the reverb."""

    def tail_energy(self, tailducked):
        import numpy as np

        from pytidal.audio import Mixer

        mixer = Mixer(44100)
        note = {"s": "sine", "freq": 220, "room": 0.8, "size": 0.9, "ducked": 0, "legato": 1}
        if tailducked:
            note["tailducked"] = tailducked
        mixer.add(0, note, 0.3)                              # rings into its reverb, then stops
        mixer.add_trigger(int(0.6 * 44100), {"duck": 1.0, "duckrelease": 0.2})
        blocks = [mixer.process(512) for _ in range(int(0.8 * 44100) // 512)]
        out = np.concatenate(blocks)
        a, b = int(0.62 * 44100), int(0.70 * 44100)               # just after the trigger, while the tail still rings
        before = float(np.abs(out[int(0.50 * 44100):int(0.58 * 44100)]).mean())
        return before, float(np.abs(out[a:b]).mean())

    def test_the_tail_dips_after_the_trigger_only_when_asked(self):
        before_plain, after_plain = self.tail_energy(0)
        before_ducked, after_ducked = self.tail_energy(1.0)
        self.assertGreater(before_plain, 0.001)                    # there is a tail to measure
        self.assertAlmostEqual(before_ducked, before_plain, places=4)    # nothing changes before the trigger
        self.assertGreater(after_plain, 0.5 * before_plain)          # without it the tail rings on through the kick
        self.assertLess(after_ducked, 0.25 * after_plain)            # with it the tail is mostly gone

    def test_it_is_a_control(self):
        from pytidal import CONTROL_NAMES, s

        self.assertIn("tailducked", CONTROL_NAMES)
        self.assertEqual(s("bd").tailducked(0.5).query_arc(0, 1)[0].value["tailducked"], 0.5)
