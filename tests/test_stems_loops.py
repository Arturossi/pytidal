"""Stems (one file per track), seamless loops and reproducible renders."""
import os
import struct
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from pytidal import note, pure, s, stack
from pytidal.audio import Mixer, iter_tracks, render, render_tracks, write_wav
from pytidal.repl import main as cli_main

SR = 44100


def rms(x):
    return float(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)))


def song_tracks():
    return {
        "d1": s("bd*2 sn").gain(1).room(0.4),
        "d2": note("<c3 g3>").s("sine").gain(0.5).attack(0.01).release(0.2).room(0.6).delay(0.3),
        "d3": s("hh*8").gain(0.3),
    }


class ReproducibleTests(unittest.TestCase):
    def test_two_renders_are_bit_identical_even_with_random_drums(self):
        p = stack(s("sn*4 hh*8 cp"), note("c3").s("gm_violin").attack(0.1), s("white*4").gain(0.3))
        a, b = render(p, 2, 1.0), render(p, 2, 1.0)
        self.assertTrue(np.array_equal(a, b))

    def test_same_drum_at_different_times_still_differs(self):
        a = render(s("~ sn"), 1, 1.0, tail=0.2)[int(0.5 * SR): int(0.6 * SR)]
        b = render(s("sn ~"), 1, 1.0, tail=0.2)[:int(0.1 * SR)]
        self.assertFalse(np.array_equal(a, b))


