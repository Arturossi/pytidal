"""MIDI file export, live MIDI output (with a fake port), and played-in notes as patterns."""
import contextlib
import io
import os
import sys
import tempfile
import time
import unittest
from fractions import Fraction as Fr

from pytidal import note, s, stack
from pytidal.midi import (MidiSink, drum_key, midi_bytes, notes_to_pattern, output_names, program_for, read_midi,
                          velocity_for, write_midi)
from pytidal.repl import main as cli_main
from pytidal.scheduler import SchedEvent


def parse(data):
    header, tracks = read_midi(data)
    return header, {name: events for name, events in tracks}


def notes_of(events):
    return [(t, ch, a, b) for t, kind, ch, a, b in events if kind == "on"]


class FileTests(unittest.TestCase):
    def test_header_tempo_and_one_track_per_pattern(self):
        data = midi_bytes({"d1": note("c3 e3"), "d2": s("bd")}, cycles=1, cps=0.5)
        (fmt, count, division), tracks = parse(data)
        self.assertEqual((fmt, count, division), (1, 3, 480))
        self.assertEqual(sorted(tracks), ["", "d1", "d2"])                                  # the tempo track has no name
        tempo = [e for e in tracks[""] if e[1] == "tempo"][0]
        self.assertEqual(tempo[3], 500000)                                                  # 120 bpm
        self.assertEqual([e[3] for e in parse(midi_bytes({"d": note("c3")}, 1, cps=0.25))[1][""] if e[1] == "tempo"], [1000000])

    def test_notes_are_in_the_right_place_with_the_right_key_and_length(self):
        _, tracks = parse(midi_bytes({"d1": note("c3 e3 g3 c4")}, cycles=1))
        on = notes_of(tracks["d1"])
        self.assertEqual([(t, a) for t, _, a, _ in on], [(0, 48), (480, 52), (960, 55), (1440, 60)])
        off = [(t, a) for t, kind, _, a, _ in tracks["d1"] if kind == "off"]
        self.assertEqual(off, [(480, 48), (960, 52), (1440, 55), (1920, 60)])               # each lasts a quarter

    def test_velocity_gain_pan_and_legato(self):
        _, tracks = parse(midi_bytes({"d1": note("c3").velocity(0.5).gain(0.5).legato(0.5).pan(1)}, 1))
        on = notes_of(tracks["d1"])[0]
        self.assertEqual(on[3], round(127 * 0.5 * 0.5))
        self.assertIn((0, "cc", 0, 10, 127), tracks["d1"])
        off = [t for t, kind, *_ in tracks["d1"] if kind == "off"][0]
        self.assertEqual(off, 960)                                                          # half of a whole-bar note

    def test_drums_go_on_channel_10_with_gm_keys(self):
        _, tracks = parse(midi_bytes({"d1": s("bd sn hh oh")}, 1))
        on = notes_of(tracks["d1"])
        self.assertEqual([a for _, _, a, _ in on], [36, 38, 42, 46])
        self.assertTrue(all(ch == 9 for _, ch, _, _ in on))
        self.assertFalse([e for e in tracks["d1"] if e[1] == "program"])                  # drums have no program change
        self.assertEqual(drum_key({"s": "gm_drums", "note": 40}), 40)
        self.assertEqual(drum_key({"s": "kick"}), 36)
        self.assertIsNone(drum_key({"s": "saw"}))

    def test_instruments_get_programs_and_their_own_channels(self):
        data = midi_bytes({"d1": note("c3").s("gm_violin"), "d2": note("c2").s("gm_acoustic_bass"),
                           "d3": note("c3").s("saw")}, 1)
        _, tracks = parse(data)
        programs = {n: [(ch, a) for _, kind, ch, a, _ in ev if kind == "program"] for n, ev in tracks.items()}
        self.assertEqual(programs["d1"], [(0, 40)])
        self.assertEqual(programs["d2"], [(1, 32)])
        self.assertEqual(programs["d3"], [(2, 81)])
        self.assertEqual(program_for({"s": "sine", "program": 5}), 5)
        self.assertEqual(program_for({"s": "gm_flute"}), 73)

    def test_chords_notes_stack_and_loud_gains_are_capped(self):
        _, tracks = parse(midi_bytes({"d1": note("c3,e3,g3").gain(3)}, 1))
        on = notes_of(tracks["d1"])
        self.assertEqual(sorted(a for _, _, a, _ in on), [48, 52, 55])
        self.assertTrue(all(v == 127 for *_, v in on))
        self.assertEqual(velocity_for({}), round(127 * 0.8))
        self.assertEqual(velocity_for({"gain": 0}), 1)

    def test_a_note_off_comes_before_a_note_on_on_the_same_tick(self):
        _, tracks = parse(midi_bytes({"d1": note("c3 c3")}, 1))
        order = [(t, kind) for t, kind, *_ in tracks["d1"] if kind in ("on", "off") and t == 960]
        self.assertEqual(order, [(960, "off"), (960, "on")])

    def test_only_the_asked_cycles_are_written_and_begin_moves_the_start(self):
        pat = note("<c3 e3 g3>")
        _, tracks = parse(midi_bytes({"d1": pat}, cycles=2, begin=1))
        self.assertEqual([(t, a) for t, _, a, _ in notes_of(tracks["d1"])], [(0, 52), (1920, 55)])

    def test_write_midi_returns_the_note_count_and_errors_are_clear(self):
        path = os.path.join(tempfile.mkdtemp(), "x.mid")
        self.assertEqual(write_midi(path, {"d1": stack(note("c3 e3"), s("bd"))}, 1), 3)
        self.assertEqual(open(path, "rb").read()[:4], b"MThd")
        with self.assertRaises(ValueError):
            midi_bytes({}, 1)
        with self.assertRaises(ValueError):
            midi_bytes({"d1": note("c3")}, 1, cps=1e-9)

    def test_many_tracks_still_get_valid_channels(self):
        tracks = {f"d{i}": note("c3").s("gm_flute").program(i) for i in range(1, 25)}
        _, parsed = parse(midi_bytes(tracks, 1))
        channels = {ch for ev in parsed.values() for _, kind, ch, *_ in ev if kind == "on"}
        self.assertTrue(channels <= set(range(16)) - {9})

    def test_the_command_line_writes_a_file(self):
        d = tempfile.mkdtemp()
        song = os.path.join(d, "song.py")
        with open(song, "w") as fh:
            fh.write('d1(note("c3 e3 g3 c4"))\nd2(s("bd*2"))\n')
        out = os.path.join(d, "song.mid")
        with contextlib.redirect_stdout(io.StringIO()) as text:
            self.assertEqual(cli_main([song, "--midi", out, "--cycles", "2"]), 0)
        self.assertIn("2 tracks", text.getvalue())
        (_, count, _), tracks = parse(open(out, "rb").read())
        self.assertEqual(count, 3)
        self.assertEqual(len(notes_of(tracks["d1"])), 8)


