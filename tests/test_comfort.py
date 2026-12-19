"""Listening comfort: things that made renders painful to hear and that level meters do not show.

These catch the causes that were found (distortion from the limiter, reverb that rings bright, aliasing, silent stand-ins for
instruments). They cannot say that something sounds good: see docs/LISTENING.md for the part that needs ears.
"""
import contextlib
import io
import unittest

import numpy as np

from pytidal import audio, note, s

SR = 44100
PAD = note("[d3,a3,f4]").s("sine").attack(.05).release(.3).legato(1)


def off_note_db(x, freqs):
    """How much of ``x`` is not at the given frequencies or their first harmonics, in dB relative to all of it."""
    length = 1 << 16
    spec = np.abs(np.fft.rfft(x[-length:] * np.blackman(length))) ** 2
    f = np.fft.rfftfreq(length, 1 / SR)
    keep = np.zeros(len(f), bool)
    for f0 in freqs:
        keep |= np.abs(f - f0) < 4
    return 10 * np.log10(spec[~keep].sum() / spec.sum() + 1e-30)


CHORD = [146.83, 220.0, 349.23]


class NoDistortionTests(unittest.TestCase):
    def test_a_loud_chord_is_turned_down_as_a_whole_not_bent(self):
        loud = PAD.gain(2.0)
        raw = audio.render(loud, 1, 0.25, tail=0, limit=False)
        out = audio.render(loud, 1, 0.25, tail=0)
        self.assertGreater(float(np.abs(raw).max()), 1.0)                 # it really was over full scale
        self.assertLessEqual(float(np.abs(out).max()), audio.CEILING + 1e-4)
        np.testing.assert_allclose(out, raw * audio.fit_gain(raw), atol=1e-6)   # exactly the same shape, only quieter
        self.assertLess(off_note_db(out[:, 0], CHORD), -40)

    def test_the_live_limiter_adds_almost_nothing_to_a_loud_chord(self):
        mixer = audio.Mixer(SR)
        for freq in CHORD:
            mixer.add(0, {"s": "sine", "freq": freq, "gain": 2.0, "attack": .05, "release": .1}, 4.0)
        out = np.concatenate([mixer.process(512) for _ in range(int(3.5 * SR) // 512)])
        self.assertLessEqual(float(np.abs(out).max()), 1.0)
        self.assertLess(off_note_db(out[:, 0], CHORD), -35)               # the old tanh limiter gave about -13 dB

    def test_a_single_note_at_its_default_level_leaves_headroom(self):
        for wave_name in ("sine", "tri", "saw", "square"):
            peak = float(np.abs(audio.render(note("a4").s(wave_name), 1, 0.5, tail=0, limit=False)).max())
            self.assertLess(peak, 0.6, wave_name)


class TextureTests(unittest.TestCase):
    def test_saw_and_square_do_not_fold_high_harmonics_back_into_buzz(self):
        for kind in ("saw", "square"):
            x = audio._wave(kind, 1245.0, 1 << 16, SR)
            spec = np.abs(np.fft.rfft(x * np.blackman(len(x)))) ** 2
            f = np.fft.rfftfreq(len(x), 1 / SR)
            between = (f < 8000) & (np.abs(f / 1245.0 - np.round(f / 1245.0)) * 1245.0 > 15)
            self.assertLess(10 * np.log10(spec[between].sum() / spec.sum()), -40, kind)

    def test_the_reverb_tail_loses_its_highs_first_and_does_not_ring_hard(self):
        impulse = np.zeros(SR * 5)
        impulse[0] = 1.0
        h = audio._Reverb(SR, audio._size_to_feedback(0.9)).process(impulse)[:, 0]
        response = np.abs(np.fft.rfft(h))
        f = np.fft.rfftfreq(len(h), 1 / SR)
        self.assertLess(float(response[(f > 100) & (f < 4000)].max()), 7.0)    # no single tone boosted hugely (was 16x)

        def late_over_early(low, high):
            spec = np.fft.rfft(h)
            spec[(f < low) | (f > high)] = 0
            band = np.fft.irfft(spec, len(h))
            return float((band[SR:2 * SR] ** 2).sum() / (band[:SR] ** 2).sum())

        self.assertLess(late_over_early(6000, 12000), 0.4 * late_over_early(200, 1000))


class LevelTests(unittest.TestCase):
    def test_a_dense_sustained_wall_is_held_to_a_comfortable_average(self):
        wall = note("<[d3,a3,f4] [a#2,f3,d4]>").s("sine").attack(2).release(4).legato(1).gain(1.5)
        out = audio.render(wall, 8, 0.5)
        mono = out.mean(axis=1)
        windows = np.sqrt((mono[: len(mono) // 11025 * 11025].reshape(-1, 11025) ** 2).mean(axis=1))
        playing = windows[windows > 0.003]
        self.assertLessEqual(float(np.percentile(playing, 90)), audio.COMFORT * 1.05)

    def test_quiet_music_is_not_touched(self):
        quiet = note("c4").s("sine").gain(0.3)
        raw = audio.render(quiet, 2, 0.5, limit=False)
        np.testing.assert_allclose(audio.render(quiet, 2, 0.5), raw, atol=1e-6)

    def test_the_live_output_settles_down_too(self):
        mixer = audio.Mixer(SR)
        for freq in CHORD + [293.66, 233.08, 174.61]:
            mixer.add(0, {"s": "sine", "freq": freq, "gain": 1.5, "attack": 0.1}, 20.0)
        out = np.concatenate([mixer.process(512) for _ in range(int(14 * SR) // 512)])
        late = out[-3 * SR:, 0]
        self.assertLess(float(np.sqrt((late ** 2).mean())), audio.COMFORT * 1.3)


class BrightnessTests(unittest.TestCase):
    @staticmethod
    def share_above(x, hz):
        x = np.pad(x, (0, max(0, (1 << 15) - len(x))))[: 1 << 15]
        spec = np.abs(np.fft.rfft(x * np.blackman(len(x)))) ** 2
        return float(spec[np.fft.rfftfreq(len(x), 1 / SR) > hz].sum() / spec.sum())

    def test_drum_noise_is_not_all_treble(self):
        for name in ("hh", "oh", "sn", "cp"):
            x = audio.render_voice({"s": name}, 1.0)[:, 0].astype(float)
            self.assertLess(self.share_above(x, 10000), 0.5, name)           # it was about 0.95

    def test_high_saw_and_square_notes_are_not_shrill(self):
        for name in ("saw", "square"):
            x = audio.render_voice({"s": name, "note": 81, "legato": 1}, 1.5)[2000:, 0].astype(float)
            self.assertLess(self.share_above(x, 6000), 0.02, name)           # it was about 0.05

    def test_an_explicit_lpf_still_opens_the_sound_up(self):
        dull = audio.render_voice({"s": "saw", "note": 81, "legato": 1}, 1.5)[2000:, 0].astype(float)
        open_ = audio.render_voice({"s": "saw", "note": 81, "legato": 1, "cutoff": 16000}, 1.5)[2000:, 0].astype(float)
        self.assertGreater(self.share_above(open_, 6000), 3 * self.share_above(dull, 6000))


class StandInTests(unittest.TestCase):
    def test_an_instrument_that_needs_a_soundfont_says_so_once(self):
        audio._WARNED.clear()
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            audio._tone.cache_clear()
            audio.render(note("c4 e4 g4").s("gm_music_box"), 1, 1.0, tail=0)
        self.assertEqual(said.getvalue().count("gm_music_box needs a soundfont"), 1)

    def test_the_browser_console_names_the_stand_ins(self):
        import tempfile
        from pathlib import Path

        from pytidal import web
        from pytidal.repl import build_namespace
        from pytidal.scheduler import ListSink, Scheduler

        song = Path(tempfile.mkdtemp()) / "a.py"
        song.write_text("", encoding="utf-8")
        sched = Scheduler(ListSink())
        gui = web.Gui(sched, build_namespace(sched), str(song), port=0)
        gui.start()
        try:
            result = gui.run("d1(note('c4').s('gm_viola'))")
            self.assertIn("gm_viola", result["output"])
            self.assertNotIn("stand-in", gui.run("d1(s('bd'))")["output"])
        finally:
            gui.stop()


if __name__ == "__main__":
    unittest.main()
