"""Your own samples: folders of audio files played by name."""
import io
import os
import shutil
import struct
import tempfile
import unittest
import wave
from contextlib import redirect_stdout

import numpy as np

from pytidal import note, s
from pytidal import samples as register
from pytidal.audio import Mixer, render, render_voice
from pytidal.samples import _read_wav, find, load_file, sample_names

SR = 44100


def tone(freq, seconds, rate=SR, amp=0.8):
    t = np.arange(int(seconds * rate)) / rate
    return amp * np.sin(2 * np.pi * freq * t)


def write_wav(path, data, rate=SR, width=2):
    """data: float array (n,) or (n, channels) in -1..1."""
    data = np.atleast_2d(data.T).T if data.ndim == 1 else data
    channels = data.shape[1]
    if width == 1:
        raw = (np.clip(data, -1, 1) * 127 + 128).astype(np.uint8).tobytes()
    elif width == 2:
        raw = (np.clip(data, -1, 1) * 32767).astype("<i2").tobytes()
    elif width == 3:
        v = (np.clip(data, -1, 1) * 8388607).astype(np.int32).reshape(-1)
        raw = b"".join(struct.pack("<i", int(x))[:3] for x in v)
    else:
        raw = (np.clip(data, -1, 1) * 2147483647).astype("<i4").tobytes()
    with wave.open(path, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(raw)


def dominant(x, rate=SR):
    x = np.asarray(x, dtype=np.float64)
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)), n=len(x) * 8))
    return float(np.argmax(spec)) * rate / (len(x) * 8)


def rms(x):
    return float(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)))


def mono(v):
    return v[:, 0] + v[:, 1]