class FakePort:
    def __init__(self):
        self.sent = []
        self.closed = False

    def write(self, data):
        self.sent.append(bytes(data))

    def close(self):
        self.closed = True


class SinkTests(unittest.TestCase):
    def make(self):
        clock = {"t": 1000.0}
        port = FakePort()
        sink = MidiSink(output=port, now=lambda: clock["t"])
        return clock, port, sink

    def ev(self, t, value, name="d1", dur=0.5):
        return SchedEvent(t, 0.0, dur, 0.5, value, name)

    def wait_for(self, port, count, timeout=2.0):
        end = time.time() + timeout
        while len(port.sent) < count and time.time() < end:
            time.sleep(0.005)

    def test_a_note_is_sent_on_time_and_released_after_its_length(self):
        clock, port, sink = self.make()
        sink.handle(self.ev(1000.2, {"note": 60, "s": "gm_violin"}, dur=0.5))
        time.sleep(0.05)
        self.assertEqual(port.sent, [])                                  # not due yet
        clock["t"] = 1000.3
        self.wait_for(port, 3)
        self.assertEqual(port.sent[0], bytes([0xC0, 40]))                # program change first
        self.assertIn(bytes([0x90, 60, round(127 * 0.8)]), port.sent)
        self.assertNotIn(bytes([0x80, 60, 0]), port.sent)
        clock["t"] = 1000.8
        self.wait_for(port, 5)
        self.assertIn(bytes([0x80, 60, 0]), port.sent)
        sink.close()
        self.assertTrue(port.closed)

    def test_drums_use_channel_10_and_no_program_change(self):
        clock, port, sink = self.make()
        sink.handle(self.ev(1000.0, {"s": "sn"}))
        self.wait_for(port, 2)
        self.assertIn(bytes([0x99, 38, round(127 * 0.8)]), port.sent)
        self.assertFalse([m for m in port.sent if m[0] & 0xF0 == 0xC0])
        sink.close()

    def test_the_program_is_only_sent_when_it_changes(self):
        clock, port, sink = self.make()
        for t in (1000.0, 1000.1):
            sink.handle(self.ev(t, {"note": 60, "s": "gm_flute"}))
        self.wait_for(port, 7)
        self.assertEqual(len([m for m in port.sent if m[0] & 0xF0 == 0xC0]), 1)
        sink.close()

    def test_hush_clears_the_queue_and_turns_notes_off(self):
        clock, port, sink = self.make()
        sink.handle(self.ev(1005.0, {"note": 60}))
        sink.hush()
        self.assertEqual(len([m for m in port.sent if m[1] == 123]), 16)   # all-notes-off on every channel
        clock["t"] = 1010.0
        time.sleep(0.05)
        self.assertNotIn(bytes([0x90, 60, 102]), port.sent)
        sink.close()

    def test_a_failing_port_does_not_stop_the_sink(self):
        clock, port, sink = self.make()

        def boom(data):
            raise OSError("device unplugged")

        port.write = boom
        sink.handle(self.ev(1000.0, {"note": 60}))
        time.sleep(0.05)
        self.assertTrue(sink._thread.is_alive())
        sink.close()


