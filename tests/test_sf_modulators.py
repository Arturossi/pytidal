"""SoundFont modulation: vibrato and modulation LFOs, the modulation envelope, and filter resonance."""
import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from sf2_builder import FILTER_FC, SAMPLE_MODES, SF2Builder, V_ATTACK, V_DECAY, V_HOLD, V_SUSTAIN, sine_cycle
from pytidal.sf2 import SoundFont

SR = 44100
LOOP = {SAMPLE_MODES: 1}
NO_ATTACK = {V_ATTACK: -12000, V_HOLD: -12000, V_DECAY: 3600, V_SUSTAIN: 0}     # the volume envelope stays out of the way
VIB_DEPTH, VIB_FREQ, MOD_ENV_PITCH, MOD_ENV_FILTER, MOD_LFO_VOL, MOD_LFO_FREQ, FILTER_Q = 6, 24, 7, 11, 13, 22, 9
ENV_ATTACK, ENV_DECAY, ENV_SUSTAIN = 26, 28, 29


def tc(seconds):
    return int(round(1200 * np.log2(seconds)))


def hz_to_cents(hz):
    return int(round(1200 * np.log2(hz / 8.176)))


def build():
    b = SF2Builder("Modulation Test")
    sine = b.add_sample("sine", sine_cycle(100, 20000), rate=44000, root=69, loop=(0, 100))        # 440 Hz
    saw = b.add_sample("saw", np.linspace(-20000, 20000, 100).astype(np.int16), rate=44000, root=69, loop=(0, 100))
    inst = lambda name, gens, sample=sine: b.add_instrument(name, [{"sample": sample, "gens": {**LOOP, **NO_ATTACK, **gens}}])
    presets = {
        "plain": (0, {}),
        "vibrato": (1, {VIB_DEPTH: 100, VIB_FREQ: hz_to_cents(5)}),
        "env_pitch": (2, {MOD_ENV_PITCH: 1200, ENV_ATTACK: -12000, ENV_DECAY: tc(0.3), ENV_SUSTAIN: 1000}),
        "tremolo": (4, {MOD_LFO_VOL: 200, MOD_LFO_FREQ: hz_to_cents(5)}),
    }
    for name, (program, gens) in presets.items():
        b.add_preset(name, program, [{"instrument": inst(name, gens)}])
    saw_inst = lambda name, gens: b.add_instrument(name, [{"sample": saw, "gens": {**LOOP, **NO_ATTACK, **gens}}])
    b.add_preset("env_filter", 3, [{"instrument": saw_inst("ef", {FILTER_FC: 6000, MOD_ENV_FILTER: 6000, ENV_ATTACK: -12000,
                                                                   ENV_DECAY: tc(0.3), ENV_SUSTAIN: 1000})}])
    b.add_preset("resonant", 5, [{"instrument": saw_inst("q", {FILTER_FC: 7200, FILTER_Q: 300})}])
    b.add_preset("not_resonant", 6, [{"instrument": saw_inst("nq", {FILTER_FC: 7200})}])
    path = os.path.join(tempfile.mkdtemp(), "mods.sf2")
    b.save(path)
    return SoundFont.load(path)


def mono(v):
    return v[:, 0] + v[:, 1]


def dominant(x):
    x = np.asarray(x, dtype=np.float64)
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)), n=len(x) * 8))
    return float(np.argmax(spec)) * SR / (len(x) * 8)


def rms(x):
    return float(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)))


def window(x, t, length=0.05):
    return x[int(t * SR): int((t + length) * SR)]


class ModulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.font = build()

    def play(self, program, seconds=1.0, key=69):
        return mono(self.font.render(program, key, 127, seconds, SR))

    def test_a_font_without_modulation_is_a_steady_tone(self):
        x = self.play(0)
        pitches = [dominant(window(x, t)) for t in (0.1, 0.2, 0.3, 0.4, 0.5)]
        self.assertLess(max(pitches) - min(pitches), 4)

    def test_the_vibrato_lfo_wobbles_the_pitch(self):
        x = self.play(1)
        pitches = [dominant(window(x, t, 0.04)) for t in np.arange(0.05, 0.6, 0.025)]
        cents = 1200 * np.log2(np.array(pitches) / 440.0)
        self.assertGreater(cents.max() - cents.min(), 120)         # about +-100 cents
        self.assertLess(abs(float(np.mean(cents))), 40)            # centred on the note

    def test_the_modulation_envelope_bends_the_pitch_down_to_the_note(self):
        x = self.play(2)
        early, late = dominant(window(x, 0.0, 0.03)), dominant(window(x, 0.5, 0.2))
        self.assertGreater(early, 700)                              # starts an octave up (880 Hz), falling
        self.assertAlmostEqual(late, 440, delta=6)

    def test_the_modulation_envelope_opens_the_filter(self):
        x = self.play(3)
        high = lambda seg: rms(np.fft.irfft(np.where(np.fft.rfftfreq(len(seg), 1 / SR) > 2000, np.fft.rfft(seg), 0), len(seg)))
        early, late = high(window(x, 0.0, 0.1)), high(window(x, 0.6, 0.1))
        self.assertGreater(early, 3 * late)

    def test_the_modulation_lfo_can_move_the_volume(self):
        x = self.play(4)
        levels = [rms(window(x, t, 0.02)) for t in np.arange(0.05, 0.6, 0.02)]
        self.assertGreater(max(levels) / max(min(levels), 1e-9), 3)

    def test_resonance_puts_a_peak_at_the_cutoff(self):
        n = SR // 2

        def near(x):                                                # strongest component between 480 and 580 Hz
            seg = x[SR // 5: SR // 5 + n] * np.hanning(n)
            return float(np.abs(np.fft.rfft(seg))[int(480 * n / SR): int(580 * n / SR)].max())

        a, b = self.play(5, key=45), self.play(6, key=45)           # the note 45 (110 Hz): harmonic 5 sits at 550 Hz
        self.assertGreater(near(a), 2.0 * near(b))
        self.assertTrue(np.isfinite(a).all())

    def test_pitch_modulation_does_not_change_the_length_or_break_looped_notes(self):
        for program in (1, 2, 3, 4):
            v = self.font.render(program, 69, 100, 2.0, SR)
            self.assertTrue(np.isfinite(v).all())
            self.assertGreater(len(v), 2 * SR)
            self.assertGreater(rms(v[int(1.5 * SR): int(1.9 * SR)]), 0.0 if program == 2 else 1e-6)


if __name__ == "__main__":
    unittest.main()