class Library(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp()
        r = cls.root
        os.makedirs(os.path.join(r, "kick"))
        write_wav(os.path.join(r, "kick", "0_low.wav"), tone(100, 0.3))
        write_wav(os.path.join(r, "kick", "1_high.wav"), tone(200, 0.3))
        os.makedirs(os.path.join(r, "808_kick"))
        write_wav(os.path.join(r, "808_kick", "a.wav"), tone(50, 0.3))
        os.makedirs(os.path.join(r, "pad"))
        write_wav(os.path.join(r, "pad", "a.wav"), tone(440, 1.0))
        write_wav(os.path.join(r, "vocal.wav"), tone(300, 0.5, rate=22050), rate=22050)
        os.makedirs(os.path.join(r, "wide"))
        stereo = np.stack([tone(300, 0.3), tone(600, 0.3)], axis=1)
        write_wav(os.path.join(r, "wide", "a.wav"), stereo)
        os.makedirs(os.path.join(r, "bd"))
        write_wav(os.path.join(r, "bd", "a.wav"), tone(1000, 0.2))
        os.makedirs(os.path.join(r, "break"))
        ramp = np.concatenate([tone(200, 0.25), tone(400, 0.25), tone(800, 0.25), tone(1600, 0.25)])
        write_wav(os.path.join(r, "break", "a.wav"), ramp)

    @classmethod
    def tearDownClass(cls):
        register(None)
        shutil.rmtree(cls.root, ignore_errors=True)

    def setUp(self):
        register(None)
        with redirect_stdout(io.StringIO()):
            self.counts = register(self.root)

    def tearDown(self):
        register(None)

    def hit(self, **p):
        return render_voice({"gain": 1.0, **p}, 0.5)


class RegisteringTests(Library):
    def test_folders_become_sounds_and_files_become_takes(self):
        self.assertEqual(self.counts["kick"], 2)
        self.assertEqual(self.counts["pad"], 1)
        self.assertEqual(self.counts["vocal"], 1)                       # a loose file is a sound of its own
        self.assertIn("808_kick", sample_names())
        self.assertEqual(find("kick", {"n": 1}).split(os.sep)[-1], "1_high.wav")
        self.assertEqual(find("kick", {"n": 3}).split(os.sep)[-1], "1_high.wav")        # the index wraps round
        self.assertIsNone(find("no_such_sound", {}))

    def test_names_are_not_case_sensitive(self):
        self.assertIsNotNone(find("KICK", {}))

    def test_errors_are_clear(self):
        with self.assertRaises(FileNotFoundError):
            register(os.path.join(self.root, "nothing here"))
        empty = tempfile.mkdtemp()
        with self.assertRaises(ValueError):
            register(empty)

    def test_forgetting_everything(self):
        register(None)
        self.assertEqual(sample_names(), [])
        self.assertIsNone(find("kick", {}))

    def test_registering_a_single_file(self):
        register(None)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(register(os.path.join(self.root, "vocal.wav")), {"vocal": 1})

    def test_the_environment_variable(self):
        register(None)
        os.environ["PYTIDAL_SAMPLES"] = self.root
        try:
            from pytidal.samples import _STATE
            _STATE["env_done"] = False
            with redirect_stdout(io.StringIO()):
                self.assertIn("kick", sample_names())
        finally:
            os.environ.pop("PYTIDAL_SAMPLES", None)


class PlayingTests(Library):
    def test_a_sample_plays_at_its_own_pitch_and_the_n_control_picks_the_take(self):
        self.assertAlmostEqual(dominant(mono(self.hit(s="kick"))[:6000]), 100, delta=3)
        self.assertAlmostEqual(dominant(mono(self.hit(s="kick", n=1))[:6000]), 200, delta=3)

    def test_the_colon_form_in_mini_notation(self):
        v = s("kick:1").query_arc(0, 1)[0].value
        self.assertEqual(v, {"s": "kick", "n": 1})
        audio = render(s("kick:1"), 1, 1.0, tail=0.1, limit=False)
        self.assertAlmostEqual(dominant(mono(audio)[:6000]), 200, delta=3)

    def test_samples_override_the_built_in_drums(self):
        self.assertAlmostEqual(dominant(mono(self.hit(s="bd"))[:4000]), 1000, delta=15)
        register(None)
        self.assertNotAlmostEqual(dominant(mono(self.hit(s="bd"))[:4000]), 1000, delta=100)

    def test_a_sample_at_another_rate_keeps_its_pitch_and_length(self):
        v = self.hit(s="vocal")
        self.assertAlmostEqual(dominant(mono(v)[:8000]), 300, delta=4)
        self.assertAlmostEqual(len(v) / SR, 0.5, delta=0.02)

    def test_speed_changes_pitch_and_length_and_negative_plays_backwards(self):
        base = self.hit(s="kick")
        fast = self.hit(s="kick", speed=2)
        self.assertAlmostEqual(dominant(mono(fast)[:4000]), 200, delta=5)
        self.assertAlmostEqual(len(fast) / len(base), 0.5, delta=0.02)
        back = self.hit(s="break", speed=-1)
        fwd = self.hit(s="break")
        self.assertAlmostEqual(dominant(mono(fwd)[:4000]), 200, delta=5)
        self.assertAlmostEqual(dominant(mono(back)[: 4000 + 2000]), 1600, delta=30)

    def test_note_is_relative_to_the_root(self):
        up = self.hit(s="pad", note=72)                                  # an octave over the default root of 60
        self.assertAlmostEqual(dominant(mono(up)[:8000]), 880, delta=10)
        same = self.hit(s="pad", note=60)
        self.assertAlmostEqual(dominant(mono(same)[:8000]), 440, delta=6)
        shifted = self.hit(s="pad", note=48, root=48)
        self.assertAlmostEqual(dominant(mono(shifted)[:8000]), 440, delta=6)

    def test_begin_and_end_take_part_of_the_sample(self):
        part = self.hit(s="break", begin=0.5, end=0.75)
        self.assertAlmostEqual(len(part) / SR, 0.25, delta=0.02)
        self.assertAlmostEqual(dominant(mono(part)[:4000]), 800, delta=15)
        reverse = self.hit(s="break", begin=0.75, end=0.5)             # end before begin plays it backwards
        self.assertAlmostEqual(len(reverse) / SR, 0.25, delta=0.02)
        self.assertAlmostEqual(dominant(mono(reverse)[-4000:]), 800, delta=15)

    def test_a_stereo_sample_keeps_its_image_and_pan_is_a_balance(self):
        v = self.hit(s="wide")
        self.assertAlmostEqual(dominant(v[:6000, 0]), 300, delta=5)
        self.assertAlmostEqual(dominant(v[:6000, 1]), 600, delta=8)
        left = self.hit(s="wide", pan=0.0)
        self.assertAlmostEqual(rms(left[:, 1]), 0.0, places=4)

    def test_gain_pan_filters_and_effects_work(self):
        a, b = self.hit(s="pad", gain=1.0), self.hit(s="pad", gain=0.5)
        self.assertAlmostEqual(rms(b) / rms(a), 0.25, delta=0.01)
        dark = self.hit(s="pad", cutoff=200)
        self.assertLess(rms(dark), 0.3 * rms(a))
        self.assertTrue(np.isfinite(self.hit(s="pad", flanger=1, room=0.3, reverse=1)).all())

    def test_legato_clips_the_sample_to_the_note(self):
        v = render_voice({"s": "pad", "gain": 1.0, "legato": 1}, 0.2)
        self.assertLess(len(v) / SR, 0.25)
        full = render_voice({"s": "pad", "gain": 1.0}, 0.2)
        self.assertAlmostEqual(len(full) / SR, 1.0, delta=0.02)

    def test_the_start_and_end_do_not_click(self):
        v = self.hit(s="pad")
        self.assertLess(abs(float(v[0, 0])), 0.01)
        self.assertLess(abs(float(v[-1, 0])), 0.01)


class BankTests(Library):
    def test_a_text_bank_is_a_name_prefix(self):
        self.assertAlmostEqual(dominant(mono(self.hit(s="kick", bank="808"))[:6000]), 50, delta=3)
        self.assertEqual(find("kick", {"bank": "808"}).split(os.sep)[-2], "808_kick")

    def test_an_unknown_bank_falls_back_to_the_plain_sound(self):
        self.assertAlmostEqual(dominant(mono(self.hit(s="kick", bank="nothing"))[:6000]), 100, delta=3)

    def test_a_number_is_a_soundfont_bank_and_ignored_here(self):
        self.assertEqual(find("kick", {"bank": 3}).split(os.sep)[-2], "kick")


class SliceTests(Library):
    def test_slice_picks_parts_in_the_order_given(self):
        events = sorted(s("break").slice(4, "0 2 1").query_arc(0, 1), key=lambda e: e.whole.begin)
        self.assertEqual([(e.value["begin"], e.value["end"]) for e in events],
                         [(0.0, 0.25), (0.5, 0.75), (0.25, 0.5)])
        self.assertEqual(len(events), 3)                                  # the rhythm comes from the indices

    def test_each_slice_plays_its_part(self):
        audio = render(s("break").slice(4, "3 0"), 1, 0.5, tail=0.1, limit=False)    # cycle = 2 s
        a, b = mono(audio)[: SR // 4], mono(audio)[SR: SR + SR // 4]
        self.assertAlmostEqual(dominant(a), 1600, delta=40)
        self.assertAlmostEqual(dominant(b), 200, delta=10)

    def test_splice_fits_the_slice_to_the_event(self):
        v = render_voice({"s": "break", "begin": 0.0, "end": 0.25, "splice": 1, "gain": 1.0}, 0.125)
        self.assertAlmostEqual(len(v) / SR, 0.125, delta=0.01)             # a quarter second of sample in an eighth
        p = s("break").splice(4, "0 1").query_arc(0, 1)
        self.assertTrue(all(e.value["splice"] == 1 for e in p))

    def test_slice_validates(self):
        with self.assertRaises(ValueError):
            s("break").slice(0, "0")

    def test_indices_wrap_round(self):
        v = s("break").slice(4, "5").query_arc(0, 1)[0].value
        self.assertEqual((v["begin"], v["end"]), (0.25, 0.5))


class CutTests(Library):
    def energy(self, hits, window):
        m = Mixer(SR, master=1.0, limit=False)
        for t, p in hits:
            m.add(int(t * SR), {"gain": 1.0, **p}, 0.5, track="d1")
        out = np.concatenate([m.process(512) for _ in range(int(1.5 * SR) // 512)])
        return rms(out[int(window[0] * SR): int(window[1] * SR)])

    def test_a_new_sound_in_the_same_group_cuts_the_previous_one(self):
        free = self.energy([(0.0, {"s": "pad"})], (0.3, 0.6))
        cut = self.energy([(0.0, {"s": "pad", "cut": 1}), (0.2, {"s": "kick", "cut": 1, "gain": 0})], (0.3, 0.6))
        self.assertGreater(free, 0.05)
        self.assertLess(cut, 0.02 * free)

    def test_different_groups_and_no_group_do_not_cut(self):
        other = self.energy([(0.0, {"s": "pad", "cut": 1}), (0.2, {"s": "kick", "cut": 2, "gain": 0})], (0.3, 0.6))
        none = self.energy([(0.0, {"s": "pad", "cut": 1}), (0.2, {"s": "kick", "gain": 0})], (0.3, 0.6))
        self.assertGreater(other, 0.05)
        self.assertGreater(none, 0.05)


class FileReadingTests(unittest.TestCase):
    def test_wav_files_of_every_width_and_channel_count(self):
        d = tempfile.mkdtemp()
        base = tone(300, 0.2)
        for width in (1, 2, 3, 4):
            path = os.path.join(d, f"w{width}.wav")
            write_wav(path, base, width=width)
            data, rate = _read_wav(path)
            self.assertEqual(rate, SR)
            tolerance = 0.02 if width == 1 else 1e-3
            self.assertTrue(np.allclose(data[:, 0], base, atol=tolerance), width)
        path = os.path.join(d, "stereo.wav")
        write_wav(path, np.stack([base, -base], axis=1))
        data, _ = _read_wav(path)
        self.assertEqual(data.shape[1], 2)
        mono_data, _ = load_file(os.path.join(d, "w2.wav"))
        self.assertEqual(mono_data.ndim, 1)
        stereo_data, _ = load_file(path)
        self.assertEqual(stereo_data.shape[1], 2)

    def test_flac_works_when_soundfile_is_installed(self):
        try:
            import soundfile
        except ImportError:
            self.skipTest("soundfile is not installed")
        d = tempfile.mkdtemp()
        soundfile.write(os.path.join(d, "x.flac"), tone(300, 0.2), SR)
        with redirect_stdout(io.StringIO()):
            register(None)
            register(d)
        try:
            self.assertAlmostEqual(dominant(mono(render_voice({"s": "x", "gain": 1.0}, 0.2))[:4000]), 300, delta=5)
        finally:
            register(None)


class PipelineTests(Library):
    def test_a_pattern_of_samples_renders_and_each_track_is_deterministic(self):
        p = s("kick*2 pad").gain(0.8)
        a = render(p, 1, 0.5, tail=0.2)
        b = render(p, 1, 0.5, tail=0.2)
        self.assertTrue(np.array_equal(a, b))
        self.assertGreater(float(np.abs(a).max()), 0.05)

    def test_samples_work_with_pitch_patterns_and_fades(self):
        p = note("c4 e4 g4").s("pad").fade_in(1)
        audio = render(p, 1, 0.5, tail=0.2)
        self.assertTrue(np.isfinite(audio).all())


if __name__ == "__main__":
    unittest.main()


class AccelerateTests(Library):
    def freq(self, v, start, stop):
        m = mono(v)[start:stop]
        return np.sum(np.diff(np.sign(m)) != 0) / (len(m) / SR) / 2

    def test_a_sample_slides_up_while_it_plays(self):
        plain = self.hit(s="pad")
        up = self.hit(s="pad", accelerate=1.0)
        self.assertLess(len(up), len(plain))                                         # faster means shorter
        self.assertGreater(self.freq(up, 16000, 20000), 1.4 * self.freq(up, 0, 2000))

    def test_it_slides_down_and_the_start_is_unchanged(self):
        down = self.hit(s="pad", accelerate=-0.5)
        self.assertGreater(len(down), len(self.hit(s="pad")))
        self.assertAlmostEqual(self.freq(down, 0, 2000), self.freq(self.hit(s="pad"), 0, 2000), delta=40)

    def test_synth_sounds_and_drums_slide_too(self):
        for s in ("sine", "bd"):
            self.assertNotEqual(len(render_voice({"s": s, "accelerate": 1.0}, 0.4)), len(render_voice({"s": s}, 0.4)))
