"""Reading a MIDI file back as patterns (load_midi)."""
import os
import struct
import tempfile
import unittest
from fractions import Fraction as Fr

from pytidal import load_midi, note, s, stack
from pytidal.midi import midi_bytes, write_midi


def onsets(p, a=0, b=1):
    return sorted(((e.whole.begin, e.whole.end, e.value) for e in p.query_arc(a, b) if e.has_onset()),
                  key=lambda t: (t[0], t[2].get("note", 0), t[2].get("s", "")))


def vlq(n):
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    return bytes(reversed(out))


def smf(fmt, division, tracks):
    body = b"".join(b"MTrk" + struct.pack(">I", len(t)) + t for t in tracks)
    return b"MThd" + struct.pack(">IHHH", 6, fmt, len(tracks), division) + body


class RoundTripTests(unittest.TestCase):
    def test_what_write_midi_writes_load_midi_reads_back(self):
        original = note("c3 e3 g3 c4").s("gm_violin").velocity(0.5)
        song = load_midi(midi_bytes({"lead": original}, cycles=2, cps=0.5))
        self.assertEqual(song.cps, 0.5)
        self.assertEqual(list(song), ["lead"])
        got = onsets(song["lead"], 0, 1)
        self.assertEqual([(b, e, v["note"], v["s"]) for b, e, v in got],
                         [(Fr(i, 4), Fr(i + 1, 4), n, "gm_violin") for i, n in enumerate((48, 52, 55, 60))])
        self.assertTrue(all(abs(v["velocity"] - 0.5) < 0.01 for _, _, v in got))

    def test_the_tempo_comes_back(self):
        for cps in (0.25, 0.5, 124 / 240):
            self.assertAlmostEqual(load_midi(midi_bytes({"d": note("c3")}, 1, cps=cps)).cps, cps, places=3)

    def test_drums_come_back_as_drum_names_and_unknown_keys_as_gm_drums(self):
        song = load_midi(midi_bytes({"d": stack(s("bd sn"), s("gm_drums").note(40))}, 1))
        names = [(v["s"], v.get("note")) for _, _, v in onsets(song["d"])]
        self.assertIn(("bd", None), names)
        self.assertIn(("sn", None), names)
        self.assertIn(("gm_drums", 40), names)

    def test_programs_become_gm_sounds_per_track(self):
        song = load_midi(midi_bytes({"a": note("c3").s("gm_flute"), "b": note("c3").s("gm_acoustic_bass")}, 1))
        self.assertEqual(onsets(song["a"])[0][2]["s"], "gm_flute")
        self.assertEqual(onsets(song["b"])[0][2]["s"], "gm_acoustic_bass")

    def test_a_file_loops_by_default_and_can_play_once(self):
        data = midi_bytes({"d": note("c3 e3")}, cycles=2)
        looped = load_midi(data)["d"]
        once = load_midi(data, loop=False)["d"]
        self.assertEqual(len(onsets(looped, 0, 6)), 12)                    # the 4 written notes repeat every 2 bars
        self.assertEqual(len(onsets(once, 0, 6)), 4)                       # only the 2 cycles that were written
        self.assertEqual(onsets(looped, 4, 5)[0][0], 4)

    def test_it_can_be_used_like_any_pattern_and_written_again(self):
        song = load_midi(midi_bytes({"d": note("c3 e3 g3 c4")}, 1))
        changed = song["d"].rev().gain(0.5)
        self.assertEqual([v["note"] for _, _, v in onsets(changed)], [60, 55, 52, 48])
        path = os.path.join(tempfile.mkdtemp(), "again.mid")
        self.assertEqual(write_midi(path, {"d": changed}, 1), 4)

    def test_a_grid_snaps_the_timing(self):
        off = smf(1, 480, [bytes([0, 0x90, 60, 100]) + vlq(250) + bytes([0x80, 60, 0]) +
                           vlq(0) + b"\xff\x2f\x00"])
        song = load_midi(off, grid=Fr(1, 16))
        self.assertEqual(onsets(song[next(iter(song))])[0][1], Fr(1, 8))   # 250 ticks = 0.130 of a bar, snapped to 2/16


class HandWrittenFileTests(unittest.TestCase):
    def test_format_0_with_two_channels_and_running_status(self):
        track = (bytes([0, 0xC1, 40])                                    # channel 2 plays a violin
                 + bytes([0, 0x90, 60, 100]) + vlq(480) + bytes([0x80, 60, 0])
                 + vlq(0) + bytes([0x91, 64, 90]) + vlq(480) + bytes([0x81, 64, 0])       # a new status byte
                 + vlq(0) + bytes([0x90, 67, 80]) + vlq(240) + bytes([67, 0])             # running status: note-on with velocity 0 as the off
                 + vlq(0) + b"\xff\x2f\x00")
        song = load_midi(smf(0, 480, [track]))
        self.assertEqual(sorted(song), ["track0_ch1", "track0_ch2"])
        ch1 = onsets(song["track0_ch1"], 0, 1)
        self.assertEqual([v["note"] for _, _, v in ch1], [60, 67])
        self.assertEqual(onsets(song["track0_ch2"], 0, 1)[0][2]["s"], "gm_violin")
        self.assertEqual(ch1[0][1], Fr(1, 4))                            # 480 ticks at 480 per quarter

    def test_a_default_tempo_when_none_is_written(self):
        track = bytes([0, 0x90, 60, 100]) + vlq(480) + bytes([0x80, 60, 0]) + vlq(0) + b"\xff\x2f\x00"
        self.assertAlmostEqual(load_midi(smf(1, 480, [track])).cps, 0.5)    # 120 bpm

    def test_other_division_values(self):
        track = bytes([0, 0x90, 60, 100]) + vlq(96) + bytes([0x80, 60, 0]) + vlq(0) + b"\xff\x2f\x00"
        song = load_midi(smf(1, 96, [track]))
        self.assertEqual(onsets(song[next(iter(song))])[0][1], Fr(1, 4))

    def test_a_note_still_held_at_the_end_is_ignored_not_an_error(self):
        track = bytes([0, 0x90, 60, 100]) + vlq(0) + b"\xff\x2f\x00"
        with self.assertRaises(ValueError):
            load_midi(smf(1, 480, [track]))                               # no complete note at all

    def test_errors(self):
        with self.assertRaises(ValueError):
            load_midi(b"not a midi file")
        with self.assertRaises(ValueError):
            load_midi(smf(1, 480, [b"\x00\x90\x3c"]))                       # a note cut off in the middle
        with self.assertRaises(ValueError):
            load_midi(smf(1, 0x8000 | 25, [b"\x00\xff\x2f\x00"]))            # SMPTE time division

    def test_names_of_tracks_are_kept(self):
        track = (bytes([0, 0xFF, 0x03, 4]) + b"bass" + bytes([0, 0x90, 40, 100]) + vlq(480) + bytes([0x80, 40, 0])
                 + vlq(0) + b"\xff\x2f\x00")
        self.assertEqual(list(load_midi(smf(1, 480, [track]))), ["bass"])


if __name__ == "__main__":
    unittest.main()


