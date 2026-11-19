"""Loop-point tags in wav/ogg/flac files, and exporting at other sample rates."""
import os
import struct
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from pytidal import note, s
from pytidal import tags
from pytidal.audio import render, render_voice, write_audio
from pytidal.repl import main as cli_main

try:
    import soundfile as sf
except (ImportError, OSError):
    sf = None

needs_sf = unittest.skipUnless(sf is not None, "pip install soundfile")


def tone(seconds=2.0, sr=44100):
    t = np.arange(int(seconds * sr)) / sr
    x = 0.3 * np.sin(2 * np.pi * 440 * t) + 0.05 * np.random.default_rng(0).uniform(-1, 1, len(t))
    return np.stack([x, 0.8 * x], axis=1).astype(np.float32)


def tmp(name):
    return os.path.join(tempfile.mkdtemp(), name)


class WavLoopTests(unittest.TestCase):
    def test_smpl_chunk_holds_the_loop_and_the_file_still_plays(self):
        audio = tone(1.0)
        for bits in (16, 32):
            path = tmp(f"l{bits}.wav")
            write_audio(path, audio, bits=bits, loop=(0, len(audio)))
            self.assertEqual(tags.read_wav_loop(path), (0, len(audio) - 1))
            raw = Path(path).read_bytes()
            self.assertEqual(struct.unpack("<I", raw[4:8])[0], len(raw) - 8)        # RIFF size stays right
            if bits == 16:
                with wave.open(path) as w:                                         # unknown chunks are ignored
                    self.assertEqual(w.getnframes(), len(audio))
            elif sf is not None:
                self.assertEqual(sf.info(path).frames, len(audio))

    def test_loop_with_a_start_point_and_replacing_an_old_loop(self):
        path = tmp("l.wav")
        write_audio(path, tone(1.0), loop=(100, 5000))
        self.assertEqual(tags.read_wav_loop(path), (100, 5099))
        tags.add_wav_loop(path, 200, 300, 44100)
        self.assertEqual(tags.read_wav_loop(path), (200, 499))
        raw = Path(path).read_bytes()
        self.assertEqual(raw.count(b"smpl"), 1)

    def test_no_loop_means_no_chunk(self):
        path = tmp("n.wav")
        write_audio(path, tone(0.5))
        self.assertIsNone(tags.read_wav_loop(path))

    def test_the_sample_period_matches_the_rate(self):
        path = tmp("p.wav")
        write_audio(path, tone(0.5, 48000), sr=48000, loop=(0, 100))
        raw = Path(path).read_bytes()
        i = raw.index(b"smpl") + 8
        self.assertEqual(struct.unpack_from("<I", raw, i + 8)[0], round(1e9 / 48000))