class RecordingTests(unittest.TestCase):
    NOTES = [(0.0, 0.5, 60, 100), (1.0, 0.5, 64, 50), (2.1, 0.3, 67, 127), (9.0, 0.5, 72, 100)]

    def test_played_notes_become_a_looping_pattern(self):
        p = notes_to_pattern(self.NOTES, cycles=1, cps=0.5)           # 2 s per cycle: starts at cycle 0, 0.5, 1.05
        first = sorted((e.whole.begin, e.value["note"]) for e in p.query_arc(0, 1) if e.has_onset())
        self.assertEqual(first, [(0, 60), (Fr(1, 2), 64)])             # the note at 2.1 s is past the first cycle
        again = sorted((e.whole.begin, e.value["note"]) for e in p.query_arc(3, 4) if e.has_onset())
        self.assertEqual([n for _, n in again], [60, 64])
        self.assertEqual(again[0][0], 3)                              # the same phrase, three cycles later

    def test_velocity_becomes_0_to_1_and_a_grid_snaps_the_timing(self):
        p = notes_to_pattern([(0.04, 0.4, 60, 127), (0.52, 0.4, 62, 64)], cycles=1, cps=0.5, grid=Fr(1, 8))
        events = sorted(p.query_arc(0, 1), key=lambda e: e.whole.begin)
        self.assertEqual([e.whole.begin for e in events], [0, Fr(1, 4)])
        self.assertEqual(events[0].value["velocity"], 1.0)
        self.assertAlmostEqual(events[1].value["velocity"], 0.504, places=2)

    def test_queries_split_anywhere_give_the_same_notes(self):
        p = notes_to_pattern(self.NOTES, cycles=4, cps=0.5)
        whole = sorted((e.whole.begin, e.value["note"]) for e in p.query_arc(0, 8) if e.has_onset())
        pieces = sorted((e.whole.begin, e.value["note"]) for a in range(16)
                        for e in p.query_arc(Fr(a, 2), Fr(a + 1, 2)) if e.has_onset())
        self.assertEqual(pieces, whole)

    def test_it_can_be_used_like_any_pattern(self):
        p = notes_to_pattern(self.NOTES, cycles=1, cps=0.5).s("gm_piano").gain(0.5)
        self.assertEqual(p.query_arc(0, 1)[0].value["s"], "gm_piano")
        _, tracks = parse(midi_bytes({"take": p}, 1))
        self.assertEqual([a for _, _, a, _ in notes_of(tracks["take"])], [60, 64])


class DeviceTests(unittest.TestCase):
    def test_listing_outputs_never_raises(self):
        self.assertIsInstance(output_names(), list)

    @unittest.skipUnless(sys.platform == "win32", "winmm is a Windows API")
    def test_winmm_lists_devices_by_name(self):
        from pytidal.midi import _WinMM

        names = _WinMM.list()
        self.assertTrue(all(isinstance(n, str) for n in names))


class NotesToMiniTests(unittest.TestCase):
    def mini_of(self, notes, **kw):
        from pytidal.midi import notes_to_mini

        return notes_to_mini(notes, **kw)

    def test_a_played_phrase_becomes_code_that_plays_the_same_rhythm(self):
        from pytidal import mini

        played = [(0.0, 0.2, 48, 90), (0.5, 0.2, 52, 90), (1.0, 0.5, 55, 90), (1.0, 0.5, 60, 90)]
        r = self.mini_of(played, cycles=2, cps=1.0, steps=8)
        self.assertEqual(r["code"], 'note("c3@2 ~@2 e3@2 ~@2 [g3,c4]@4 ~@4").slow(2)')
        self.assertEqual((r["notes"], r["steps"]), (4, 16))
        events = sorted((float(e.whole.begin), float(e.whole.end), e.value) for e in mini(r["mini"]).first_cycle())
        self.assertEqual([(a, v) for a, _, v in events], [(0.0, "c3"), (0.25, "e3"), (0.5, "c4"), (0.5, "g3")])   # the string's own cycle
        self.assertEqual(max(b for _, b, _ in events), 0.75)                                                     # the chord lasts four steps of 16

    def test_notes_are_snapped_and_a_note_lasts_until_the_next_one(self):
        r = self.mini_of([(0.02, 0.9, 60, 80), (0.52, 0.1, 62, 80)], cycles=1, cps=1.0, steps=4)
        self.assertEqual(r["mini"], "c4@2 d4 ~")                       # held to the next note; a short note is one step; silence after

    def test_nothing_played_is_a_rest_and_late_notes_are_left_out(self):
        self.assertEqual(self.mini_of([], cycles=1)["code"], 'note("~@16")')
        self.assertEqual(self.mini_of([], cycles=1)["notes"], 0)
        late = self.mini_of([(0.0, 0.1, 60, 80), (5.0, 0.1, 62, 80)], cycles=1, cps=1.0, steps=4)
        self.assertEqual((late["mini"], late["notes"]), ("c4 ~@3", 1))

    def test_several_cycles_are_slowed_to_fit_and_the_string_always_adds_up(self):
        for cycles in (1, 2, 3.5):
            r = self.mini_of([(0.0, 0.3, 60, 80), (0.9, 0.2, 64, 80), (2.5, 1.0, 67, 80)], cycles=cycles, cps=1.0, steps=8)
            weight = 0
            for token in r["mini"].split():
                weight += int(token.split("@")[1]) if "@" in token else 1
            self.assertEqual(weight, r["steps"], r["mini"])                                      # no steps lost or invented
        self.assertTrue(self.mini_of([], cycles=1)["code"].endswith('")'))                       # one cycle: no .slow
        self.assertTrue(self.mini_of([], cycles=2)["code"].endswith(".slow(2)"))


