"""Piano roll (text and image), waveform, spectrogram, and the PNG writer."""
import contextlib
import io
import os
import struct
import tempfile
import unittest
import zlib

import numpy as np

from pytidal import note, s, stack
from pytidal.audio import render
from pytidal.repl import main as cli_main
from pytidal.viz import (BACKGROUND, PALETTE, collect_notes, piano_roll_image, piano_roll_text, read_png,
                         spectrogram_image, waveform_image, write_png)

SR = 44100


def tmp(name):
    return os.path.join(tempfile.mkdtemp(), name)


class PngTests(unittest.TestCase):
    def test_a_written_png_is_valid_and_reads_back_exactly(self):
        img = np.random.default_rng(1).integers(0, 256, (7, 11, 3), dtype=np.uint8)
        path = tmp("x.png")
        write_png(path, img)
        data = open(path, "rb").read()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        w, h = struct.unpack(">II", data[16:24])
        self.assertEqual((w, h), (11, 7))
        crc = struct.unpack(">I", data[29:33])[0]
        self.assertEqual(crc, zlib.crc32(data[12:29]) & 0xFFFFFFFF)                 # the IHDR checksum
        self.assertTrue(np.array_equal(read_png(path), img))

    def test_wrong_shapes_are_refused(self):
        with self.assertRaises(ValueError):
            write_png(tmp("bad.png"), np.zeros((4, 4), dtype=np.uint8))

    def test_other_readers_agree(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow is not installed")
        img = np.random.default_rng(2).integers(0, 256, (9, 13, 3), dtype=np.uint8)
        path = tmp("pil.png")
        write_png(path, img)
        self.assertTrue(np.array_equal(np.asarray(Image.open(path).convert("RGB")), img))


class PianoRollTests(unittest.TestCase):
    TRACKS = {"d1": note("c3 e3 g3 c4").s("gm_piano"), "d2": s("bd*2 sn")}

    def test_collect_notes_finds_pitches_and_drums(self):
        notes = collect_notes(self.TRACKS, 1)
        melodic = sorted(n[2] for n in notes if not n[5])
        drums = sorted(n[2] for n in notes if n[5])
        self.assertEqual(melodic, [48, 52, 55, 60])
        self.assertEqual(drums, [36, 36, 38])

    def test_text_roll_has_a_row_per_pitch_and_per_drum_and_marks_each_note(self):
        text = piano_roll_text(self.TRACKS, 1, per_cycle=16)
        lines = text.splitlines()
        labels = [ln[:6].strip() for ln in lines[1:-1]]
        self.assertEqual(labels, ["c4", "g3", "e3", "c3", "sn", "bd"])                 # melody high to low, then drums
        c3 = next(ln for ln in lines if ln.startswith("    c3"))
        self.assertTrue(c3[7:].startswith("1---"))                                      # a note of track 1 at the very start
        bd = next(ln for ln in lines if ln.startswith("    bd"))
        self.assertEqual(bd[7:].count("2"), 2)
        self.assertIn("16 columns per cycle", lines[-1])

    def test_overlaps_and_empty_patterns(self):
        both = piano_roll_text({"a": note("c3"), "b": note("c3")}, 1)
        self.assertIn("+", both)
        self.assertEqual(piano_roll_text({"a": s("~")}, 1), "(no notes)")
        self.assertIn("1", piano_roll_text(note("c3 e3"), 1))                            # a bare pattern works too

    def test_image_has_the_right_size_colours_and_onsets(self):
        img = piano_roll_image(self.TRACKS, 2, px_per_cycle=64, row=6)
        self.assertEqual(img.shape[1], 128)
        self.assertEqual(img.shape[2], 3)
        colours = {tuple(px) for px in img.reshape(-1, 3)}
        self.assertIn(PALETTE[0], colours)
        self.assertIn(PALETTE[1], colours)
        self.assertIn(BACKGROUND, colours)
        top = piano_roll_image({"d1": note("c3 c5")}, 1, px_per_cycle=100, row=4)
        ys, xs = np.where((top == PALETTE[0]).all(axis=2))
        first_half = ys[xs < 50]
        second_half = ys[xs >= 50]
        self.assertGreater(first_half.min(), second_half.max())                          # the higher note is drawn higher up

    def test_an_empty_image_still_draws(self):
        img = piano_roll_image({"d1": s("~")}, 2)
        self.assertEqual(img.shape[1], 128)


class AudioPictureTests(unittest.TestCase):
    def test_waveform_shows_loud_and_quiet_parts(self):
        t = np.arange(SR) / SR
        audio = np.concatenate([0.9 * np.sin(2 * np.pi * 220 * t), 0.1 * np.sin(2 * np.pi * 220 * t)])
        img = waveform_image(audio, width=200, height=100)
        self.assertEqual(img.shape, (100, 200, 3))
        bright = (img[:, :, 2] > 200)
        self.assertGreater(bright[:, :90].sum(), 3 * bright[:, 110:].sum())              # the first half is taller
        self.assertEqual(waveform_image(np.zeros((0, 2)), 50, 40).shape, (40, 50, 3))

    def test_clipping_is_painted_red(self):
        img = waveform_image(np.array([0.0, 1.5, -1.5, 0.0] * 100), width=20, height=40)
        self.assertTrue(((img[:, :, 0] == 255) & (img[:, :, 1] == 90)).any())

    def test_spectrogram_puts_a_tone_on_the_right_row(self):
        t = np.arange(SR * 2) / SR
        audio = 0.5 * np.sin(2 * np.pi * 1000 * t)
        img = spectrogram_image(audio, SR, width=60, height=200)
        brightness = img.astype(int).sum(axis=2).mean(axis=1)
        row = int(np.argmax(brightness))
        expected = 200 - 1 - int(round(np.log(1000 / 30) / np.log(16000 / 30) * 199))     # log axis, low at the bottom
        self.assertLess(abs(row - expected), 8)

    def test_spectrogram_shows_a_change_over_time(self):
        t = np.arange(SR) / SR
        audio = np.concatenate([np.sin(2 * np.pi * 300 * t), np.sin(2 * np.pi * 3000 * t)])
        img = spectrogram_image(audio, SR, width=40, height=100).astype(int).sum(axis=2)
        early_row, late_row = int(np.argmax(img[:, 5])), int(np.argmax(img[:, 35]))
        self.assertGreater(early_row, late_row)                                          # 300 Hz sits lower than 3 kHz

    def test_short_audio_does_not_crash(self):
        self.assertEqual(spectrogram_image(np.zeros(100), SR, width=10, height=10).shape, (10, 10, 3))


class CommandLineTests(unittest.TestCase):
    def test_flags_write_the_pictures(self):
        d = tempfile.mkdtemp()
        song = os.path.join(d, "song.py")
        with open(song, "w") as fh:
            fh.write('d1(note("c3 e3 g3 c4").s("sine"))\nd2(s("bd*2"))\n')
        roll, text, wave, spec = (os.path.join(d, n) for n in ("roll.png", "roll.txt", "wave.png", "spec.png"))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli_main([song, "--cycles", "2", "--piano-roll", roll, "--waveform", wave,
                                       "--spectrogram", spec]), 0)
            self.assertEqual(cli_main([song, "--cycles", "2", "--piano-roll", text]), 0)
        for path in (roll, wave, spec):
            self.assertEqual(read_png(path).shape[2], 3)
        self.assertIn("c4", open(text, encoding="utf-8").read())

    def test_a_render_and_the_pictures_can_come_together(self):
        d = tempfile.mkdtemp()
        song = os.path.join(d, "song.py")
        with open(song, "w") as fh:
            fh.write('d1(s("bd sn"))\n')
        out, wave = os.path.join(d, "o.wav"), os.path.join(d, "w.png")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli_main([song, "--cycles", "1", "--render", out, "--waveform", wave]), 0)
        self.assertTrue(os.path.getsize(out) > 1000 and os.path.getsize(wave) > 100)

    def test_the_library_pictures_match_a_real_render(self):
        mix = render(stack(s("bd*4"), note("c3").s("saw").gain(0.4)), 2, 1.0, tail=0.5)
        self.assertEqual(waveform_image(mix).shape[2], 3)


if __name__ == "__main__":
    unittest.main()