@needs_sf
class VorbisCommentTests(unittest.TestCase):
    def test_ogg_gets_loop_comments_and_the_audio_is_untouched(self):
        audio = tone(3.0)
        plain, tagged = tmp("p.ogg"), tmp("t.ogg")
        write_audio(plain, audio, quality=7)
        write_audio(tagged, audio, quality=7, loop=(0, len(audio)))
        comments = tags.read_ogg_comments(tagged)
        self.assertIn("LOOPSTART=0", comments)
        self.assertIn(f"LOOPLENGTH={len(audio)}", comments)
        a, _ = sf.read(plain, dtype="float32")
        b, _ = sf.read(tagged, dtype="float32")
        self.assertEqual(len(b), len(audio))                  # a bad page checksum would drop audio here
        self.assertTrue(np.array_equal(a, b))

    def test_existing_comments_are_kept_and_repeated_tagging_replaces(self):
        path = tmp("t.ogg")
        write_audio(path, tone(1.0))
        before = tags.read_ogg_comments(path)
        tags.set_ogg_comments(path, {"LOOPSTART": 0, "LOOPLENGTH": 100})
        tags.set_ogg_comments(path, {"loopstart": 5, "LOOPLENGTH": 200})          # keys match ignoring case
        after = tags.read_ogg_comments(path)
        self.assertTrue(all(c in after for c in before))
        self.assertEqual(sorted(c for c in after if c.upper().startswith("LOOP")), ["LOOPLENGTH=200", "loopstart=5"])

    def test_headers_that_grow_over_several_pages_still_decode(self):
        audio = tone(2.0)
        plain, big = tmp("p.ogg"), tmp("b.ogg")
        write_audio(plain, audio)
        write_audio(big, audio)
        tags.set_ogg_comments(big, {"COMMENT": "x" * 70000})       # forces extra header pages and renumbering
        self.assertIn("COMMENT=" + "x" * 70000, tags.read_ogg_comments(big))
        a, _ = sf.read(plain, dtype="float32")
        b, _ = sf.read(big, dtype="float32")
        self.assertEqual(len(b), len(a))
        self.assertTrue(np.array_equal(a, b))
        tags.set_ogg_comments(big, {"COMMENT": "short"})           # and shrinking back works too
        self.assertEqual(len(sf.read(big, dtype="float32")[0]), len(a))

    def test_a_corrupt_page_checksum_would_be_noticed(self):
        # sanity check of the check itself: flipping one audio byte must change what soundfile decodes
        audio = tone(1.0)
        path = tmp("c.ogg")
        write_audio(path, audio)
        raw = bytearray(Path(path).read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        Path(path).write_bytes(bytes(raw))
        try:
            damaged, _ = sf.read(path, dtype="float32")
        except Exception:
            return                                                 # refusing to decode counts as noticing
        self.assertNotEqual(len(damaged), len(audio), "a page with a bad checksum must not decode silently")

    def test_flac_gets_the_same_comments_and_decodes_identically(self):
        audio = tone(1.0)
        plain, tagged = tmp("p.flac"), tmp("t.flac")
        write_audio(plain, audio)
        write_audio(tagged, audio, loop=(0, len(audio)))
        comments = tags.read_flac_comments(tagged)
        self.assertIn("LOOPSTART=0", comments)
        self.assertIn(f"LOOPLENGTH={len(audio)}", comments)
        a, _ = sf.read(plain, dtype="float32")
        b, _ = sf.read(tagged, dtype="float32")
        self.assertTrue(np.array_equal(a, b))

    def test_mp3_ignores_loop_points_without_complaint(self):
        path = tmp("t.mp3")
        write_audio(path, tone(1.0), loop=(0, 44100))
        self.assertEqual(sf.info(path).frames, 44100)
        self.assertFalse(tags.mark_loop(path, ".mp3", 0, 10, 44100))


class SampleRateTests(unittest.TestCase):
    def test_pitch_and_timing_do_not_depend_on_the_rate(self):
        for sr in (22050, 48000, 96000):
            voice = render_voice({"s": "sine", "note": 69, "gain": 1.0, "release": 0.01}, 1.0, sr)[:, 0]
            spec = np.abs(np.fft.rfft(voice * np.hanning(len(voice)), n=sr * 4))
            self.assertAlmostEqual(float(np.argmax(spec)) / 4, 440.0, delta=0.5, msg=sr)
            self.assertAlmostEqual(len(render_voice({"s": "bd"}, 0.5, sr)) / sr, 0.45, delta=0.01, msg=sr)

    def test_echo_and_reverb_take_the_same_number_of_seconds(self):
        def energy(a, sr, t0, t1):
            return float(np.sum(a[int(t0 * sr): int(t1 * sr)] ** 2))

        ratios = []
        for sr in (44100, 48000):
            p = note("c4").s("sine").gain(1).decay(0.03).sustain(0).delay(0.8).delaytime(0.3)
            a = render(p, 1, 1.0, sr=sr, tail=1.5)[:, 0]
            self.assertAlmostEqual(len(a) / sr, 2.5, delta=0.001)
            ratios.append(energy(a, sr, 0.3, 0.36) / energy(a, sr, 0.0, 0.06))
        self.assertAlmostEqual(ratios[0], ratios[1], delta=0.02)
        tails = []
        for sr in (44100, 48000):
            r = render(note("c4").s("sine").release(0.01).room(0.8).size(0.5), 1, 1.0, sr=sr, tail=4.0)[:, 0]
            tails.append(energy(r, sr, 1.5, 2.5) / energy(r, sr, 0.0, 1.0))
        self.assertTrue(0.5 < tails[1] / tails[0] < 2.0)

    def test_loop_length_is_exact_at_any_rate(self):
        for sr in (22050, 48000):
            self.assertEqual(len(render(s("bd sn").room(0.4), 3, 0.5, sr=sr, loop=True)), 6 * sr)

    def test_every_effect_works_at_48k(self):
        p = note("c3 e3").s("saw").lpenv(3).lplfo(2).vibrato(5).tremolo(3).phaser(0.5).chorus(0.4).vowel("a").gain(1)
        audio = render(p, 1, 1.0, sr=48000, tail=0.2)
        self.assertTrue(np.isfinite(audio).all())
        self.assertGreater(float(np.abs(audio).max()), 0.01)

    def test_wav_header_carries_the_rate(self):
        path = tmp("r.wav")
        write_audio(path, tone(0.2, 48000), sr=48000)
        with wave.open(path) as w:
            self.assertEqual(w.getframerate(), 48000)


@needs_sf
class CommandLineTests(unittest.TestCase):
    def song(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "song.py")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write('setcps(1)\nd1(s("bd sn").room(.4))\nd2(note("c3").s("sine").release(.2).room(.5))\n')
        return d, path

    def test_48k_looping_ogg_stems_with_loop_tags(self):
        d, song = self.song()
        out = os.path.join(d, "stems")
        self.assertEqual(cli_main([song, "--stems", out, "--format", "ogg", "--samplerate", "48000",
                                   "--loop", "--cycles", "2"]), 0)
        info = sf.info(os.path.join(out, "d1.ogg"))
        self.assertEqual((info.samplerate, info.frames), (48000, 96000))
        self.assertIn("LOOPLENGTH=96000", tags.read_ogg_comments(os.path.join(out, "d1.ogg")))

    def test_wav_and_flac_loop_tags_and_the_opt_out(self):
        d, song = self.song()
        wav, flac, bare = (os.path.join(d, n) for n in ("m.wav", "m.flac", "bare.wav"))
        self.assertEqual(cli_main([song, "--render", wav, "--loop", "--cycles", "2"]), 0)
        self.assertEqual(tags.read_wav_loop(wav), (0, 2 * 44100 - 1))
        self.assertEqual(cli_main([song, "--render", flac, "--loop", "--cycles", "2"]), 0)
        self.assertIn("LOOPSTART=0", tags.read_flac_comments(flac))
        self.assertEqual(cli_main([song, "--render", bare, "--loop", "--no-loop-tags", "--cycles", "2"]), 0)
        self.assertIsNone(tags.read_wav_loop(bare))

    def test_no_tags_without_loop_and_bad_rates_are_refused(self):
        d, song = self.song()
        plain = os.path.join(d, "plain.wav")
        self.assertEqual(cli_main([song, "--render", plain, "--cycles", "1"]), 0)
        self.assertIsNone(tags.read_wav_loop(plain))
        with self.assertRaises(SystemExit):
            cli_main([song, "--render", plain, "--samplerate", "100", "--cycles", "1"])


if __name__ == "__main__":
    unittest.main()
