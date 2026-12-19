"""Mute and solo: the scheduler stops the notes, the mixer silences what is already queued or ringing."""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import numpy as np

from pytidal import Clock, ListSink, Scheduler, s, note
from pytidal.audio import Mixer
from pytidal.repl import build_namespace, main as cli_main

SR = 44100


class FakeTime:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class RecordingSink(ListSink):
    def __init__(self):
        super().__init__()
        self.silenced = []

    def set_silenced(self, names):
        self.silenced.append(set(names))


def make(sink=None):
    ft = FakeTime()
    sink = sink or ListSink()
    sched = Scheduler(sink, clock=Clock(1.0, now=ft), lookahead=0.1)
    sched.set("d1", s("bd*2"))
    sched.set("d2", s("hh*4"))
    sched.set("d3", s("cp"))
    return ft, sink, sched


def run(ft, sched, seconds=2.0):
    for _ in range(int(seconds / 0.05)):
        ft.t += 0.05
        sched.tick()


def played(sink, since=0):
    return sorted({e.channel for e in sink.events[since:]})


class SchedulerTests(unittest.TestCase):
    def test_mute_stops_a_track_and_unmute_brings_it_back(self):
        ft, sink, sched = make()
        run(ft, sched)
        self.assertEqual(played(sink), ["d1", "d2", "d3"])
        sched.mute("d2")
        mark = len(sink.events)
        run(ft, sched)
        self.assertEqual(played(sink, mark), ["d1", "d3"])
        sched.unmute("d2")
        mark = len(sink.events)
        run(ft, sched)
        self.assertEqual(played(sink, mark), ["d1", "d2", "d3"])

    def test_names_can_be_given_several_ways(self):
        ft, sink, sched = make()
        sched.mute(1)
        sched.mute(["d2"])
        self.assertEqual(sched.muted, {"d1", "d2"})
        sched.unmute()                                  # no names: everything back
        self.assertEqual(sched.muted, set())
        sched.mute("d1", 3)
        self.assertEqual(sched.muted, {"d1", "d3"})
        sched.unmute(3)
        self.assertEqual(sched.muted, {"d1"})

    def test_solo_plays_only_those_tracks_and_replaces_the_previous_solo(self):
        ft, sink, sched = make()
        sched.solo("d2")
        run(ft, sched)
        self.assertEqual(played(sink), ["d2"])
        sched.solo("d1", "d3")
        mark = len(sink.events)
        run(ft, sched)
        self.assertEqual(played(sink, mark), ["d1", "d3"])
        sched.unsolo()
        mark = len(sink.events)
        run(ft, sched)
        self.assertEqual(played(sink, mark), ["d1", "d2", "d3"])

    def test_a_soloed_track_that_is_also_muted_stays_silent(self):
        ft, sink, sched = make()
        sched.solo("d1", "d2")
        sched.mute("d2")
        run(ft, sched)
        self.assertEqual(played(sink), ["d1"])
        self.assertFalse(sched.audible("d2"))
        self.assertFalse(sched.audible("d3"))
        self.assertTrue(sched.audible("d1"))

    def test_state_survives_hush_and_a_replaced_pattern(self):
        ft, sink, sched = make()
        sched.mute("d1")
        sched.set("d1", s("sn*8"))                      # live-coding: the track is rewritten while muted
        run(ft, sched)
        self.assertNotIn("d1", played(sink))
        sched.hush()
        sched.set("d1", s("sn"))
        self.assertEqual(sched.muted, {"d1"})
        sched.unmute("d1")
        mark = len(sink.events)
        run(ft, sched)
        self.assertEqual(played(sink, mark), ["d1"])

    def test_the_sink_is_told_which_tracks_are_silent(self):
        sink = RecordingSink()
        ft, sink, sched = make(sink)
        sched.mute("d1")
        sched.solo("d2")
        sched.unsolo()
        sched.unmute()
        self.assertEqual(sink.silenced, [{"d1"}, {"d1", "d3"}, {"d1"}, set()])

    def test_tracks_table(self):
        ft, sink, sched = make()
        self.assertIn("playing", sched.tracks())
        sched.mute("d2")
        sched.solo("d1")
        text = sched.tracks()
        self.assertRegex(text, r"d1\s+solo")
        self.assertRegex(text, r"d2\s+muted")
        self.assertRegex(text, r"d3\s+silent")
        self.assertEqual(Scheduler(ListSink()).tracks(), "(no tracks)")

    def test_a_track_that_does_not_exist_yet_can_be_muted_in_advance(self):
        ft, sink, sched = make()
        sched.mute("d7")
        sched.set("d7", s("rim*4"))
        run(ft, sched)
        self.assertNotIn("d7", played(sink))
        empty = Scheduler(ListSink())
        empty.mute("d9")
        self.assertIn("no pattern yet", empty.tracks())