class StemTests(unittest.TestCase):
    def test_each_track_gets_its_own_stem(self):
        stems = render_tracks(song_tracks(), 2, 1.0)
        self.assertEqual(list(stems), ["d1", "d2", "d3"])
        lengths = {len(v) for v in stems.values()}
        self.assertEqual(len(lengths), 1)                       # all the same length
        # d3 is only hi-hats: almost no energy in the low band that d1's kick fills
        low = lambda a: float(np.abs(np.fft.rfft(a[:, 0]))[: len(a) // 400].sum())
        self.assertGreater(low(stems["d1"]), 5 * low(stems["d3"]))

    def test_stems_add_up_to_the_full_mix(self):
        tracks = song_tracks()
        stems = render_tracks(tracks, 2, 1.0)
        full = render(stack(*tracks.values()), 2, 1.0, limit=False)
        self.assertEqual(stems["d1"].shape, full.shape)
        total = sum(stems.values())
        self.assertLess(float(np.abs(total - full).max()), 1e-4 * max(1.0, float(np.abs(full).max())))

    def test_ducking_from_a_silent_ghost_track_shapes_the_other_stems(self):
        tracks = {
            "d1": s("bd*4").gain(0).duck(0.9).duckrelease(0.2),                         # silent trigger
            "d2": note("a3").s("sine").gain(1).legato(1).attack(0.001).release(0.01).ducked(1),
        }
        stems = render_tracks(tracks, 2, 1.0, tail=0.1)
        self.assertEqual(float(np.abs(stems["d1"]).max()), 0.0)                         # the ghost makes no sound
        audio = stems["d2"][:, 0]
        after = np.mean([rms(audio[int((k * 0.25 + 0.006) * SR): int((k * 0.25 + 0.016) * SR)]) for k in range(1, 7)])
        between = np.mean([rms(audio[int((k * 0.25 + 0.2) * SR): int((k * 0.25 + 0.24) * SR)]) for k in range(1, 7)])
        self.assertLess(after, 0.35 * between)
        # and the stem still adds up with the full mix
        full = render(stack(*tracks.values()), 2, 1.0, tail=0.1, limit=False)
        self.assertLess(float(np.abs(sum(stems.values()) - full).max()), 1e-4)

    def test_a_stem_only_contains_its_own_reverb(self):
        tracks = {"dry": s("bd").gain(1), "wet": s("sn").gain(1).room(1.0).size(1.0)}
        stems = render_tracks(tracks, 1, 1.0, tail=3.0)
        late = slice(int(2.0 * SR), int(2.5 * SR))
        self.assertLess(float(np.abs(stems["dry"][late]).max()), 1e-6)
        self.assertGreater(float(np.abs(stems["wet"][late]).max()), 1e-4)

    def test_iter_tracks_yields_one_at_a_time_and_stems_are_unlimited(self):
        gen = iter_tracks({"a": s("bd*8").gain(1)}, 1, 1.0, master=20.0)
        name, audio = next(gen)
        self.assertEqual(name, "a")
        self.assertGreater(float(np.abs(audio).max()), 1.0)     # no soft limiter on stems
        limited = render(s("bd*8").gain(1), 1, 1.0, master=20.0)
        self.assertLessEqual(float(np.abs(limited).max()), 1.0)


class LoopTests(unittest.TestCase):
    def test_loop_has_exactly_the_requested_length(self):
        audio = render(s("bd sn").room(0.5), 3, 0.5, loop=True)
        self.assertEqual(len(audio), int(round(3 / 0.5 * SR)))

    def test_tail_from_the_end_rings_over_the_start(self):
        p = s("~ ~ ~ sn").room(0.9).size(0.8).delay(0.5)
        plain = render(p, 1, 1.0, tail=0.1)
        looped = render(p, 1, 1.0, loop=True)
        start = slice(0, int(0.6 * SR))
        self.assertLess(float(np.abs(plain[start]).max()), 1e-6)       # nothing before the first hit
        self.assertGreater(float(np.abs(looped[start]).max()), 1e-3)   # the previous lap's tail

    def test_a_loop_tiled_twice_equals_the_double_length_loop(self):
        # tonal notes only: every drum hit gets its own noise (seeded by when it plays), so two laps of a
        # noisy drum would legitimately differ from one lap played twice
        p = note("c3 ~ g3 e3").s("sine").gain(1).decay(0.2).sustain(0).room(0.7).size(0.6).delay(0.4).delaytime(0.3)
        one = render(p, 1, 1.0, loop=True, limit=False)
        two = render(p, 2, 1.0, loop=True, limit=False)
        tiled = np.concatenate([one, one])
        self.assertEqual(tiled.shape, two.shape)
        self.assertLess(float(np.abs(tiled - two).max()), 2e-3)

    def test_the_join_is_smooth(self):
        p = s("bd ~ sn hh").room(0.7)
        loop = render(p, 1, 1.0, loop=True)
        doubled = np.concatenate([loop, loop])
        join = float(np.abs(doubled[len(loop) - 1] - doubled[len(loop)]).max())
        typical = float(np.abs(np.diff(loop, axis=0)).max())
        self.assertLessEqual(join, typical)

    def test_long_notes_that_cross_the_end_wrap_round(self):
        p = note("c3").s("sine").gain(1).attack(0.01).release(1.0).slow(1).late(0.75)   # starts at 0.75 of the loop
        looped = render(p, 1, 1.0, loop=True, limit=False)[:, 0]
        self.assertGreater(rms(looped[: int(0.2 * SR)]), 0.01)     # the note's release rings into the next lap

    def test_stems_can_be_looped_too(self):
        stems = render_tracks(song_tracks(), 2, 1.0, loop=True)
        for audio in stems.values():
            self.assertEqual(len(audio), 2 * SR)
        full = render(stack(*song_tracks().values()), 2, 1.0, loop=True, limit=False)
        self.assertLess(float(np.abs(sum(stems.values()) - full).max()), 1e-3)

    def test_lap_count_is_capped_for_very_short_loops_with_long_tails(self):
        audio = render(s("bd").room(1.0).size(1.0), 0.25, 1.0, loop=True)    # 0.25 s loop, ~6 s tail
        self.assertEqual(len(audio), int(0.25 * SR))
        self.assertTrue(np.isfinite(audio).all())


class WavWriterTests(unittest.TestCase):
    def test_float_wav_roundtrip_and_header(self):
        audio = np.random.default_rng(3).uniform(-1.5, 1.5, (1000, 2)).astype(np.float32)   # beyond +-1 is kept
        path = os.path.join(tempfile.mkdtemp(), "f.wav")
        write_wav(path, audio, bits=32)
        raw = Path(path).read_bytes()
        self.assertEqual(raw[:4], b"RIFF")
        self.assertEqual(raw[8:12], b"WAVE")
        self.assertEqual(struct.unpack("<H", raw[20:22])[0], 3)               # IEEE float
        self.assertEqual(struct.unpack("<HIIHH", raw[22:36]), (2, SR, SR * 8, 8, 32))
        self.assertEqual(struct.unpack("<I", raw[4:8])[0], len(raw) - 8)
        i = raw.index(b"data")
        size = struct.unpack("<I", raw[i + 4: i + 8])[0]
        data = np.frombuffer(raw[i + 8: i + 8 + size], dtype="<f4").reshape(-1, 2)
        self.assertTrue(np.array_equal(data, audio))

    def test_16_bit_wav_clips_instead_of_wrapping(self):
        path = os.path.join(tempfile.mkdtemp(), "i.wav")
        write_wav(path, np.array([[2.0, -2.0], [0.5, -0.5]], dtype=np.float32))
        with wave.open(path) as w:
            pcm = np.frombuffer(w.readframes(2), dtype="<i2").reshape(-1, 2)
        self.assertEqual(pcm.tolist(), [[32767, -32767], [16383, -16383]])


class CommandLineTests(unittest.TestCase):
    def make_song(self, extra=""):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "song.py")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write('setcps(1)\nd1(s("bd sn"))\nd2(note("c3").s("sine").room(.5))\nd10(s("hh*4"))\n' + extra)
        return d, path

    def test_stems_option_writes_one_file_per_track(self):
        d, song = self.make_song()
        out = os.path.join(d, "stems")
        self.assertEqual(cli_main([song, "--stems", out, "--cycles", "2"]), 0)
        self.assertEqual(sorted(os.listdir(out)), ["d1.wav", "d10.wav", "d2.wav"])
        with wave.open(os.path.join(out, "d1.wav")) as w:
            self.assertEqual((w.getnchannels(), w.getframerate()), (2, SR))

    def test_loop_and_float_options(self):
        d, song = self.make_song()
        out = os.path.join(d, "stems")
        mix = os.path.join(d, "mix.wav")
        self.assertEqual(cli_main([song, "--render", mix, "--stems", out, "--loop", "--float", "--cycles", "2"]), 0)
        for name in ("d1", "d2", "d10"):
            raw = Path(os.path.join(out, name + ".wav")).read_bytes()
            self.assertEqual(struct.unpack("<H", raw[20:22])[0], 3)
            i = raw.index(b"data")                                        # the file also carries a loop chunk now
            self.assertEqual(struct.unpack("<I", raw[i + 4: i + 8])[0] // 8, 2 * SR)   # exactly two cycles at 1 cps
        self.assertEqual(struct.unpack("<H", Path(mix).read_bytes()[20:22])[0], 3)

    def test_stems_need_at_least_one_track(self):
        d = tempfile.mkdtemp()
        song = os.path.join(d, "empty.py")
        Path(song).write_text("x = 1\n")
        with self.assertRaises(SystemExit):
            cli_main([song, "--stems", os.path.join(d, "o")])


if __name__ == "__main__":
    unittest.main()