class FakeKeyboard:
    """A stand-in for the mido package: a keyboard that plays a script of (seconds after opening, kind, key, velocity)."""

    def __init__(self, names, script):
        import types

        self.names, self.script = names, script
        self.module = types.ModuleType("mido")
        self.module.get_input_names = lambda: list(names)
        self.opened = []
        self.module.open_input = self.open_input

    def open_input(self, name):
        self.opened.append(name)
        keyboard = self

        class Port:
            def __enter__(self):
                import time

                self.t0, self.todo = time.perf_counter(), sorted(keyboard.script)
                return self

            def __exit__(self, *exc):
                return False

            def iter_pending(self):
                import time
                from types import SimpleNamespace

                now, due = time.perf_counter() - self.t0, []
                while self.todo and self.todo[0][0] <= now:
                    _, kind, key, velocity = self.todo.pop(0)
                    due.append(SimpleNamespace(type=kind, note=key, velocity=velocity))
                return due

        return Port()


class RecordNotesTests(unittest.TestCase):
    def setUp(self):
        self.saved = sys.modules.get("mido", "absent")

    def tearDown(self):
        if self.saved == "absent":
            sys.modules.pop("mido", None)
        else:
            sys.modules["mido"] = self.saved

    def test_what_is_played_comes_back_as_timed_notes_and_a_held_key_ends_with_the_take(self):
        from pytidal.midi import record_notes

        keyboard = FakeKeyboard(["Fake Piano"], [(0.02, "note_on", 60, 90), (0.12, "note_off", 60, 0),
                                                 (0.17, "note_on", 64, 80), (0.20, "note_on", 67, 0)])      # note_on with velocity 0 ends a note
        sys.modules["mido"] = keyboard.module
        notes = record_notes(seconds=0.4)
        self.assertEqual([n[2:] for n in notes], [(60, 90), (64, 80)])
        self.assertAlmostEqual(notes[0][0], 0.02, delta=0.06)
        self.assertAlmostEqual(notes[0][1], 0.10, delta=0.06)                           # played for a tenth of a second
        self.assertGreater(notes[1][1], 0.15)                                           # key 64 was still held: it lasts to the end
        self.assertEqual(keyboard.opened, ["Fake Piano"])

    def test_the_input_can_be_chosen_by_part_of_its_name(self):
        from pytidal.midi import record_notes

        keyboard = FakeKeyboard(["Synth A", "Keystation 49", "Synth B"], [])
        sys.modules["mido"] = keyboard.module
        record_notes(port="station", seconds=0.01)
        record_notes(seconds=0.01)
        self.assertEqual(keyboard.opened, ["Keystation 49", "Synth A"])                 # a match, else the first

    def test_a_missing_package_or_keyboard_raises_a_clear_error(self):
        from pytidal.midi import input_names, record_notes

        sys.modules["mido"] = None                                                      # makes "import mido" fail
        for call in (input_names, lambda: record_notes(seconds=0.01)):
            with self.assertRaises(RuntimeError) as cm:
                call()
            self.assertIn("mido package", str(cm.exception))
        sys.modules["mido"] = FakeKeyboard([], []).module
        with self.assertRaises(RuntimeError) as cm:
            input_names()
        self.assertIn("no MIDI input", str(cm.exception))
        sys.modules["mido"] = FakeKeyboard(["Pad"], []).module
        self.assertEqual(input_names(), ["Pad"])


if __name__ == "__main__":
    unittest.main()