def tone_voice(freq_note, **extra):
    return {"s": "sine", "note": freq_note, "gain": 1.0, "legato": 1.0, "attack": 0.001, "release": 0.01,
            "decay": 0, "sustain": 1, **extra}


def run_mixer(m, seconds):
    return np.concatenate([m.process(512) for _ in range(int(seconds * SR / 512))])


def band(x, lo, hi):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    f = np.fft.rfftfreq(len(x), 1 / SR)
    return float(spec[(f >= lo) & (f <= hi)].sum())


class MixerTests(unittest.TestCase):
    def setUp(self):
        self.m = Mixer(master=1.0, limit=False)
        self.m.add(0, tone_voice(69), 5.0, track="A")        # 440 Hz
        self.m.add(0, tone_voice(81), 5.0, track="B")        # 880 Hz
        self.before = run_mixer(self.m, 0.5)

    def test_voices_remember_their_track(self):
        self.assertEqual([v[7] for v in self.m.voices], ["A", "B"])

    def test_a_silenced_track_goes_quiet_at_once_and_the_other_is_untouched(self):
        a0, b0 = band(self.before[-8192:, 0], 400, 480), band(self.before[-8192:, 0], 840, 920)
        self.m.set_silenced({"A"})
        after = run_mixer(self.m, 0.5)
        tail = after[-8192:, 0]
        self.assertLess(band(tail, 400, 480), 0.01 * a0)
        self.assertAlmostEqual(band(tail, 840, 920) / b0, 1.0, delta=0.05)

    def test_the_fade_is_smooth_so_there_is_no_click(self):
        self.m.set_silenced({"A", "B"})
        out = self.m.process(512)[:, 0]
        steps = np.abs(np.diff(out))
        hard_cut = float(np.abs(self.before[-512:, 0]).max())    # what an instant cut could jump by
        self.assertGreater(hard_cut, 0.3)
        self.assertLess(float(steps.max()), 0.3 * hard_cut)
        self.assertLess(float(np.abs(out[-32:]).max()), 0.05) # and it is silent by the end of the block
        self.assertEqual(float(np.abs(self.m.process(512)).max()), 0.0)

    def test_unmuting_fades_back_in_and_clears_the_bookkeeping(self):
        self.m.set_silenced({"A"})
        run_mixer(self.m, 0.1)
        self.assertIn("A", self.m._track_gain)
        self.m.set_silenced(set())
        after = run_mixer(self.m, 0.3)
        self.assertGreater(band(after[-8192:, 0], 400, 480), 0.5 * band(self.before[-8192:, 0], 400, 480))
        self.assertEqual(self.m._track_gain, {})

    def test_what_a_muted_track_sends_to_the_reverb_stops_too(self):
        def run_case(silence):
            m = Mixer(master=1.0)
            m.add(0, tone_voice(60, room=1.0, size=1.0), 6.0, track="A")
            run_mixer(m, 0.5)
            if silence:
                m.set_silenced({"A"})
            out = run_mixer(m, 3.0)
            return float(np.sum(out[-SR:, 0] ** 2))

        self.assertLess(run_case(True), 0.2 * run_case(False))

    def test_sidechain_triggers_of_a_muted_track_stop_ducking(self):
        def run_case(silence_ghost):
            m = Mixer(master=1.0)
            m.add(0, tone_voice(69, ducked=1), 3.0, track="pad")
            m.add(int(0.5 * SR), {"s": "bd", "gain": 0, "duck": 0.9, "duckrelease": 0.3}, 0.1, track="ghost")
            if silence_ghost:
                m.set_silenced({"ghost"})
            out = run_mixer(m, 1.0)[:, 0]
            steady = np.sqrt(np.mean(out[int(0.3 * SR): int(0.45 * SR)] ** 2))
            dip = np.sqrt(np.mean(out[int(0.505 * SR): int(0.52 * SR)] ** 2))
            return dip / steady

        self.assertLess(run_case(False), 0.35)        # the ghost kick makes the pad pump
        self.assertGreater(run_case(True), 0.9)       # muted ghost: no pumping

    def test_add_async_records_the_track(self):
        m = Mixer()
        m.add_async(0, tone_voice(60), 0.2, track="x")
        for _ in range(200):
            if m.voices:
                break
            import time
            time.sleep(0.01)
        self.assertEqual(m.voices[0][7], "x")
        m.close()

    def test_voices_without_a_track_are_never_silenced(self):
        m = Mixer(master=1.0)
        m.add(0, tone_voice(69), 2.0)                  # no track
        m.set_silenced({"anything"})
        out = run_mixer(m, 0.3)
        self.assertGreater(float(np.abs(out[-4096:]).max()), 0.05)


