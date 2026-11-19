"""Exporting to .ogg, .flac and .mp3 (needs the optional `soundfile` package)."""
import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

from pytidal import note, s
from pytidal.audio import render, write_audio
from pytidal.repl import main as cli_main

try:
    import soundfile as sf
except (ImportError, OSError):
    sf = None

SR = 44100
needs_sf = unittest.skipUnless(sf is not None, "pip install soundfile")


def tone(seconds=2.0):
    t = np.arange(int(seconds * SR)) / SR
    rng = np.random.default_rng(0)
    x = 0.3 * np.sin(2 * np.pi * 440 * t) + 0.1 * np.sin(2 * np.pi * 1320 * t) + 0.05 * rng.uniform(-1, 1, len(t))
    return np.stack([x, 0.8 * x], axis=1).astype(np.float32)


def snr_db(a, b):
    n = min(len(a), len(b))
    return float(10 * np.log10(np.sum(a[:n] ** 2) / np.sum((a[:n] - b[:n]) ** 2)))


def tmp(name):
    return os.path.join(tempfile.mkdtemp(), name)


@needs_sf
class RoundTripTests(unittest.TestCase):
    def test_ogg_keeps_the_exact_length_and_the_sound(self):
        audio, path = tone(), tmp("a.ogg")
        write_audio(path, audio, quality=10)
        back, sr = sf.read(path, dtype="float32")
        self.assertEqual((len(back), sr), (len(audio), SR))
        self.assertGreater(snr_db(audio, back), 30)

    def test_a_whole_song_can_be_written_in_one_call(self):
        # regression: libsndfile's Vorbis encoder overflowed the stack on Windows when given a few
        # seconds of audio at once, which killed the whole Python process
        long_audio = np.tile(tone(2.0), (30, 1))                     # 60 s
        for ext in ("ogg", "mp3", "flac"):
            path = tmp("long." + ext)
            write_audio(path, long_audio, quality=5)
            self.assertEqual(sf.info(path).frames, len(long_audio), ext)

    def test_flac_is_lossless_at_16_bits(self):
        audio, path = tone(), tmp("a.flac")
        write_audio(path, audio)
        back, _ = sf.read(path, dtype="float32")
        self.assertEqual(len(back), len(audio))
        self.assertLess(float(np.abs(back - audio).max()), 1.0 / 32768 + 1e-6)

    def test_flac_goes_to_24_bits_with_the_float_option(self):
        path = tmp("a.flac")
        write_audio(path, tone(), bits=32)
        self.assertEqual(sf.info(path).subtype, "PCM_24")

    def test_mp3_works_at_every_quality_including_the_lowest(self):
        audio = tone()
        for quality in (0, 3, 6, 10):
            path = tmp(f"q{quality}.mp3")
            write_audio(path, audio, quality=quality)
            back, _ = sf.read(path, dtype="float32")
            self.assertEqual(len(back), len(audio), quality)
            self.assertGreater(snr_db(audio, back), 12, quality)

    def test_quality_trades_size_for_fidelity(self):
        audio = tone()
        sizes, snrs = [], []
        for quality in (2, 6, 10):
            for ext in ("ogg", "mp3"):
                path = tmp(f"{quality}.{ext}")
                write_audio(path, audio, quality=quality)
                if ext == "ogg":
                    sizes.append(os.path.getsize(path))
                    snrs.append(snr_db(audio, sf.read(path, dtype="float32")[0]))
        self.assertLess(sizes[0], sizes[1])
        self.assertLess(sizes[1], sizes[2])
        self.assertLess(snrs[0], snrs[1])
        self.assertLess(snrs[1], snrs[2])

    def test_values_beyond_one_are_clipped_not_wrapped(self):
        loud = np.clip(tone() * 8, -8, 8)
        for ext in ("ogg", "flac", "mp3"):
            path = tmp("loud." + ext)
            write_audio(path, loud)
            back, _ = sf.read(path, dtype="float32")
            self.assertLess(float(np.abs(back).max()), 1.4, ext)       # lossy codecs overshoot a little at most
            self.assertGreater(float(np.abs(back).max()), 0.5, ext)

    def test_a_looped_render_stays_exactly_one_loop_long_and_joins_smoothly_in_ogg(self):
        p = note("c3 ~ g3 e3").s("sine").gain(1).decay(0.2).sustain(0).room(0.6).delay(0.3)
        loop = render(p, 2, 1.0, loop=True)
        path = tmp("loop.ogg")
        write_audio(path, loop, quality=8)
        back, _ = sf.read(path, dtype="float32")
        self.assertEqual(len(back), len(loop))                             # sample-accurate: no padding
        doubled = np.concatenate([back, back])
        join = float(np.abs(doubled[len(back)] - doubled[len(back) - 1]).max())
        self.assertLess(join, 0.05)
        self.assertGreater(snr_db(loop, back), 20)


class ErrorTests(unittest.TestCase):
    def test_unknown_extension(self):
        with self.assertRaises(ValueError):
            write_audio(tmp("a.aiff"), tone(0.1))

    def test_wav_still_works_and_is_case_insensitive(self):
        path = tmp("A.WAV")
        write_audio(path, tone(0.1))
        self.assertTrue(os.path.getsize(path) > 100)

    def test_ffmpeg_is_used_when_soundfile_is_missing(self):
        audio = tone(0.5)
        calls = []

        def fake_run(args, input=None, **kw):
            calls.append((args, input))

        with mock.patch.dict(sys.modules, {"soundfile": None}), \
                mock.patch("pytidal.audio.shutil.which", return_value="/usr/bin/ffmpeg"), \
                mock.patch("pytidal.audio.subprocess.run", fake_run):
            write_audio("out.ogg", audio, quality=7)
            write_audio("out.mp3", audio, quality=10)
            write_audio("out.flac", audio, bits=32)
        (ogg, data), (mp3, _), (flac, _) = calls
        self.assertIn("libvorbis", ogg)
        self.assertEqual(ogg[ogg.index("-q:a") + 1], "7")
        self.assertEqual(len(data), len(audio) * 8)                  # raw float32 stereo
        self.assertIn("libmp3lame", mp3)
        self.assertEqual(mp3[mp3.index("-q:a") + 1], "0")           # best lame quality
        self.assertEqual(ogg[-1], "out.ogg")
        self.assertIn("s32", flac)

    def test_helpful_error_when_nothing_can_encode(self):
        with mock.patch.dict(sys.modules, {"soundfile": None}), \
                mock.patch("pytidal.audio.shutil.which", return_value=None):
            with self.assertRaises(RuntimeError) as ctx:
                write_audio("x.ogg", tone(0.1))
        self.assertIn("pip install soundfile", str(ctx.exception))


@needs_sf
class CommandLineTests(unittest.TestCase):
    def song(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "song.py")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write('setcps(1)\nd1(s("bd sn").room(.4))\nd2(note("c3").s("sine").release(.2))\n')
        return d, path

    def test_stems_in_ogg_with_a_quality_setting(self):
        d, song = self.song()
        out = os.path.join(d, "stems")
        self.assertEqual(cli_main([song, "--stems", out, "--format", "ogg", "--quality", "4", "--cycles", "2"]), 0)
        self.assertEqual(sorted(os.listdir(out)), ["d1.ogg", "d2.ogg"])
        self.assertEqual(sf.info(os.path.join(out, "d1.ogg")).format, "OGG")

    def test_render_picks_the_format_from_the_file_name_and_loops_exactly(self):
        d, song = self.song()
        mix = os.path.join(d, "mix.ogg")
        self.assertEqual(cli_main([song, "--render", mix, "--loop", "--cycles", "2"]), 0)
        info = sf.info(mix)
        self.assertEqual((info.format, info.frames, info.samplerate), ("OGG", 2 * SR, SR))

    def test_unknown_format_for_render_exits_with_a_message(self):
        d, song = self.song()
        with self.assertRaises(SystemExit) as ctx:
            cli_main([song, "--render", os.path.join(d, "mix.xyz"), "--cycles", "1"])
        self.assertIn("unsupported", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