class NamespaceAndCommandLineTests(unittest.TestCase):
    def test_the_repl_has_the_commands(self):
        sched = Scheduler(ListSink())
        ns = build_namespace(sched)
        ns["d1"](s("bd"))
        ns["mute"]("d1")
        self.assertEqual(sched.muted, {"d1"})
        buf = io.StringIO()
        with redirect_stdout(buf):
            ns["tracks"]()
        self.assertIn("muted", buf.getvalue())
        ns["unmute"]()
        ns["solo"]("d1")
        self.assertEqual(sched.soloed, {"d1"})
        ns["unsolo"]()
        self.assertEqual(sched.soloed, set())

    def song(self, extra=""):
        d = tempfile.mkdtemp()
        song = os.path.join(d, "song.py")
        Path(song).write_text('setcps(1)\nd1(note("c3").s("sine").gain(1).attack(.001).release(.01))\n'
                              'd2(note("c7").s("sine").gain(1).attack(.001).release(.01))\n' + extra)
        return d, song

    @staticmethod
    def loud_bands(path):
        import wave
        with wave.open(path) as w:
            x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").reshape(-1, 2)[:, 0].astype(float)
        spec = np.abs(np.fft.rfft(x))
        f = np.fft.rfftfreq(len(x), 1 / w.getframerate())
        return spec[(f > 100) & (f < 200)].sum(), spec[(f > 1900) & (f < 2300)].sum()

    def test_render_with_mute_and_solo(self):
        d, song = self.song()
        both, no_high, only_high = (os.path.join(d, n) for n in ("both.wav", "no_high.wav", "only_high.wav"))
        self.assertEqual(cli_main([song, "--render", both, "--cycles", "2"]), 0)
        self.assertEqual(cli_main([song, "--render", no_high, "--cycles", "2", "--mute", "d2"]), 0)
        self.assertEqual(cli_main([song, "--render", only_high, "--cycles", "2", "--solo", "d2"]), 0)
        low, high = self.loud_bands(both)
        self.assertGreater(low, 0)
        self.assertGreater(high, 0)
        low2, high2 = self.loud_bands(no_high)
        self.assertGreater(low2, 0.5 * low)
        self.assertLess(high2, 0.02 * high)
        low3, high3 = self.loud_bands(only_high)
        self.assertLess(low3, 0.02 * low)
        self.assertGreater(high3, 0.5 * high)

    def test_mute_lines_in_the_song_file_are_honoured_by_stems(self):
        d, song = self.song('mute("d2")\n')
        out = os.path.join(d, "stems")
        self.assertEqual(cli_main([song, "--stems", out, "--cycles", "1"]), 0)
        self.assertEqual(os.listdir(out), ["d1.wav"])

    def test_muting_everything_is_an_error_not_a_silent_file(self):
        d, song = self.song()
        with self.assertRaises(SystemExit) as ctx:
            cli_main([song, "--render", os.path.join(d, "x.wav"), "--cycles", "1", "--mute", "d1,d2"])
        self.assertIn("muted", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
