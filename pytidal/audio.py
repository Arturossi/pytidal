"""The built-in synth (numpy only), the effects bus, offline rendering, and the live audio sinks.

**Sounds**

=============  ======================================================================================================
drums          ``bd sn hh oh cp rim`` (and with a soundfont ``lt mt ht cr rd cb ph tamb shaker clave gm_drums``)
oscillators    ``sine saw square tri noise`` (pitch from ``note``, ``n`` or ``freq``)
instruments    ``gm_*`` names: with a soundfont (see :func:`set_soundfont`) the real samples, otherwise additive/FM
               *approximations* (``gm_celesta``, ``gm_violin``, ...); any other ``gm_*`` name falls back to a soft
               organ-like tone
your own       registered with :func:`~pytidal.samples.samples`
=============  ======================================================================================================

**Controls**: ``gain`` (a squared curve, like Strudel), ``pan``, ``cutoff``/``hcutoff``, the envelope (``attack``,
``decay``, ``sustain``, ``release``, ``legato``), ``fm``/``fmh``, and the effects ``room``, ``delay``, ``shape``,
``crush``, ``chorus``, ``phaser``, ``flanger``, the dynamics and more: see :data:`~pytidal.controls.CONTROL_DOCS`.

There are two ways to use it: :func:`render` writes a pattern into an array in one go (for files), and a *sink*
(:class:`LiveAudioSink`, :class:`PulseSink`) plays notes from the scheduler in real time through a :class:`Mixer`.

Examples
--------
>>> from pytidal import s
>>> from pytidal.audio import render
>>> audio = render(s("bd sn"), cycles=1, cps=1.0)
>>> audio.shape[1], str(audio.dtype), float(abs(audio).max()) > 0.1
(2, 'float32', True)
"""
from __future__ import annotations

import functools
import math
import os
import subprocess
import sys
import shutil
import struct
import tempfile
import threading
import wave
import zlib

import numpy as np

from .controls import as_params, is_control_only, midi_to_freq

SR = 44100
BLOCK = 512
RENDER_BLOCK = 2048  # offline renders: bigger blocks, far fewer Python steps, the same samples (to float rounding)
MASTER = 1.25  # overall output level; 3.0 drove ordinary chords far over full scale, which the limiter turned into distortion
COMFORT = 10 ** (-20 / 20)       # -20 dBFS: sustained, dense music is turned down to this average level
CEILING = 10 ** (-1 / 20)      # -1 dBFS: the highest sample a render or the live output should reach
_local = threading.local()


class _NoiseSource:
    """Per-thread random generator (numpy generators must not be shared between threads)."""

    def reseed(self, seed: int) -> None:
        """Make the next noise this thread draws reproducible (renders come out bit-identical)."""
        _local.g = np.random.default_rng(seed)

    def uniform(self, lo, hi, n):
        g = getattr(_local, "g", None)
        if g is None:
            g = _local.g = np.random.default_rng()
        return g.uniform(lo, hi, n)


_RNG = _NoiseSource()

DRUMS = ("bd", "sn", "hh", "oh", "cp", "rim")
DRUM_ALIASES = {"sd": "sn", "snare": "sn", "ch": "hh", "clap": "cp", "kick": "bd", "hat": "hh",
                "openhat": "oh"}
WAVES = {"sine": "sine", "sin": "sine", "saw": "saw", "sawtooth": "saw", "square": "square",
         "sqr": "square", "pulse": "square", "tri": "tri", "triangle": "tri", "noise": "noise",
         "white": "noise"}

# additive partials: (frequency ratio, amplitude, decay rate per second)
_BELLS = {
    "gm_celesta": ([(1, 1.0, 3.0), (2, 0.2, 5.0), (4, 0.35, 7.0), (5.93, 0.12, 12.0)], None),
    "gm_glockenspiel": ([(1, 1.0, 2.5), (2.76, 0.5, 4.0), (5.4, 0.3, 6.0), (8.9, 0.15, 9.0)], None),
    "gm_vibraphone": ([(1, 1.0, 1.6), (4, 0.3, 4.0), (10, 0.08, 8.0)], (5.0, 0.35)),  # (tremolo Hz, depth)
}
INSTRUMENT_NAMES = tuple(_BELLS) + ("gm_acoustic_bass", "gm_cello", "gm_violin", "gm_choir_aahs")

_OSC_ENV = (0.001, 0.05, 0.6, 0.01)    # attack, decay, sustain, release when none are given
_GM_ENV = (0.002, 0.001, 1.0, 0.3)


def _t(n: int, sr: int) -> np.ndarray:
    return np.arange(n) / sr


# ---- oscillators and instruments ---------------------------------------------------------------------------
def _wave(kind: str, freq: float, n: int, sr: int, fm: float = 0.0, fmh: float = 1.0) -> np.ndarray:
    t = _t(n, sr)
    if kind == "noise":
        return _RNG.uniform(-1, 1, n)
    if kind == "sine":
        phase = 2 * np.pi * freq * t
        if fm:
            phase = phase + fm * np.sin(2 * np.pi * freq * fmh * t)
        return np.sin(phase)
    phase = (freq * t) % 1.0
    step = min(freq / sr, 0.49)
    if kind == "saw":
        return 2 * phase - 1 - _blep(phase, step)
    if kind == "square":
        return np.where(phase < 0.5, 1.0, -1.0) + _blep(phase, step) - _blep((phase + 0.5) % 1.0, step)
    return 4 * np.abs(phase - 0.5) - 1  # tri (its corners alias far less than a jump does)


def _blep(phase: np.ndarray, step: float) -> np.ndarray:
    """Round off the jump of a saw or square wave (PolyBLEP).

    A hard jump contains frequencies far above half the sample rate; they fold back as tones that belong to no note, heard as
    a gritty buzz. This adds a short polynomial correction to the one or two samples on each side of the jump.
    """
    out = np.zeros_like(phase)
    after = phase < step
    x = phase[after] / step
    out[after] = 2 * x - x * x - 1
    before = phase > 1 - step
    x = (phase[before] - 1) / step
    out[before] = x * x + 2 * x + 1
    return out


def _partials(freq: float, n: int, sr: int, parts, tremolo=None) -> np.ndarray:
    t = _t(n, sr)
    out = np.zeros(n)
    for ratio, amp, decay in parts:
        f = freq * ratio
        if f >= sr * 0.45:
            continue
        out += amp * np.sin(2 * np.pi * f * t) * np.exp(-t * decay)
    if tremolo:
        rate, depth = tremolo
        out *= 1 - depth * 0.5 * (1 + np.sin(2 * np.pi * rate * t))
    return out / sum(p[1] for p in parts) * 0.8


def _pluck(freq: float, n: int, sr: int) -> np.ndarray:
    t = _t(n, sr)
    amps = [1, 0.7, 0.45, 0.3, 0.2, 0.12, 0.08, 0.05]
    out = np.zeros(n)
    for h, a in enumerate(amps, start=1):
        f = freq * h
        if f >= sr * 0.45:
            break
        out += a * np.sin(2 * np.pi * f * t) * np.exp(-t * (1.6 + 1.2 * h))
    return out * 0.7


def _bowed(freq: float, n: int, sr: int, harmonics: int, rolloff: float, vib_depth: float,
           vib_rate: float = 5.2) -> np.ndarray:
    t = _t(n, sr)
    vib = 1 + vib_depth * np.sin(2 * np.pi * vib_rate * t) * np.clip((t - 0.25) / 0.5, 0, 1)
    phase = 2 * np.pi * np.cumsum(freq * vib) / sr
    ph = (phase % (2 * np.pi)).astype(np.float32)  # float32 sines are ~2x faster; precision is plenty
    out = np.zeros(n, dtype=np.float32)
    for h in range(1, harmonics + 1):
        if freq * h >= sr * 0.45:
            break
        out += np.sin(h * ph) * np.float32(1 / h ** rolloff)
    out += np.float32(0.0015) * _RNG.uniform(-1, 1, n).astype(np.float32)  # a touch of bow noise, well under the tone
    return out * np.float32(0.45)


def _choir(freq: float, n: int, sr: int) -> np.ndarray:
    out = np.zeros(n)
    for cents in (-9, 0, 9):
        out += _bowed(freq * 2 ** (cents / 1200), n, sr, 10, 1.4, 0.004, 4.6 + cents * 0.02)
    spec = np.fft.rfft(out)
    f = np.fft.rfftfreq(n, 1 / sr)
    formants = 0.25 + np.exp(-((f - 750) / 220) ** 2) + 0.7 * np.exp(-((f - 1150) / 260) ** 2)
    spec *= formants / np.sqrt(1 + (f / 2800) ** 4)
    return np.fft.irfft(spec, n) * 0.6


def _instrument(name: str, freq: float, n: int, sr: int) -> np.ndarray:
    if name in _BELLS:
        parts, trem = _BELLS[name]
        return _partials(freq, n, sr, parts, trem)
    if name == "gm_acoustic_bass":
        return _pluck(freq, n, sr)
    if name == "gm_cello":
        return _bowed(freq, n, sr, 14, 1.3, 0.003)
    if name == "gm_violin":
        return _bowed(freq, n, sr, 16, 1.25, 0.006, 5.8)
    if name == "gm_choir_aahs":
        return _choir(freq, n, sr)
    # no approximation for this gm_* name: a plain, mellow tone with a gentle start, and say so once
    _warn_fallback(name)
    return _partials(freq, n, sr, [(1, 1.0, 0.0), (2, 0.25, 0.3), (3, 0.08, 0.6)]) * np.clip(_t(n, sr) / 0.02, 0, 1) * 0.7


_WARNED: set = set()


def _warn_fallback(name: str) -> None:
    if name not in _WARNED:
        _WARNED.add(name)
        print(f"[pytidal] {name} needs a soundfont: playing a plain tone instead. "
              f"Load one with soundfont('file.sf2') or --soundfont, or use one of the built-in sounds.")


# ---- drums ------------------------------------------------------------------------------------------------
def _highpassish(x: np.ndarray) -> np.ndarray:
    return np.diff(x, prepend=0.0)


def _noise_band(n: int, sr: int, low: float, high: float) -> np.ndarray:
    """White noise kept between two frequencies, as loud as unfiltered noise would have been at the same peak level.

    Noise that is only differentiated (the old hats and snare) has most of its energy above 10 kHz, which is what makes a
    hi-hat hiss and a snare sting. A real hat sits mostly between about 5 and 10 kHz, a snare's rattle lower still.
    """
    noise = _RNG.uniform(-1, 1, n)
    band = _filter(noise, sr, high, low)
    return band / max(float(band.std()) / float(noise.std()), 1e-6) * 0.7


def _drum(name: str, sr: int) -> np.ndarray:
    if name == "bd":
        t = _t(int(0.45 * sr), sr)
        freq = 45 + 105 * np.exp(-t * 28)
        phase = 2 * np.pi * np.cumsum(freq) / sr
        return np.sin(phase) * np.exp(-t * 9) * 1.2
    if name == "sn":
        t = _t(int(0.25 * sr), sr)
        tone = np.sin(2 * np.pi * 185 * t) * np.exp(-t * 30)
        noise = _noise_band(len(t), sr, 1500, 6500) * np.exp(-t * 22)
        return 0.6 * tone + 0.7 * noise
    if name in ("hh", "oh"):
        decay = 70 if name == "hh" else 12
        t = _t(int((0.08 if name == "hh" else 0.4) * sr), sr)
        return _noise_band(len(t), sr, 4500, 9000) * np.exp(-t * decay) * 0.5
    if name == "cp":
        t = _t(int(0.3 * sr), sr)
        noise = _noise_band(len(t), sr, 1200, 7500)
        env = np.exp(-t * 18)
        for k in range(3):  # three quick bursts
            env += np.where((t > 0.012 * (k + 1)) & (t < 0.012 * (k + 1) + 0.008), 1.0, 0.0)
        return noise * np.clip(env, 0, 1.2) * 0.45
    if name == "rim":
        t = _t(int(0.05 * sr), sr)
        return np.sin(2 * np.pi * 1700 * t) * np.exp(-t * 90) * 0.8
    raise KeyError(name)


# ---- envelope, filters, voice -----------------------------------------------------------------------------
def _adsr_values(params: dict, default: tuple) -> tuple:
    a, d, s, r = (params.get(k) for k in ("attack", "decay", "sustain", "release"))
    if a is None and d is None and s is None and r is None:
        return default
    a = 0.001 if a is None else float(a)
    dd = 0.001 if d is None else float(d)
    s = (1.0 if d is None else 0.0) if s is None else float(s)
    r = 0.01 if r is None else float(r)
    return a, dd, s, r


def adsr(n: int, gate: int, a: float, d: float, s: float, r: float, sr: int = SR) -> np.ndarray:
    """A linear attack-decay-sustain-release envelope.

    Parameters
    ----------
    n : int
        The length in samples.
    gate : int
        The sample at which the key is released.
    a, d, s, r : float
        Attack, decay and release in seconds, sustain as a level from 0 to 1.
    sr : int, default 44100
        The sample rate in hertz.

    Returns
    -------
    numpy.ndarray
        ``n`` values from 0 to 1: rising during the attack, falling to the sustain level during the decay, held until
        ``gate``, then fading to 0 over the release.

    Examples
    --------
    >>> from pytidal.audio import adsr
    >>> env = adsr(1000, 500, a=0.001, d=0.001, s=0.5, r=0.005, sr=44100)
    >>> round(float(env[300]), 2), round(float(env[-1]), 2)
    (0.5, 0.0)
    """
    t = _t(n, sr)
    g = gate / sr
    rise = np.clip(t / max(a, 1e-5), 0, 1)
    fall = 1 - (1 - s) * np.clip((t - a) / max(d, 1e-5), 0, 1)
    env = np.where(t < a, rise, fall)
    at_gate = 1 - (1 - s) * min(max((g - a) / max(d, 1e-5), 0), 1) if g >= a else g / max(a, 1e-5)
    release = at_gate * np.clip(1 - (t - g) / max(r, 1e-5), 0, 1)
    return np.where(t < g, env, release)


def _filter(x: np.ndarray, sr: int, cutoff, hcutoff) -> np.ndarray:
    if not cutoff and not hcutoff:
        return x
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / sr)
    if cutoff:
        spec = spec / np.sqrt(1 + (f / float(cutoff)) ** 4)
    if hcutoff:
        spec = spec * (1 / np.sqrt(1 + (float(hcutoff) / np.maximum(f, 1e-9)) ** 4))
    return np.fft.irfft(spec, len(x))


def _pitch(params: dict) -> float:
    if "freq" in params:
        return float(params["freq"])
    note = params.get("note", params.get("n", 48))
    return midi_to_freq(float(note))


def _num(x):
    return float(x) if x else None


# vowel formants (Hz) for a male voice, from published acoustic-phonetics averages
_VOWELS = {
    "a": (730, 1090, 2440), "e": (530, 1840, 2480), "i": (270, 2290, 3010),
    "o": (570, 840, 2410), "u": (300, 870, 2240),
}
_FORMANT_GAINS = (1.0, 0.6, 0.3)


def _vowel(x: np.ndarray, name, sr: int) -> np.ndarray:
    """Shape the sound like a spoken vowel (a e i o u) with three resonant peaks."""
    formants = _VOWELS.get(str(name).lower()[:1])
    if formants is None or len(x) < 16:
        return x
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / sr)
    curve = np.full_like(f, 0.02)
    for centre, amp in zip(formants, _FORMANT_GAINS):
        curve += amp * np.exp(-0.5 * ((f - centre) / (centre * 0.12)) ** 2)
    y = np.fft.irfft(spec * curve, len(x))
    before, after = float(np.sqrt(np.mean(x ** 2))), float(np.sqrt(np.mean(y ** 2)))
    return y * min(before / after, 8.0) if after > 1e-12 else y   # keep roughly the same loudness


def _phaser(x: np.ndarray, rate: float, depth: float, centre: float, sweep: float, sr: int,
            stages: int = 4) -> np.ndarray:
    """Sweeping notches: mix the sound with an all-pass-shifted copy of itself while the all-pass
    corner frequency moves up and down. Done frame by frame in the frequency domain."""
    n = len(x)
    if n < 16 or depth <= 0:
        return x
    frame, hop = 1024, 512
    window = np.sqrt(0.5 - 0.5 * np.cos(2 * np.pi * np.arange(frame) / frame))   # sqrt of periodic Hann
    padded = np.concatenate([np.zeros(hop), x, np.zeros(frame + hop)])
    frames = np.lib.stride_tricks.sliding_window_view(padded, frame)[::hop]
    spec = np.fft.rfft(frames * window, axis=1)
    freqs = np.fft.rfftfreq(frame, 1 / sr)
    t_mid = (np.arange(len(frames)) * hop + frame / 2 - hop) / sr
    corner = np.maximum(80.0, centre + 0.5 * sweep * np.sin(2 * np.pi * rate * t_mid))
    phase = -2 * stages * np.arctan(freqs[None, :] / corner[:, None])
    mix = min(max(depth, 0.0), 1.0)
    out_spec = spec * (1 - 0.5 * mix) + spec * np.exp(1j * phase) * (0.5 * mix)
    pieces = np.fft.irfft(out_spec, frame, axis=1) * window
    out = np.zeros(len(padded))
    for i, piece in enumerate(pieces):
        out[i * hop: i * hop + frame] += piece
    return out[hop: hop + n]


def _chorus(stereo: np.ndarray, amount: float, rate: float, depth: float, sr: int) -> np.ndarray:
    """Thicken the sound with slowly wobbling delayed copies, opposite wobble in each ear."""
    n = len(stereo)
    t = np.arange(n, dtype=np.float64)
    base, excursion = 0.010 * sr, (0.002 + 0.006 * min(max(depth, 0.0), 1.0)) * sr
    out = np.empty_like(stereo, dtype=np.float64)
    for ch, offset in ((0, 0.0), (1, math.pi)):
        delay = base + excursion * np.sin(2 * np.pi * rate * t / sr + offset)
        wet = np.interp(t - delay, t, stereo[:, ch], left=0.0)
        out[:, ch] = stereo[:, ch] + amount * wet
    return out / math.sqrt(1 + amount ** 2)


def _stft_apply(x: np.ndarray, response, sr: int, frame: int = 1024) -> np.ndarray:
    """Filter x with a response that changes over time.

    `response(freqs, t_mid)` returns a (frames, bins) multiplier: one row per analysis frame,
    where t_mid is the time (seconds) of each frame's centre.
    """
    n = len(x)
    hop = frame // 2
    window = np.sqrt(0.5 - 0.5 * np.cos(2 * np.pi * np.arange(frame) / frame))
    padded = np.concatenate([np.zeros(hop), x, np.zeros(frame + hop)])
    frames = np.lib.stride_tricks.sliding_window_view(padded, frame)[::hop]
    spec = np.fft.rfft(frames * window, axis=1)
    freqs = np.fft.rfftfreq(frame, 1 / sr)
    t_mid = (np.arange(len(frames)) * hop + frame / 2 - hop) / sr
    pieces = np.fft.irfft(spec * response(freqs, t_mid), frame, axis=1) * window
    out = np.zeros(len(padded))
    for i, piece in enumerate(pieces):
        out[i * hop: i * hop + frame] += piece
    return out[hop: hop + n]


def _swept_lowpass(x: np.ndarray, params: dict, gate: int, sr: int, t0: float = 0.0) -> np.ndarray:
    """Lowpass whose cutoff moves over the note.

    cutoff (default 500 Hz) is the resting value. `lpenv` opens it by that many octaves at the start of
    the note and lets it fall back following an envelope (lpattack, lpdecay, lpsustain, lprelease);
    `lplfo` (Hz) wobbles it by `lplfodepth` octaves (default 1) either side.
    """
    n = len(x)
    base = float(params.get("cutoff") or 500)
    env_depth = float(params.get("lpenv") or 0)
    rate = float(params.get("lplfo") or 0)
    lfo_depth = params.get("lplfodepth")
    lfo_depth = 1.0 if lfo_depth is None else float(lfo_depth)
    env = None
    if env_depth:
        pick = lambda key, default: default if params.get(key) is None else float(params[key])
        env = adsr(n, min(max(gate, 0), n), pick("lpattack", 0.005), pick("lpdecay", 0.2),
                   pick("lpsustain", 0.0), pick("lprelease", 0.1), sr)

    def response(freqs, t_mid):
        octaves = np.zeros(len(t_mid))
        if env is not None:
            octaves += env_depth * env[np.clip((t_mid * sr).astype(int), 0, n - 1)]
        if rate:
            octaves += lfo_depth * np.sin(2 * np.pi * rate * (t_mid + t0))
        corner = np.clip(base * 2.0 ** octaves, 20.0, 0.49 * sr)
        return 1 / np.sqrt(1 + (freqs[None, :] / corner[:, None]) ** 4)

    return _stft_apply(x, response, sr)


def _read_at(x: np.ndarray, position: np.ndarray) -> np.ndarray:
    """Read a buffer at fractional sample positions (the basis of every pitch effect here)."""
    return np.interp(position, np.arange(len(x)), x, right=0.0)


def _pitch_modulation(x: np.ndarray, params: dict, sr: int, t0: float = 0.0) -> np.ndarray:
    """vibrato (Hz, depth in cents, default 30) and penv (a pitch drop of that many semitones at the
    start of the note, fading over `pdecay` seconds, default 0.12)."""
    n = len(x)
    vib = float(params.get("vibrato") or 0)
    if vib > 0 and n > 2:
        cents = params.get("vibratodepth")
        k = math.log(2) * (30.0 if cents is None else float(cents)) / 1200
        w = 2 * np.pi * vib / sr
        i = np.arange(n)
        phi = t0 * sr                                           # lfosync: start part-way through the wave
        x = _read_at(x, i + (k / w) * (np.cos(w * phi) - np.cos(w * (i + phi))))   # integral of a 1 + k*sin speed change
    penv = float(params.get("penv") or 0)
    if penv and n > 2:
        tau = max(float(params.get("pdecay") or 0.12), 1e-3) / 3
        ratio = 2.0 ** (penv / 12 * np.exp(-(np.arange(n) / sr) / tau))
        x = _read_at(x, np.cumsum(ratio) - ratio[0])
    return x


def _modulation(x: np.ndarray, params: dict, sr: int, gate: int | None = None) -> np.ndarray:
    """Per-voice pitch effects, swept filter, vowel, phaser and tremolo (mono, before panning)."""
    t0 = float(params.get("_t0") or 0) if params.get("lfosync") else 0.0      # lfosync: LFOs run on the song clock
    x = _pitch_modulation(x, params, sr, t0)
    if params.get("lpenv") or params.get("lplfo"):
        x = _swept_lowpass(x, params, len(x) if gate is None else gate, sr, t0)
    if params.get("vowel"):
        x = _vowel(x, params["vowel"], sr)
    rate = float(params.get("phaser") or 0)
    if rate > 0:
        depth = params.get("phaserdepth")
        x = _phaser(x, rate, 0.75 if depth is None else float(depth),
                    float(params.get("phasercenter") or 1000), float(params.get("phasersweep") or 1500), sr)
    trem = float(params.get("tremolo") or 0)
    if trem > 0:
        depth = params.get("tremolodepth")
        depth = min(max(0.5 if depth is None else float(depth), 0.0), 1.0)
        x = x * (1 - depth * 0.5 * (1 - np.cos(2 * np.pi * trem * (np.arange(len(x)) / sr + t0))))
    flange = float(params.get("flanger") or 0)
    if flange > 0:
        x = _flanger(x, flange, params, sr, t0)
    ring = float(params.get("ring") or 0)
    if ring > 0:
        depth = params.get("ringdepth")
        depth = min(max(1.0 if depth is None else float(depth), 0.0), 1.0)
        x = x * ((1 - depth) + depth * np.sin(2 * np.pi * ring * (np.arange(len(x)) / sr + t0)))
    return x


def _flanger(x: np.ndarray, rate: float, params: dict, sr: int, t0: float = 0.0) -> np.ndarray:
    """A short delay (flangerdelay ms, default 2) swept by an LFO (rate Hz, flangerdepth 0..1, default 0.8), mixed back
    with the sound; flangerfeedback (0..0.95, default 0.4) adds the repeats that give the jet-plane colour."""
    n = len(x)
    if n < 4:
        return x
    base = float(params.get("flangerdelay") or 2.0)
    depth = params.get("flangerdepth")
    depth = min(max(0.8 if depth is None else float(depth), 0.0), 1.0)
    fb = params.get("flangerfeedback")
    fb = min(max(0.4 if fb is None else float(fb), 0.0), 0.95)
    i = np.arange(n)
    delay = base * 1e-3 * sr * (1 + depth * np.sin(2 * np.pi * rate * (i / sr + t0)))     # in samples
    out = x.astype(np.float64).copy()
    for k in range(1, 4):                                    # the sound, then its first three repeats
        out += fb ** (k - 1) * _read_at(x, i - k * delay)
    return out * 0.6


def glide(x: np.ndarray, accelerate: float, duration: float, sr: int = SR) -> np.ndarray:
    """Make a sound speed up or slow down while it plays: a pitch slide.

    Parameters
    ----------
    x : numpy.ndarray
        The sound, mono ``(n,)`` or stereo ``(n, 2)``.
    accelerate : float
        How much the playback speed changes over ``duration``: the speed rises in a straight line from 1 to
        ``1 + accelerate`` (``1`` ends an octave up, ``-0.5`` ends an octave down) and then stays there.
    duration : float
        The time in seconds that the change takes, usually the length of the note.
    sr : int, default 44100
        The sample rate in hertz.

    Returns
    -------
    numpy.ndarray
        The glided sound; it is shorter when it speeds up and longer when it slows down, as with ``speed``.

    Examples
    --------
    >>> import numpy as np
    >>> from pytidal.audio import glide
    >>> x = np.arange(1000, dtype=float)
    >>> len(glide(x, 0.0, 0.01, 1000)), len(glide(x, 1.0, 0.1, 1000)) < 1000, len(glide(x, -0.5, 0.1, 1000)) > 1000
    (1000, True, True)
    """
    if not accelerate or len(x) < 2:
        return x
    ramp = max(duration * sr, 1.0)
    k = np.arange(min(len(x) * 20, int(len(x) / 0.05) + 1))
    rates = np.maximum(1.0 + accelerate * np.minimum(k / ramp, 1.0), 0.05)
    pos = np.cumsum(rates) - rates[0]
    pos = pos[pos < len(x) - 1]
    grid = np.arange(len(x))
    if x.ndim == 1:
        return np.interp(pos, grid, x).astype(np.float32)
    return np.stack([np.interp(pos, grid, x[:, c]) for c in range(x.shape[1])], axis=1).astype(np.float32)


def _resample(x: np.ndarray, speed: float) -> np.ndarray:
    """Play a buffer faster (speed > 1, higher and shorter) or slower; negative plays it backwards."""
    if speed == 0:
        return x
    if speed < 0:
        x = x[::-1]
    if abs(speed) == 1:
        return x
    pos = np.arange(0, len(x) - 1, abs(speed))
    return np.interp(pos, np.arange(len(x)), x)


def _distortion(x: np.ndarray, params: dict) -> np.ndarray:
    """Lo-fi and drive controls: coarse (sample-rate reduction), crush (bit depth), shape (waveshaper)."""
    coarse = int(params.get("coarse") or 0)
    if coarse > 1:
        x = np.repeat(x[::coarse], coarse)[: len(x)]
    crush = params.get("crush")
    if crush:
        levels = 2.0 ** (max(float(crush), 1.0) - 1)
        x = np.round(x * levels) / levels
    shape = params.get("shape")
    if shape:
        k = 2 * min(float(shape), 0.99) / (1 - min(float(shape), 0.99))
        x = (1 + k) * x / (1 + k * np.abs(x))
    return x


@functools.lru_cache(maxsize=160)
def _tone(kind, freq, n, gate, a, d, s, r, fm, fmh, cutoff, hcutoff, sr) -> np.ndarray:
    """Pitched voice before gain/pan: oscillator or instrument, envelope and filters.

    Cached: songs repeat the same notes, and long pads/violins are the expensive part.
    """
    _RNG.reseed(zlib.crc32(repr((kind, freq, n, gate, a, d, s, r, fm, fmh, cutoff, hcutoff)).encode()))
    if kind in WAVES.values():
        sig = _wave(kind, freq, n, sr, fm, fmh) * 0.5
    else:
        sig = _instrument(kind, freq, n, sr)
    mono = _filter(sig * adsr(n, gate, a, d, s, r, sr), sr, cutoff, hcutoff).astype(np.float32)
    mono.flags.writeable = False
    return mono


# ---- soundfont (real instrument samples) ------------------------------------------------------------------------
_SF = {"font": None, "explicit": False, "env_done": False, "normalize": True, "stereo": True}


def set_soundfont(path, normalize=True, quiet: bool = False, stereo: bool = True):
    """Use a General MIDI soundfont for the ``gm_*`` sounds.

    Parameters
    ----------
    path : str, path-like or None
        The ``.sf2`` (or ``.sf3``) file; ``None`` goes back to the built-in synthesis.
    normalize : bool or str, default True
        Balance the loudness: ``True`` measures every instrument on the key that is played (some are much louder on some
        keys), ``"instrument"`` measures once on middle C, ``False`` leaves the font as it is.
    quiet : bool, default False
        Do not print the font's name.
    stereo : bool, default True
        Keep the left/right image of stereo-sampled instruments; ``False`` mixes every note to mono before panning.

    Returns
    -------
    SoundFont or None
        The loaded font (``None`` when ``path`` is ``None``).

    Raises
    ------
    SoundFontError
        If the file is missing or is not a SoundFont.
    """
    if path is None:
        _SF.update(font=None, explicit=True)
        return None
    from .sf2 import SoundFont       # imported on use, so `python -m pytidal.sf2` starts clean

    font = SoundFont.load(path)
    _SF.update(font=font, explicit=True, normalize=normalize, stereo=stereo)
    if not quiet:
        info = font.info
        print(f"[pytidal] soundfont: {info.get('name') or os.path.basename(str(path))} ({len(font.presets)} presets)"
              + (f" | {info['copyright']}" if info.get("copyright") else ""))
    return font


def get_soundfont():
    """The soundfont in use, if any.

    The ``PYTIDAL_SOUNDFONT`` environment variable (a path) is read once, the first time this is called.

    Returns
    -------
    SoundFont or None
        The font set by :func:`set_soundfont` or the environment, or ``None``.
    """
    if _SF["font"] is None and not _SF["explicit"] and not _SF["env_done"]:
        _SF["env_done"] = True
        path = os.environ.get("PYTIDAL_SOUNDFONT")
        if path:
            from .sf2 import SoundFontError

            try:
                set_soundfont(path)
                _SF["explicit"] = False
            except SoundFontError as err:
                print(f"[pytidal] PYTIDAL_SOUNDFONT ignored: {err}", file=sys.stderr)
    return _SF["font"]


def _midi_note(params: dict) -> float:
    if "freq" in params:
        return 69 + 12 * math.log2(max(float(params["freq"]), 1e-3) / 440.0)
    return float(params.get("note", params.get("n", 48)))


def _per_channel(fn, x: np.ndarray) -> np.ndarray:
    """Apply a mono effect to a mono signal (n,) or to each channel of a stereo one (n, 2)."""
    if x.ndim == 1:
        return fn(x)
    return np.stack([fn(x[:, 0]), fn(x[:, 1])], axis=1)


@functools.lru_cache(maxsize=160)
def _sf_tone(font, program, key, vel, gate_n, user_env, normalize, stereo, cutoff, hcutoff, sr, bank=0):
    """A soundfont note before gain/pan: the font's own envelope unless the song sets attack, decay, sustain
    or release, then loudness balancing and filters. Stereo (n, 2) if stereo=True, else mixed down to mono (n,).
    None if the font has nothing for the note. bank=128 is the drum bank: `key` then picks the drum."""
    voice = font.render(program, key, vel, gate_n / sr, sr, bank, tail=user_env[3] if user_env else None,
                        font_envelope=user_env is None)
    if voice is None:
        return None
    if not stereo:
        voice = (voice[:, 0] + voice[:, 1]) * np.float32(1 / math.sqrt(2))
    if user_env is not None:
        a, d, s, r = user_env
        env = adsr(len(voice), min(gate_n, len(voice)), a, d, s, r, sr).astype(np.float32)
        voice = voice * (env if voice.ndim == 1 else env[:, None])
    if normalize:
        per_key = bank == 128 or normalize is True or normalize == "key"
        voice = voice * np.float32(font.trim(program, bank, stereo=stereo,
                                             key=min(max(round(key), 0), 127) if per_key else 60))
    voice = np.asarray(_per_channel(lambda ch: _filter(ch, sr, cutoff, hcutoff), voice), dtype=np.float32)
    voice.flags.writeable = False
    return voice


def _soundfont_voice(name: str, params: dict, gate: float, sr: int, swept: bool):
    font = get_soundfont()
    if font is None:
        return None
    from .sf2 import gm_program

    bank = 0
    if params.get("program") is not None:                 # program(n) / bank(n): any preset of the font by number
        try:
            program, bank = int(params["program"]), int(params.get("bank") or 0)
        except (TypeError, ValueError):
            return None
    else:
        program = gm_program(name)
    if program is None or not font.has_program(program, bank):
        return None
    vel = max(1, int(round(min(max(float(params.get("velocity", 0.8) or 0.0), 0.0), 1.0) * 127)))
    return _sf_tone(font, program, round(_midi_note(params), 3), vel, max(1, int(gate * sr)),
                    _adsr_values(params, None), _SF["normalize"], _SF["stereo"],
                    None if swept else _num(params.get("cutoff")), _num(params.get("hcutoff")), sr, bank)


def _drum_key(name: str, params: dict):
    """The General MIDI percussion key a sound asks for from a soundfont kit, or None for an ordinary sound.

    The six built-in drums use the soundfont's kit once the song sets `kit(...)`; the other drum names
    (lt, mt, ht, cr, rd, cb, ph, tamb, shaker, clave) and gm_drums (with the key in note/n) always do."""
    from .sf2 import PIECES

    if name == "gm_drums":
        return int(round(_midi_note({k: v for k, v in params.items() if k != "freq"}))) if (
            "note" in params or "n" in params) else PIECES["bd"]
    if name in PIECES and (params.get("kit") is not None or name not in DRUMS):
        return PIECES[name]
    return None


def _kit_voice(key: int, params: dict, sr: int, swept: bool):
    """One drum hit from the soundfont's drum bank; None when no soundfont is loaded or it lacks that drum."""
    font = get_soundfont()
    if font is None:
        return None
    from .sf2 import kit_for

    kit = params.get("kit")
    program = kit_for(font, 0 if kit is None else kit)
    if program is None:
        return None
    vel = max(1, int(round(min(max(float(params.get("velocity", 0.8) or 0.0), 0.0), 1.0) * 127)))
    tone = _sf_tone(font, program, key, vel, 2 * sr, _adsr_values(params, None), _SF["normalize"], _SF["stereo"],
                    None if swept else _num(params.get("cutoff")), _num(params.get("hcutoff")), sr, 128)
    speed = float(params.get("speed", 1) or 1)
    if tone is not None and speed != 1:
        tone = _per_channel(lambda ch: _resample(ch, speed), tone)
    return tone


def _choke_class(params: dict):
    """What a hit cuts off: its `cut` group, or the soundfont exclusive class of a drum (hi-hats share one); else None."""
    cut = params.get("cut")
    if cut:
        try:
            return ("cut", int(cut))
        except (TypeError, ValueError):
            pass
    font = get_soundfont()
    if font is None:
        return None
    name = str(params.get("s", "")).lower()
    key = _drum_key(DRUM_ALIASES.get(name, name), params)
    if key is None:
        return None
    from .sf2 import kit_for

    kit = params.get("kit")
    program = kit_for(font, 0 if kit is None else kit)
    return (font.exclusive_class(program, key) or None) if program is not None else None


def render_voice(params: dict, duration: float, sr: int = SR) -> np.ndarray | None:
    """Render one note to audio.

    Parameters
    ----------
    params : dict
        The controls of the note (``s``, ``note``, ``gain``, ``cutoff``, ...).
    duration : float
        How long the note is held, in seconds (the release rings on after it).
    sr : int, default 44100
        The sample rate in hertz.

    Returns
    -------
    numpy.ndarray or None
        A stereo float32 array ``(frames, 2)``, or ``None`` for a sound this machine cannot make (an unknown name, or a
        soundfont-only drum with no soundfont loaded).
    """
    if is_control_only(params):                       # a MIDI message such as nrpn("10:64"): nothing to play
        return None
    name = str(params.get("s", "tri")).lower()
    name = DRUM_ALIASES.get(name, name)
    swept = bool(params.get("lpenv") or params.get("lplfo"))   # a moving cutoff replaces the fixed one
    from .samples import sample_voice

    own = sample_voice(str(params.get("s", "tri")).lower(), params, duration, sr)   # your own sounds come first,
    #                                                                                 even over the built-in drums
    drum_key = None if own is not None else _drum_key(name, params)
    kit_hit = _kit_voice(drum_key, params, sr, swept) if drum_key is not None else None
    if own is not None:
        name = "bd"
        mono = _per_channel(lambda ch: _filter(ch, sr, None if swept else params.get("cutoff"), params.get("hcutoff")), own)
    elif kit_hit is not None:
        name, mono = "bd", kit_hit            # from here on it is treated like any drum hit (plays out in full)
    elif name in DRUMS:
        mono = _resample(_drum(name, sr), float(params.get("speed", 1) or 1))
        mono = _filter(mono, sr, None if swept else params.get("cutoff"), params.get("hcutoff"))
    elif drum_key is not None:
        return None                           # a soundfont-only drum (gm_drums, lt, cr, ...) and no soundfont to play it
    else:
        gate = max(0.005, duration * float(params.get("legato", 1.0)))
        mono = _soundfont_voice(name, params, gate, sr, swept)       # real samples, when a soundfont is loaded
        if mono is None:
            if name in WAVES:
                kind, default_env = WAVES[name], _OSC_ENV
            elif name in INSTRUMENT_NAMES or name.startswith("gm_"):
                kind, default_env = name, _GM_ENV
            else:
                return None
            a, d, s, r = _adsr_values(params, default_env)
            n = min(int((gate + r) * sr) + 1, 30 * sr)
            mono = _tone(kind, round(_pitch(params), 4), n, min(int(gate * sr), n), a, d, s, r,
                         float(params.get("fm", 0) or 0), float(params.get("fmh", 1) or 1),
                         None if swept else (_num(params.get("cutoff")) or _SOFT_TOP), _num(params.get("hcutoff")), sr)
    if params.get("accelerate") and own is None:      # a pitch slide (your own samples do it in sample_voice)
        mono = glide(mono, float(params["accelerate"]), duration, sr)
    if params.get("reverse"):
        # play the sound backwards: trim to the note's length so the swell ends exactly where the note ends
        keep = int(duration * sr) if name not in DRUMS else len(mono)
        mono = mono[: max(1, min(keep, len(mono)))][::-1]
    gate_samples = len(mono) if name in DRUMS else min(int(gate * sr), len(mono))
    mono = _per_channel(lambda ch: _distortion(_modulation(ch, params, sr, gate_samples), params), mono)
    gain = max(float(params.get("gain", 1.0)), 0.0) ** 2  # squared gain curve, as in Strudel
    pan = min(max(float(params.get("pan", 0.5)), 0.0), 1.0)
    pan_rate = float(params.get("panlfo") or 0)
    if pan_rate > 0:   # auto-pan: the position swings around `pan` by pandepth (0..1, default 0.5) of the field
        pan_depth = params.get("pandepth")
        pan_depth = 0.5 if pan_depth is None else float(pan_depth)
        t0 = float(params.get("_t0") or 0) if params.get("lfosync") else 0.0
        pan = np.clip(pan + pan_depth * 0.5 * np.sin(2 * np.pi * pan_rate * (np.arange(len(mono)) / sr + t0)), 0.0, 1.0)
        left, right = np.cos(pan * np.pi / 2), np.sin(pan * np.pi / 2)
    else:
        left, right = math.cos(pan * math.pi / 2), math.sin(pan * math.pi / 2)
    level = 0.6 * (0.35 if name in DRUMS else 1.0)  # drums are hot by construction
    if mono.ndim == 2:
        # a stereo source keeps its own left/right image, so `pan` (and auto-pan) works as a balance control:
        # the centre leaves both sides alone, hard left or right silences the opposite side
        balance_l = np.cos(np.clip(pan - 0.5, 0.0, 0.5) * np.pi)
        balance_r = np.cos(np.clip(0.5 - pan, 0.0, 0.5) * np.pi)
        out = np.stack([mono[:, 0] * balance_l, mono[:, 1] * balance_r], axis=1) * level * gain
    else:
        out = np.stack([mono * left, mono * right], axis=1) * level * gain
    if params.get("fadefrom") is not None or params.get("fadeto") is not None:
        # a straight gain ramp across the note (fadefrom at its start, fadeto at its end, then held): what
        # fade_in / fade_out / crossfade_loop write, so a long note fades smoothly instead of in steps
        f0 = float(params["fadefrom"]) if params.get("fadefrom") is not None else 1.0
        f1 = float(params["fadeto"]) if params.get("fadeto") is not None else f0
        gate_n = max(1, min(int(duration * sr), len(out)))
        ramp = np.empty(len(out), dtype=np.float32)
        ramp[:gate_n] = np.linspace(f0, f1, gate_n, dtype=np.float32)
        ramp[gate_n:] = f1
        out = out * ramp[:, None]
    chorus = float(params.get("chorus") or 0)
    if chorus > 0:
        depth = params.get("chorusdepth")
        out = _chorus(out, min(chorus, 1.0), float(params.get("chorusrate") or 0.8),
                      0.5 if depth is None else float(depth), sr)
    return out.astype(np.float32)


# ---- effects --------------------------------------------------------------------------------------------------
_COMB = (1116, 1188, 1277, 1356, 1422, 1491, 1557, 1617)
_ALLPASS = (556, 441, 341, 225)
_REVERB_NORM = 0.015  # white noise in -> about a quarter of the RMS out (measured): room(1) sits well under the dry sound
_SOFT_TOP = 4500.0    # built-in voices roll off above this unless you set lpf: bare saw, square and bowed tones are shrill
_SOFTEN = 0.4         # high-frequency damping inside the comb loops: without it the tail rings bright and metallic


def _run_line(line: list, signal: np.ndarray, feedback: float, soften: float = 0.0) -> np.ndarray:
    """Run a whole block through one delay line: :func:`_ring_swap` in pieces no longer than the line itself.

    A delay line only depends on its own input, so each stage of the reverb can take the entire block before the next stage
    starts; that is the same arithmetic as going through all the stages chunk by chunk, with far fewer (and larger) numpy calls.
    """
    n, size = len(signal), len(line[0])
    if n <= size:
        return _ring_swap(line, signal, feedback, soften)
    return np.concatenate([_ring_swap(line, signal[i:i + size], feedback, soften) for i in range(0, n, size)])


def _ring_swap(line: list, seg: np.ndarray, feedback: float, soften: float = 0.0) -> np.ndarray:
    """Read ``len(seg)`` samples from a delay line and write ``seg + feedback * what was read`` in their place.

    With ``soften`` (a comb of the reverb) each trip round the loop also averages neighbouring samples, so high frequencies die
    away faster than low ones, as in a real room; ``line`` then has a third item, the last sample read.

    ``line`` is ``[buffer, pointer]``; the pointer moves on. The buffer is used as a ring in one or two contiguous slices,
    which is several times quicker than indexing it with a modulo. Returns what was read (the delayed signal).
    """
    buf, ptr = line[0], line[1]
    n, m = len(buf), len(seg)
    end = ptr + m
    out = buf[ptr:end].copy() if end <= n else np.concatenate((buf[ptr:], buf[:end - n]))   # it may wrap round the end
    back = out
    if soften and m:
        back = (1 - soften) * out
        back[1:] += soften * out[:-1]
        back[0] += soften * line[2]
        line[2] = out[-1]
    new = seg + feedback * back
    if end <= n:
        buf[ptr:end] = new
    else:
        k = n - ptr
        buf[ptr:] = new[:k]
        buf[:end - n] = new[k:]
    line[1] = end % n
    return out


class _Reverb:
    """Freeverb-style stereo reverb that works block by block with numpy (mono in, stereo out)."""

    def __init__(self, sr: int = SR, feedback: float = 0.88, damp: float = 0.0):
        k = sr / 44100
        self.g = feedback
        self.sr = sr
        self.damp = min(max(damp, 0.0), 1.0)
        self._lp = np.zeros(2)          # state of the damping filter
        self._combs = [[[np.zeros(int((d + ch * 23) * k)), 0, 0.0] for d in _COMB] for ch in (0, 1)]
        self._allp = [[[np.zeros(int((d + ch * 23) * k)), 0] for d in _ALLPASS] for ch in (0, 1)]
        self._last = np.zeros(2)
        self.quiet = False

    def process(self, x: np.ndarray) -> np.ndarray:
        n = len(x)
        out = np.empty((n, 2))
        for ch in (0, 1):
            acc = np.zeros(n)
            for c in self._combs[ch]:
                acc += _run_line(c, x, self.g, _SOFTEN)
            for a in self._allp[ch]:
                acc = -acc + _run_line(a, acc, 0.5)
            out[:, ch] = acc
        out *= _REVERB_NORM
        smooth = out.copy()  # tiny low-pass: keeps the tail from sounding metallic
        smooth[1:] = 0.5 * (out[1:] + out[:-1])
        smooth[0] = 0.5 * (out[0] + self._last)
        self._last = out[-1].copy()
        if self.damp > 0:                 # darker tail: a one-pole low-pass from about 13 kHz (damp 0+) to 1 kHz (damp 1)
            fc = 12000.0 * (1.0 - self.damp) + 1000.0
            smooth = self._one_pole(smooth, math.exp(-2 * math.pi * fc / self.sr))
        return smooth

    def drained(self) -> bool:
        """True when nothing is left ringing inside (every delay line is silent)."""
        return all(float(np.abs(line[0]).max()) < 1e-7 for chs in (self._combs, self._allp) for ch in chs for line in ch)

    def _one_pole(self, x: np.ndarray, a: float) -> np.ndarray:
        """y[n] = (1 - a) x[n] + a y[n-1], in short chunks so the closed form stays accurate."""
        out = np.empty_like(x)
        step = 32
        powers = a ** np.arange(1, step + 1)
        inverse = a ** -np.arange(step)
        for i in range(0, len(x), step):
            seg = x[i:i + step]
            m = len(seg)
            acc = np.cumsum(seg * inverse[:m, None], axis=0) * (1 - a)
            out[i:i + m] = acc * (a ** np.arange(m))[:, None] + self._lp[None, :] * powers[:m, None]
            self._lp = out[i + m - 1].copy()
        return out


def _size_to_feedback(size: float) -> float:
    """Reverb `size` 0..1 (0.5 = the default room) -> comb feedback; bigger = longer tail."""
    return 0.78 + 0.15 * min(max(size, 0.0), 1.0)


class _Delay:
    """Feedback echo send bus."""

    def __init__(self, sr: int = SR, time: float = 0.25, feedback: float = 0.5, pingpong: bool = False):
        self.buf = np.zeros((max(1, int(time * sr)), 2))
        self.ptr = 0
        self.fb = feedback
        self.pingpong = pingpong        # echoes bounce between the ears
        self.quiet = False

    def drained(self) -> bool:
        """True when no echo is still on its way."""
        return float(np.abs(self.buf).max()) < 1e-7

    def process(self, x: np.ndarray) -> np.ndarray:
        n, d = len(x), len(self.buf)
        out = np.empty((n, 2))
        for i in range(0, n, d):
            seg = x[i:i + d]
            m = len(seg)
            idx = (self.ptr + np.arange(m)) % d
            o = self.buf[idx]
            if self.pingpong:
                feed = np.zeros_like(seg)
                feed[:, 0] = seg.sum(axis=1) * 0.7071               # in on the left, then left-right-left-right
                self.buf[idx] = feed + self.fb * o[:, ::-1]
            else:
                self.buf[idx] = seg + self.fb * o
            self.ptr = (self.ptr + m) % d
            out[i:i + m] = o
        return out


def _dynamics_settings(params: dict):
    """The compressor / limiter settings a voice asks for, or None.

    compressor(threshold dB) with compressorratio (default 4), compressorattack (s, 0.01), compressorrelease (s, 0.15)
    and compressorgain (make-up dB, 0); limiter(ceiling dB). They apply to the whole track the note is on."""
    comp, lim = params.get("compressor"), params.get("limiter")
    if comp is None and lim is None:
        return None
    pick = lambda key, default: default if params.get(key) is None else float(params[key])
    return {"threshold": None if comp is None else float(comp), "ratio": max(pick("compressorratio", 4.0), 1.0),
            "attack": max(pick("compressorattack", 0.01), 1e-4), "release": max(pick("compressorrelease", 0.15), 1e-3),
            "makeup": pick("compressorgain", 0.0), "ceiling": None if lim is None else float(lim)}


class _Dynamics:
    """A track's compressor and brick-wall limiter, block by block (state carries from block to block).

    The compressor follows the loudest sample of each 32-sample slice, takes `attack` seconds to clamp down and
    `release` to let go, and ramps its gain smoothly. The limiter reacts at once, so nothing passes the ceiling."""

    SLICE = 32

    def __init__(self, sr: int = SR):
        self.sr = sr
        self.settings: dict = {}
        self.reduction = 0.0          # compressor gain reduction now, in dB
        self.gain = 1.0               # the compressor's linear gain at the end of the last slice
        self.limit_reduction = 0.0    # limiter gain reduction now, in dB

    def process(self, block: np.ndarray) -> np.ndarray:
        s = self.settings
        out = np.empty_like(block)
        for i in range(0, len(block), self.SLICE):
            seg = block[i:i + self.SLICE]
            m = len(seg)
            dt = m / self.sr
            peak = float(np.abs(seg).max())
            if s.get("threshold") is not None:
                level = 20 * math.log10(peak) if peak > 1e-9 else -180.0
                target = max(level - s["threshold"], 0.0) * (1 - 1 / s["ratio"])
                tau = s["attack"] if target > self.reduction else s["release"]
                self.reduction += (target - self.reduction) * (1 - math.exp(-dt / tau))
                new_gain = 10 ** ((s["makeup"] - self.reduction) / 20)
            else:
                new_gain = 10 ** (s.get("makeup", 0.0) / 20)
            seg = seg * np.linspace(self.gain, new_gain, m)[:, None]
            self.gain = new_gain
            if s.get("ceiling") is not None:
                ceiling = 10 ** (s["ceiling"] / 20)
                peak = float(np.abs(seg).max())
                need = 20 * math.log10(peak / ceiling) if peak > ceiling else 0.0
                self.limit_reduction = max(need, self.limit_reduction * math.exp(-dt / 0.05))
                seg = seg * 10 ** (-self.limit_reduction / 20)
            out[i:i + m] = seg
        return out


def mix_voices(voices: list, pos: int, frames: int, lock=None, sends=None, duck=None, gains=None,
               chokes=None, choke_fade: int = 0, route=None, routed=None, levels=None) -> np.ndarray:
    """Mix a set of voices into one block of the output.

    Parameters
    ----------
    voices : list
        Voices as ``[start, buffer, room, delay, room_key, delay_key, ducked, track, exclusive_class]`` (the first two are
        required). Voices that have finished are dropped from the list.
    pos : int
        The sample position of the start of the block.
    frames : int
        The length of the block in samples.
    lock : threading.Lock, optional
        Held while the list is read.
    sends : dict, optional
        Collects what each voice sends to its reverb and echo bus, keyed by bus.
    duck : array_like, optional
        A per-sample gain curve (1 untouched, 0 silent) applied to voices that carry a ``ducked`` amount.
    gains : dict, optional
        ``{track: (gain at the start of the block, gain at the end)}``: how mute, solo and faders fade without clicks.
    chokes : list, optional
        ``(exclusive class, start, track)``: a voice of that class and track fades out over ``choke_fade`` samples when a
        later one of the same class starts (a closed hi-hat ending an open one).
    choke_fade : int, default 0
        The length of that fade in samples.
    route : set, optional
        Tracks whose dry sound goes into ``routed[track]`` (for their own compressor) instead of the returned block.
    routed : dict, optional
        Receives the blocks of the routed tracks.
    levels : dict, optional
        Collects the loudest sample each track put into this block (for the meters).

    Returns
    -------
    numpy.ndarray
        The block, float32 with shape ``(frames, 2)``.
    """
    out = np.zeros((frames, 2), dtype=np.float32)
    if lock:
        lock.acquire()
    try:
        keep = []
        for v in voices:
            start, buf = v[0], v[1]
            a = max(start, pos)
            b = min(start + len(buf), pos + frames)
            cut = None
            if chokes and len(v) >= 9 and v[8] is not None:
                later = [c[1] for c in chokes if c[0] == v[8] and c[2] == v[7] and c[1] > start]
                if later:
                    cut = min(later)
                    b = min(b, cut + choke_fade)
            if b > a:
                seg = buf[a - start: b - start]
                if cut is not None:
                    ramp = np.clip(1.0 - (np.arange(a, b) - cut) / max(choke_fade, 1), 0.0, 1.0).astype(np.float32)
                    seg = seg * ramp[:, None]
                if duck is not None and len(v) >= 7 and v[6]:
                    seg = seg * (1 - v[6] * (1 - duck[a - pos: b - pos]))[:, None]
                if gains and len(v) >= 8 and v[7] in gains:
                    g0, g1 = gains[v[7]]
                    seg = seg * np.linspace(g0, g1, frames)[a - pos: b - pos][:, None]
                if levels is not None and len(v) >= 8:
                    peak = float(np.abs(seg).max())
                    if peak > levels.get(v[7], 0.0):
                        levels[v[7]] = peak
                if route and len(v) >= 8 and v[7] in route and routed is not None:
                    block = routed.get(v[7])
                    if block is None:
                        block = routed[v[7]] = np.zeros((frames, 2), dtype=np.float32)
                    block[a - pos: b - pos] += seg
                else:
                    out[a - pos: b - pos] += seg
                if sends is not None and len(v) >= 6:
                    for level, key in ((v[2], v[4]), (v[3], v[5])):
                        if level and key is not None:
                            bus = sends.get(key)
                            if bus is None:
                                bus = sends[key] = np.zeros((frames, 2), dtype=np.float32)
                            bus[a - pos: b - pos] += seg * level
            if start + len(buf) > pos + frames and (cut is None or cut + choke_fade > pos + frames):
                keep.append(v)
        voices[:] = keep
    finally:
        if lock:
            lock.release()
    return out


class _OutputLimiter:
    """Turns the live output down when it would exceed the ceiling, and back up slowly: it changes the level, not the shape.

    A waveshaper (the old ``tanh``) bends every loud sample, adding tones that are in no note. This rides the gain instead:
    it starts to fall before a peak that is coming later in the same block, stays down while peaks keep coming (a gain that
    moves with every peak would itself be distortion), and only then recovers, over a couple of seconds.
    """

    def __init__(self, sr: int = SR):
        self.gain = 1.0
        self._down = 1 / (0.003 * sr)        # per sample, towards a peak
        self._up = 1 / (2.0 * sr)            # per sample, once it lets go
        self._ms = 0.0                       # running mean square, for the slow leveller
        self._lev = 1.0
        self._tau = 2.0 * sr
        self._hold_for = int(1.0 * sr)       # samples without a new peak before it starts to let go
        self._hold = 0

    def process(self, block: np.ndarray) -> np.ndarray:
        if not len(block):
            return block
        self._ms += (float((block ** 2).mean()) - self._ms) * min(1.0, len(block) / self._tau)
        lev = min(1.0, COMFORT / max(self._ms ** 0.5, 1e-9))
        if lev < 1.0 or self._lev < 1.0:                # a slow gain ride, so loud, dense music settles to a comfortable level
            block = block * np.linspace(self._lev, lev, len(block) + 1, dtype=np.float32)[1:, None]
            self._lev = lev
        need = np.minimum(1.0, CEILING / np.maximum(np.abs(block).max(axis=1), 1e-9))
        if self.gain >= 1.0 and need.min() >= 1.0:
            return block
        i = np.arange(len(block))
        self._hold = self._hold_for if (need <= self.gain * 1.03).any() else max(self._hold - len(block), 0)
        ahead = np.minimum.accumulate((need + self._down * i)[::-1])[::-1] - self._down * i
        ramp = (0.0 if self._hold else self._up) * (i + 1)
        gain = np.minimum.accumulate(np.concatenate(([self.gain], ahead - ramp)))[1:] + ramp
        gain = np.minimum(np.maximum(gain, self.gain - 8 * self._down * (i + 1)), 1.0)   # no step at the block's start
        self.gain = float(gain[-1])
        out = block * gain[:, None]
        over = np.abs(out) > CEILING                                                       # the rare sample still too high
        out[over] = np.sign(out[over]) * (CEILING + (1 - CEILING) * np.tanh((np.abs(out[over]) - CEILING) / (1 - CEILING)))
        return out


class Mixer:
    """The real-time heart of the synth: voices in, blocks of audio out.

    A mixer holds the playing voices, the reverb and echo buses, the per-track compressors and limiters, the sidechain
    ducking, the volume knob and faders, and the level meters. A sink calls :meth:`add_async` for every note and
    :meth:`process` for every block the sound card asks for.

    Parameters
    ----------
    sr : int, default 44100
        The sample rate in hertz.
    master : float, default 3.0
        The overall level (squared gains are quiet).
    limit : bool, default True
        Keep the output below the ceiling by turning it down (never by bending the waveform).

    Attributes
    ----------
    pos : int
        The sample position of the next block.
    taps : list of callable
        Functions called with every finished block (the browser view's scope and spectrum).
    """

    def __init__(self, sr: int = SR, master: float = MASTER, limit: bool = True):
        self.sr = sr
        self.master = master
        self.limit = limit   # keep the output under the ceiling; offline renders switch it off and scale the whole file
        self._limiter = _OutputLimiter(sr)
        self.pos = 0
        self.voices: list[list] = []
        self.lock = threading.Lock()
        self.ducks: list[list] = []   # [start, shape 0..1 (1 = deepest dip), depth, track] for sidechain triggers
        self.chokes: list[tuple] = []  # (exclusive class, start, track) of drum hits that cut off their class
        self.taps: list = []           # functions called with every block that is produced (a GUI's scope and meters)
        self.volume = 1.0              # the volume knob: multiplies the whole output (0 silent, 1 as written, up to 2)
        self._volume_applied = 1.0
        self.track_volume: dict = {}   # track -> volume (a fader per track)
        self._track_applied: dict = {}
        self.track_levels: dict = {}   # track -> how loud it is right now (with a slow fall), for meters
        self._epoch = 0                # bumped by clear() and silence(): notes still being synthesised for an older one are dropped
        self._fade_total = 0           # silence(): length of the fade-out in samples ...
        self._fade_done = 0            # ... and how much of it has played
        self.track_fx: dict = {}       # track -> compressor / limiter settings (the latest note that sets them wins)
        self._dynamics: dict = {}      # track -> _Dynamics
        self._silenced: frozenset = frozenset()   # tracks that are muted (or not soloed) right now
        self._track_gain: dict = {}               # track -> gain reached so far, while it differs from 1
        self._buses: dict = {}   # ("r", size) -> _Reverb, ("d", time, feedback) -> _Delay
        self._known: dict = {"r": [], "d": []}
        self._pool = None

    MAX_BUSES = 8  # per kind; beyond that a new setting reuses the nearest existing bus

    def _bus_key(self, kind: str, values: tuple) -> tuple:
        """Reverb/echo settings are quantised and capped so a modulated `size` can't create endless buses."""
        known = self._known[kind]
        if values in known:
            return (kind, *values)
        if len(known) < self.MAX_BUSES:
            known.append(values)
            return (kind, *values)
        nearest = min(known, key=lambda k: sum((a - b) ** 2 for a, b in zip(k, values)))
        return (kind, *nearest)

    def _make_trigger(self, start: int, params: dict):
        """Sidechain dip curve for a voice with a `duck` amount: [start, shape, depth], or None."""
        if not params.get("duck"):
            return None
        depth = min(max(float(params["duck"]), 0.0), 1.0)
        rise = max(1, int(float(params.get("duckattack") or 0.005) * self.sr))
        fall = max(1, int(float(params.get("duckrelease") or 0.25) * self.sr))
        shape = np.concatenate([np.linspace(0.0, 1.0, rise, endpoint=False),
                                0.5 * (1 + np.cos(np.pi * np.linspace(0.0, 1.0, fall)))])
        return [max(int(start), self.pos), shape, depth]

    def add_trigger(self, start: int, params: dict, track: str | None = None) -> None:
        """Register only the ducking of a note, without its sound.

        Used for the stems of other tracks, which still have to dip when a trigger track plays.

        Parameters
        ----------
        start : int
            The sample at which the note starts.
        params : dict
            The controls of the note; only ``duck``, ``duckattack`` and ``duckrelease`` matter.
        track : str, optional
            The track the note belongs to (a muted track's ducking fades out with it).
        """
        trigger = self._make_trigger(start, params)
        if trigger is not None:
            with self.lock:
                self.ducks.append(trigger + [track])

    def set_silenced(self, names) -> None:
        """Say which tracks are silent (muted, or not soloed).

        Parameters
        ----------
        names : iterable of str
            The tracks to silence. Their notes fade out over one block; tracks taken out of the set fade back in.
        """
        self._silenced = frozenset(names)

    def _track_gains(self) -> dict:
        """{track: (gain at block start, gain at block end)} for every track still moving or held at 0."""
        gains = {}
        for track in set(self._track_gain) | self._silenced:
            before = self._track_gain.get(track, 1.0)
            after = 0.0 if track in self._silenced else 1.0
            if before == 1.0 and after == 1.0:
                self._track_gain.pop(track, None)
                continue
            self._track_gain[track] = after
            gains[track] = (before, after)
        return gains

    def add(self, start: int, params: dict, duration: float, seed: int | None = None,
            track: str | None = None) -> bool:
        """Synthesise a note and add it to the mix.

        Parameters
        ----------
        start : int
            The sample at which the note starts.
        params : dict
            The controls of the note.
        duration : float
            How long the note is held, in seconds.
        seed : int, optional
            Seed for the noise the note uses; by default one made from the note itself, so the same note at the same time
            always sounds the same and exports are reproducible.
        track : str, optional
            The track name, for mute, solo, faders, meters, ducking and the track's compressor.

        Returns
        -------
        bool
            ``False`` if the sound cannot be made (nothing is added).
        """
        _RNG.reseed(_voice_seed(start, params) if seed is None else seed)
        if params.get("lfosync"):
            params = {**params, "_t0": max(int(start), 0) / self.sr}
        buf = render_voice(params, duration, self.sr)
        if buf is None:
            return False
        room = min(max(float(params.get("room", 0) or 0), 0.0), 1.0)
        delay = min(max(float(params.get("delay", 0) or 0), 0.0), 1.0)
        size = params.get("size")
        size = 0.5 if size is None else min(max(float(size), 0.0), 1.0)
        dtime = params.get("delaytime")
        dtime = 0.25 if dtime is None else min(max(float(dtime), 0.01), 2.0)
        dfb = params.get("delayfeedback")
        dfb = 0.5 if dfb is None else min(max(float(dfb), 0.0), 0.95)
        ducked = min(max(float(params.get("ducked") or 0), 0.0), 1.0)
        damp = min(max(float(params.get("damp") or 0), 0.0), 1.0)
        tail = round(min(max(float(params.get("tailducked") or 0), 0.0), 1.0) * 10) / 10     # the tail's own dip, in tenths
        ping = 1 if params.get("pingpong") else 0
        trigger = self._make_trigger(start, params)
        choke = _choke_class(params)
        fx = _dynamics_settings(params)
        with self.lock:
            if fx is not None:
                self.track_fx[track] = fx
            rkey = self._bus_key("r", (round(size * 10) / 10, round(damp * 10) / 10, tail)) if room else None
            dkey = self._bus_key("d", (round(dtime / 0.005) * 0.005, round(dfb / 0.05) * 0.05, ping, tail)) if delay else None
            first = max(int(start), self.pos)
            self.voices.append([first, buf, room, delay, rkey, dkey, ducked, track, choke])
            if choke is not None:
                self.chokes = [c for c in self.chokes if c[1] > self.pos - 30 * self.sr]
                self.chokes.append((choke, first, track))
            if trigger is not None:
                self.ducks.append(trigger + [track])
        return True

    def _duck_curve(self, frames: int, gains: dict | None = None):
        """Gain (1 = untouched) for this block from all active sidechain triggers, or None.

        A muted track's ducking fades out with its sound, like everything else it does.
        """
        curve = None
        with self.lock:
            keep = []
            for d in self.ducks:
                start, shape, depth = d[0], d[1], d[2]
                track = d[3] if len(d) > 3 else None
                a, b = max(start, self.pos), min(start + len(shape), self.pos + frames)
                if b > a:
                    if curve is None:
                        curve = np.ones(frames)
                    strength = depth * shape[a - start: b - start]
                    if gains and track in gains:
                        g0, g1 = gains[track]
                        strength = strength * np.linspace(g0, g1, frames)[a - self.pos: b - self.pos]
                    curve[a - self.pos: b - self.pos] *= 1 - strength
                if start + len(shape) > self.pos + frames:
                    keep.append(d)
            self.ducks[:] = keep
        return curve

    def add_async(self, start: int, params: dict, duration: float, track: str | None = None) -> None:
        """Like :meth:`add`, but synthesise on a worker thread so a burst of notes cannot stall the clock.

        Parameters
        ----------
        start : int
            The sample at which the note starts.
        params : dict
            The controls of the note.
        duration : float
            How long the note is held, in seconds.
        track : str, optional
            The track name.

        Notes
        -----
        A note that is still being made when :meth:`silence` or :meth:`clear` is called is dropped. A note that fails is skipped
        and the error is printed once per kind.
        """
        if self._pool is None:
            import concurrent.futures                        # only needed once notes are made in the background

            self._pool = concurrent.futures.ThreadPoolExecutor(
                max_workers=min(8, os.cpu_count() or 2), thread_name_prefix="pytidal-voice")
        epoch = self._epoch

        def job():
            if epoch == self._epoch:                 # a pause or hush came while this note was being made: drop it
                self.add(start, params, duration, track=track)

        self._pool.submit(job).add_done_callback(self._report_failure)

    _reported: set = set()

    @classmethod
    def _report_failure(cls, future) -> None:
        """A note that fails to synthesise is skipped, but say so (once per kind of error) instead of staying silent."""
        if future.cancelled():
            return
        err = future.exception()
        if err is not None and repr(err) not in cls._reported:
            cls._reported.add(repr(err))
            print(f"[pytidal] a note could not be synthesised and was skipped: {err!r}", file=sys.stderr)

    def set_volume(self, value: float) -> None:
        """Set the master volume.

        Parameters
        ----------
        value : float
            1 is as the song is written, 0 is silent, up to 2 (the limiter still holds the peaks). The change is smoothed.
        """
        self.volume = min(max(float(value), 0.0), 2.0)

    def set_track_volume(self, track, value: float) -> None:
        """Set one track's fader.

        Parameters
        ----------
        track : str
            The track name.
        value : float
            0 to 2, applied to the track's sound and to what it sends to reverb and echo. The change is smoothed.
        """
        self.track_volume[track] = min(max(float(value), 0.0), 2.0)

    def levels(self) -> dict:
        """How loud each track is now, for the meters.

        Returns
        -------
        dict
            ``{track: loudness}`` as the output hears it (amplitude, 1.0 is full scale), rising at once and falling slowly. The
            key ``"_"`` holds notes that belong to no track.
        """
        return {("_" if k is None else k): round(v, 4) for k, v in self.track_levels.items()}

    def silence(self, fade: float = 0.03) -> None:
        """Stop everything, reverb and echo tails included.

        What plays now fades out over a very short time so it does not click; then the voices, reverbs and echoes are emptied.
        Notes still being made are dropped.

        Parameters
        ----------
        fade : float, default 0.03
            The length of the fade in seconds.
        """
        with self.lock:
            self._epoch += 1
            self._fade_total = max(int(fade * self.sr), 1)
            self._fade_done = 0

    def clear(self) -> None:
        """Drop all playing and queued voices (reverb and echo tails keep ringing)."""
        with self.lock:
            self._epoch += 1
            self.voices.clear()
            self.ducks.clear()
            self.chokes.clear()
            self.track_fx.clear()

    def close(self) -> None:
        """Stop the worker threads."""
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)

    def _make_bus(self, key: tuple):
        if key[0] == "r":
            return _Reverb(self.sr, _size_to_feedback(key[1]), key[2])
        return _Delay(self.sr, key[1], key[2], bool(key[3]))

    def process(self, frames: int = BLOCK) -> np.ndarray:
        """Make the next block of audio.

        Parameters
        ----------
        frames : int, default 512
            The length of the block in samples.

        Returns
        -------
        numpy.ndarray
            The block, float32 with shape ``(frames, 2)``: the voices mixed with their sends, compressors, the volume knob and
            the soft limiter.
        """
        sends: dict = {}
        gains = self._track_gains()
        for track, target in list(self.track_volume.items()):         # the faders, smoothed so they never click
            last = self._track_applied.get(track, 1.0)
            if target == 1.0 and last == 1.0:
                continue
            base = gains.get(track, (1.0, 1.0))
            gains[track] = (base[0] * last, base[1] * target)
            self._track_applied[track] = target
        with self.lock:
            chokes = list(self.chokes)
        routed: dict = {}
        heard: dict = {}
        duck = self._duck_curve(frames, gains)
        dry = mix_voices(self.voices, self.pos, frames, self.lock, sends=sends,
                         duck=duck, gains=gains,
                         chokes=chokes, choke_fade=max(1, int(0.008 * self.sr)),
                         route=set(self.track_fx), routed=routed, levels=heard)
        out = dry.astype(np.float64)
        for track, block in routed.items():           # tracks with a compressor or limiter are processed on their own
            dyn = self._dynamics.get(track)
            if dyn is None:
                dyn = self._dynamics[track] = _Dynamics(self.sr)
            dyn.settings = self.track_fx[track]
            out += dyn.process(block)
        for key in set(sends) | set(self._buses):   # buses with no new input keep ringing out
            bus = self._buses.get(key)
            if bus is None:
                bus = self._buses[key] = self._make_bus(key)
            incoming = sends.get(key)
            if incoming is None and bus.quiet:
                continue                              # fully decayed: skip the work
            if key[0] == "r":
                wet = bus.process(incoming.mean(axis=1) if incoming is not None else np.zeros(frames))
            else:
                wet = bus.process(incoming if incoming is not None else np.zeros((frames, 2)))
            # a bus is only finished when nothing is left inside it: its first echo may still be on its way
            bus.quiet = incoming is None and float(np.abs(wet).max()) < 1e-6 and bus.drained()
            tail = key[3] if key[0] == "r" else key[4]
            if tail and duck is not None:             # tailducked: the ringing tail dips with the trigger too
                wet = wet * (1 - tail * (1 - duck))[:, None]
            out += wet
        self.pos += frames
        knob = np.linspace(self._volume_applied, self.volume, frames)[:, None] if self._volume_applied != self.volume \
            else self.volume
        self._volume_applied = self.volume
        out = out * knob
        scale = self.master * self.volume
        for track in set(self.track_levels) | set(heard):             # meters: instant rise, slow fall
            level = max(heard.get(track, 0.0) * scale, self.track_levels.get(track, 0.0) * 0.82)
            if level < 1e-4:
                self.track_levels.pop(track, None)
            else:
                self.track_levels[track] = level
        result = out * self.master
        if self.limit:
            result = self._limiter.process(result)
        result = result.astype(np.float32)
        if self._fade_total:                          # silence(): fade out, then empty everything
            left = self._fade_total - self._fade_done
            ramp = np.clip((left - np.arange(frames)) / self._fade_total, 0.0, 1.0).astype(np.float32)
            result *= ramp[:, None]
            self._fade_done += frames
            if self._fade_done >= self._fade_total:
                with self.lock:
                    self.voices.clear()
                    self.ducks.clear()
                    self.chokes.clear()
                    self.track_fx.clear()
                    self._dynamics.clear()
                self._buses.clear()
                self._fade_total = self._fade_done = 0
        for tap in self.taps:
            try:
                tap(result)
            except Exception:                        # noqa: BLE001 (a viewer must never break the sound)
                pass
        return result


# ---- offline rendering --------------------------------------------------------------------------------------
def _tail_needed(params: dict) -> float:
    """Seconds of reverb/echo ringing a voice can leave behind (used to size the end of a render)."""
    need = 0.0
    if float(params.get("room", 0) or 0) > 0:
        size = params.get("size")
        size = 0.5 if size is None else min(max(float(size), 0.0), 1.0)
        need = 1.0 + 5.0 * size
    if float(params.get("delay", 0) or 0) > 0:
        t = min(max(float(params.get("delaytime") or 0.25), 0.01), 2.0)
        fb = min(max(float(params.get("delayfeedback") if params.get("delayfeedback") is not None else 0.5), 0.05), 0.95)
        need = max(need, min(10.0, t * math.log(0.01) / math.log(fb)))   # until echoes fall 40 dB
    return need


def _voice_seed(start: int, params: dict) -> int:
    """Same note at the same time -> same noise, in any render, so exports are reproducible."""
    return zlib.crc32(repr((int(start), sorted(params.items(), key=lambda kv: kv[0]))).encode())


def _collect(pattern, begin, cycles, cps, sr, track=None) -> list:
    """[(start sample, params, seconds)] for every note that starts in the span; with a track name, each
    item also carries it as a fourth element (so the track's own compressor and mute apply)."""
    from .pattern import reify

    out = []
    for e in reify(pattern).query_arc(begin, begin + cycles):
        if e.whole is None or not e.has_onset():
            continue
        item = (int(round(float(e.whole.begin - begin) / cps * sr)), as_params(e.value),
                float(e.whole.end - e.whole.begin) / cps)
        out.append(item if track is None else item + (track,))
    return out


def _mix(own: list, triggers: list, total: int, sr: int, master: float, limit: bool,
         lap: int = 0, laps: int = 1) -> np.ndarray:
    """Synthesise `own` notes (and only the sidechain triggers of `triggers`), repeated for `laps` laps."""
    mixer = Mixer(sr, master, limit)
    for k in range(laps):
        offset = k * lap
        for item in own:
            start, params, dur = item[:3]
            mixer.add(start + offset, params, dur, seed=_voice_seed(start, params),
                      track=item[3] if len(item) > 3 else None)
        for item in triggers:
            mixer.add_trigger(item[0] + offset, item[1])
    out = np.zeros((total, 2), dtype=np.float32)
    for i in range(0, total, RENDER_BLOCK):
        n = min(RENDER_BLOCK, total - i)
        out[i:i + n] = mixer.process(n)
    return out


def fit_gain(audio: np.ndarray) -> float:
    """How much a finished render has to be turned down to stay under the ceiling (-1 dBFS).

    Parameters
    ----------
    audio : numpy.ndarray
        The samples.

    Returns
    -------
    float
        1.0 if it already fits, else the factor to multiply the whole file by. Scaling keeps the shape of the sound.
        Besides the peak, the loud parts are held to an average of -20 dBFS, so a wall of sustained notes is not tiring.

    Examples
    --------
    >>> import numpy as np
    >>> from pytidal.audio import fit_gain
    >>> fit_gain(np.array([0.5, -0.5]))
    1.0
    >>> round(fit_gain(np.array([2.0, -1.0])), 3)
    0.446
    """
    peak = float(np.abs(audio).max()) if len(audio) else 0.0
    gain = 1.0 if peak <= CEILING else CEILING / peak
    if len(audio):
        mono = audio.mean(axis=1) if audio.ndim > 1 else audio
        window = 11025
        usable = len(mono) // window * window
        if usable:
            rms = np.sqrt((mono[:usable].reshape(-1, window).astype(np.float64) ** 2).mean(axis=1))
            rms = rms[rms > 10 ** (-50 / 20)]                    # only the parts that are playing
            if len(rms):
                loud = float(np.percentile(rms, 90))
                if loud > COMFORT:
                    gain = min(gain, COMFORT / loud)
    return gain


def _tail_seconds(items: list, tail) -> float:
    if tail is not None:
        return float(tail)
    return max([2.0] + [_tail_needed(it[1]) for it in items])


def _loop_mix(own: list, triggers: list, everything: list, cycles: float, cps: float, sr: int,
              master: float, limit: bool) -> np.ndarray:
    """One seamless lap: earlier laps are rendered first so their tails ring into the start of this one."""
    lap = int(round(cycles / cps * sr))
    lap_seconds = lap / sr
    need = max([_tail_needed(it[1]) for it in everything] + [0.0])
    reach = max([it[0] / sr + it[2] + float(it[1].get("release") or 0.5) for it in everything] + [0.0])
    need += max(reach - lap_seconds, 0.0)          # notes that are still sounding when the lap ends
    warm = min(8, math.ceil(need / lap_seconds))
    out = _mix(own, triggers, (warm + 1) * lap, sr, master, limit, lap=lap, laps=warm + 1)
    return out[warm * lap:]


def render(pattern, cycles: float = 4, cps: float = 0.5, sr: int = SR, begin: int = 0,
           tail: float | None = None, master: float = MASTER, loop: bool = False,
           limit: bool = True) -> np.ndarray:
    """Render a pattern (or several tracks) to audio.

    Parameters
    ----------
    pattern : Pattern or dict
        A pattern, or ``{track name: pattern}``; with a dict every track keeps its own compressor and limiter.
    cycles : float, default 4
        How many cycles to render.
    cps : float, default 0.5
        The tempo in cycles per second.
    sr : int, default 44100
        The sample rate in hertz.
    begin : number, default 0
        The first cycle to render.
    tail : float, optional
        Seconds of silence added at the end; by default just enough for the longest reverb or echo tail (at least 2 s).
    master : float, default 1.5
        The overall level.
    loop : bool, default False
        Render exactly ``cycles`` cycles as a seamless loop: the tails of the end wrap round and ring over the beginning, so
        the file can repeat with no click and no gap.
    limit : bool, default True
        Turn the whole render down if needed so no sample passes -1 dBFS; with ``False`` values may exceed 1.0.

    Returns
    -------
    numpy.ndarray
        Stereo float32 audio ``(frames, 2)``.

    Examples
    --------
    >>> from pytidal import s
    >>> from pytidal.audio import render
    >>> render(s("bd"), cycles=1, cps=1.0, tail=0).shape
    (44100, 2)
    """
    if isinstance(pattern, dict):                       # {name: pattern}: every track keeps its own compressor
        items = [it for name, p in pattern.items() for it in _collect(p, begin, cycles, cps, sr, track=name)]
    else:
        items = _collect(pattern, begin, cycles, cps, sr)
    if loop:
        out = _loop_mix(items, [], items, cycles, cps, sr, master, False)
    else:
        total = int((cycles / cps + _tail_seconds(items, tail)) * sr)
        out = _mix(items, [], total, sr, master, False)
    if limit:                        # a finished file can be turned down as a whole: no distortion, loops stay seamless
        out *= np.float32(fit_gain(out))
    return out


def iter_tracks(tracks: dict, cycles: float = 4, cps: float = 0.5, sr: int = SR, begin: int = 0,
                tail: float | None = None, master: float = MASTER, loop: bool = False,
                limit: bool = False):
    """Render each track on its own, one at a time.

    A track's sound stays in its own stem, but sidechain ducking from the other tracks (even silent "ghost" triggers) still
    shapes it, so the stems sum back to the full mix. The soft limiter is off by default for the same reason: limiting each
    stem separately would not add up.

    Parameters
    ----------
    tracks : dict
        ``{track name: pattern}``.
    cycles, cps, sr, begin, tail, master, loop
        As for :func:`render`.
    limit : bool, default False
        Apply the soft limiter to each stem.

    Yields
    ------
    tuple
        ``(track name, audio)`` for each track.
    """
    items = {name: _collect(p, begin, cycles, cps, sr, track=name) for name, p in tracks.items()}
    everything = [it for lst in items.values() for it in lst]
    total = int((cycles / cps + _tail_seconds(everything, tail)) * sr)
    for name, own in items.items():
        triggers = [it[:3] for other, lst in items.items() if other != name for it in lst if it[1].get("duck")]
        if loop:
            yield name, _loop_mix(own, triggers, everything, cycles, cps, sr, master, limit)
        else:
            yield name, _mix(own, triggers, total, sr, master, limit)


def render_tracks(tracks: dict, *args, **kwargs) -> dict:
    """Render each track on its own and return them all.

    Parameters
    ----------
    tracks : dict
        ``{track name: pattern}``.
    *args, **kwargs
        As for :func:`iter_tracks`.

    Returns
    -------
    dict
        ``{track name: audio}``. It holds every stem in memory at once; use :func:`iter_tracks` for long songs.
    """
    return dict(iter_tracks(tracks, *args, **kwargs))


def write_wav(path: str, audio: np.ndarray, sr: int = SR, bits: int = 16) -> None:
    """Write stereo audio as a WAV file.

    Parameters
    ----------
    path : str
        The file to write.
    audio : numpy.ndarray
        Stereo samples ``(frames, 2)``.
    sr : int, default 44100
        The sample rate in hertz.
    bits : {16, 32}, default 16
        16-bit PCM (values beyond +-1 are clipped) or 32-bit float.

    Examples
    --------
    >>> import os, tempfile, wave
    >>> import numpy as np
    >>> from pytidal.audio import write_wav
    >>> path = os.path.join(tempfile.mkdtemp(), "a.wav")
    >>> write_wav(path, np.zeros((100, 2), dtype=np.float32))
    >>> with wave.open(path) as w:
    ...     w.getnchannels(), w.getnframes(), w.getframerate()
    (2, 100, 44100)
    """
    if bits == 32:
        data = np.ascontiguousarray(audio, dtype="<f4").tobytes()
        fmt = struct.pack("<HHIIHHH", 3, 2, sr, sr * 8, 8, 32, 0)    # IEEE float, stereo, cbSize 0
        with open(path, "wb") as fh:
            fh.write(b"RIFF" + struct.pack("<I", 4 + 8 + len(fmt) + 8 + len(data)) + b"WAVE")
            fh.write(b"fmt " + struct.pack("<I", len(fmt)) + fmt)
            fh.write(b"data" + struct.pack("<I", len(data)) + data)
        return
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


_CONTAINERS = {   # extension -> (soundfile format, soundfile subtype, ffmpeg codec arguments)
    ".ogg": ("OGG", "VORBIS", ["-c:a", "libvorbis"]),
    ".mp3": ("MP3", "MPEG_LAYER_III", ["-c:a", "libmp3lame"]),
    ".flac": ("FLAC", "PCM_16", ["-c:a", "flac"]),
}


def write_audio(path: str, audio: np.ndarray, sr: int = SR, bits: int = 16, quality: float = 6.0,
                loop: tuple | None = None) -> None:
    """Write stereo audio; the file type comes from the extension.

    Parameters
    ----------
    path : str
        The file: ``.wav``, ``.ogg``, ``.flac`` or ``.mp3``. Everything but ``.wav`` needs the ``soundfile`` package or the
        ``ffmpeg`` program.
    audio : numpy.ndarray
        Stereo samples ``(frames, 2)``.
    sr : int, default 44100
        The sample rate in hertz.
    bits : int, default 16
        ``32`` asks for float WAV, or 24-bit FLAC. Lossy and FLAC files cannot hold values beyond +-1, so they are clipped.
    quality : float, default 6.0
        From 0 to 10 (10 is best); applies to ``.ogg`` and ``.mp3``.
    loop : tuple, optional
        ``(first sample, length)``: stores loop points in the file (WAV ``smpl`` chunk, OGG and FLAC ``LOOPSTART`` and
        ``LOOPLENGTH`` comments); MP3 has no loop tag and ignores it.

    Raises
    ------
    ValueError
        If the extension is not one of the four.
    RuntimeError
        If a compressed format is asked for and neither ``soundfile`` nor ``ffmpeg`` is available.

    Notes
    -----
    ``.ogg`` is sample-accurate (it loops cleanly); ``.mp3`` may add a short gap in some players.
    """
    ext = os.path.splitext(path)[1].lower()
    if ext not in _CONTAINERS and ext != ".wav":
        raise ValueError(f"unsupported file type {ext!r}: use .wav, .ogg, .flac or .mp3")
    _write_audio_file(path, audio, sr, bits, quality, ext)
    if loop is not None:
        from .tags import mark_loop

        mark_loop(path, ext, int(loop[0]), int(loop[1]), sr)


def _write_audio_file(path: str, audio: np.ndarray, sr: int, bits: int, quality: float, ext: str) -> None:
    if ext == ".wav":
        return write_wav(path, audio, sr, bits)
    fmt, subtype, codec = _CONTAINERS[ext]
    if ext == ".flac" and bits == 32:
        subtype = "PCM_24"
    data = np.clip(np.ascontiguousarray(audio, dtype=np.float32), -1.0, 1.0)
    quality = min(max(float(quality), 0.0), 10.0)
    try:
        import soundfile as sf
    except (ImportError, OSError):
        sf = None
    if sf is not None and fmt in sf.available_formats():
        kwargs = {}
        if ext != ".flac":
            kwargs["compression_level"] = min(1.0 - quality / 10.0, 0.9 if ext == ".mp3" else 1.0)
        # Written in small pieces: handing a whole song to libsndfile's Vorbis encoder in one call
        # overflows the stack and kills the process on Windows (seen with clips longer than a few seconds).
        with sf.SoundFile(path, "w", samplerate=sr, channels=2, subtype=subtype, format=fmt, **kwargs) as out:
            for i in range(0, len(data), 8192):
                out.write(data[i:i + 8192])
        return
    exe = shutil.which("ffmpeg")
    if exe is None:
        raise RuntimeError(f"writing {ext} needs the 'soundfile' package (pip install soundfile) "
                           "or the ffmpeg program on your PATH")
    args = [exe, "-y", "-loglevel", "error", "-f", "f32le", "-ar", str(sr), "-ac", "2", "-i", "-", *codec]
    if ext == ".ogg":
        args += ["-q:a", f"{quality:g}"]
    elif ext == ".mp3":
        args += ["-q:a", str(round((10 - quality) * 0.9))]    # lame: 0 = best .. 9 = smallest
    elif bits == 32:
        args += ["-sample_fmt", "s32"]
    subprocess.run(args + [path], input=data.astype("<f4").tobytes(), check=True, capture_output=True)


def play(pattern, cycles: float = 4, cps: float = 0.5, block: bool = True) -> str:
    """Render a pattern and play it with the operating system's player.

    Parameters
    ----------
    pattern : Pattern
        What to play.
    cycles : float, default 4
        How many cycles.
    cps : float, default 0.5
        The tempo in cycles per second.
    block : bool, default True
        Wait until it has finished.

    Returns
    -------
    str
        The path of the temporary WAV file that was played.
    """
    path = os.path.join(tempfile.gettempdir(), "pytidal_preview.wav")
    write_wav(path, render(pattern, cycles, cps))
    if sys.platform == "win32":
        import winsound

        winsound.PlaySound(path, winsound.SND_FILENAME | (0 if block else winsound.SND_ASYNC))
    else:
        player = "afplay" if sys.platform == "darwin" else "aplay"
        (subprocess.run if block else subprocess.Popen)([player, path])
    return path


# ---- live sinks -----------------------------------------------------------------------------------------------
class LiveAudioSink:
    """Real-time playback through ``sounddevice``.

    Needs ``pip install sounddevice`` (and the PortAudio library on Linux).

    Parameters
    ----------
    sr : int, default 44100
        The sample rate in hertz.
    blocksize : int, default 512
        The size of the blocks the sound card asks for.

    Raises
    ------
    RuntimeError
        If ``sounddevice`` or PortAudio is missing or there is no usable output device; the message says what to do.

    Attributes
    ----------
    mixer : Mixer
        The mixer that makes the sound.
    lookahead : float
        How many seconds ahead the scheduler runs (0.6, to give dense bars time to be synthesised).
    """

    lookahead = 0.6  # seconds the scheduler runs ahead; gives dense bars time to be synthesised

    def __init__(self, sr: int = SR, blocksize: int = BLOCK):
        try:
            import sounddevice as sd
        except ImportError as e:  # pragma: no cover
            raise RuntimeError("live audio needs the 'sounddevice' package: pip install sounddevice") from e
        except OSError as e:  # pragma: no cover  (PortAudio missing, typical in WSL / minimal Linux)
            raise RuntimeError(
                "sounddevice is installed but the PortAudio library is missing. "
                "On Debian/Ubuntu/WSL: sudo apt install libportaudio2  "
                "(WSL also needs working sound via WSLg/PulseAudio; on Windows run it from Windows Python instead)."
            ) from e
        except Exception as e:  # PortAudio is there but cannot start, e.g. its sound server is not running
            raise RuntimeError(f"PortAudio could not start ({e})") from e
        import time

        self.sr = sr
        self.mixer = Mixer(sr)
        self._time = time.perf_counter
        try:
            self._stream = sd.OutputStream(samplerate=sr, channels=2, dtype="float32",
                                           blocksize=blocksize, callback=self._callback)
            self._stream.start()
        except sd.PortAudioError as e:  # pragma: no cover
            raise RuntimeError(
                f"no usable audio output device ({e}). In WSL there is often no sound device: "
                "run this from Windows Python in PowerShell instead, or set up PulseAudio/WSLg."
            ) from e

    def handle(self, ev) -> None:
        """Queue a scheduled event for playing at its time.

        Parameters
        ----------
        ev : SchedEvent
            The event.
        """
        # sample position "now" is mixer.pos; schedule relative to it, with 50 ms of safety margin
        start = self.mixer.pos + int((ev.time - self._time()) * self.sr) + int(0.05 * self.sr)
        self.mixer.add_async(start, as_params(ev.value), ev.duration, track=getattr(ev, "channel", None))

    def hush(self) -> None:
        """Drop all playing and queued notes (reverb and echo tails keep ringing)."""
        self.mixer.clear()

    def stop_all(self) -> None:
        """Silence at once, reverb and echo tails included (what pause and stop use)."""
        self.mixer.silence()

    def set_volume(self, value: float) -> None:
        """Set the master volume (see :meth:`Mixer.set_volume`).

        Parameters
        ----------
        value : float
            0 to 2.
        """
        self.mixer.set_volume(value)

    def set_track_volume(self, track, value: float) -> None:
        """Set one track's fader (see :meth:`Mixer.set_track_volume`).

        Parameters
        ----------
        track : str
            The track name.
        value : float
            0 to 2.
        """
        self.mixer.set_track_volume(track, value)

    def levels(self) -> dict:
        """How loud each track is now (see :meth:`Mixer.levels`).

        Returns
        -------
        dict
            ``{track: loudness}``.
        """
        return self.mixer.levels()

    def set_silenced(self, names) -> None:
        """Say which tracks are silent (see :meth:`Mixer.set_silenced`).

        Parameters
        ----------
        names : iterable of str
            The tracks to silence.
        """
        self.mixer.set_silenced(names)

    def _callback(self, outdata, frames, time_info, status):
        outdata[:] = self.mixer.process(frames)

    def close(self) -> None:
        """Stop the sound card stream and the mixer."""
        self._stream.stop()
        self._stream.close()
        self.mixer.close()


class PulseSink:
    """Real-time playback through PulseAudio's ``pacat`` (works in WSL2/WSLg without PortAudio).

    Needs the ``pacat`` command (``apt install pulseaudio-utils``) and a reachable PulseAudio server; WSLg provides one at
    ``/mnt/wslg/PulseServer``.

    Parameters
    ----------
    sr : int, default 44100
        The sample rate in hertz.
    blocksize : int, default 512
        The size of the blocks written to the pipe.
    latency_ms : int, default 40
        The latency asked of PulseAudio.

    Raises
    ------
    RuntimeError
        If ``pacat`` is missing or cannot start.

    Attributes
    ----------
    mixer : Mixer
        The mixer that makes the sound.
    lookahead : float
        How many seconds ahead the scheduler runs (0.6).
    """

    lookahead = 0.6  # seconds the scheduler runs ahead; gives dense bars time to be synthesised

    def __init__(self, sr: int = SR, blocksize: int = BLOCK, latency_ms: int = 40):
        import shutil
        import time

        exe = shutil.which("pacat")
        if not exe:
            raise RuntimeError("PulseSink needs the 'pacat' command: sudo apt install pulseaudio-utils")
        self.sr, self.blocksize = sr, blocksize
        self.mixer = Mixer(sr)
        self._time = time.perf_counter
        self._stop = threading.Event()
        def die_with_parent():  # Linux: pacat gets SIGTERM if we are killed, so no orphan keeps playing
            try:
                import ctypes
                import signal

                ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG
            except Exception:
                pass

        self._proc = subprocess.Popen(
            [exe, "--playback", "--raw", "--format=float32le", f"--rate={sr}", "--channels=2",
             f"--latency-msec={latency_ms}", "--client-name=pytidal"],
            stdin=subprocess.PIPE, stderr=subprocess.PIPE,
            preexec_fn=die_with_parent if os.name == "posix" else None)
        try:  # keep the pipe small so we never run far ahead of the sound card (Linux only)
            import fcntl

            fcntl.fcntl(self._proc.stdin.fileno(), 1031, 4096 * 2)  # F_SETPIPE_SZ
        except Exception:
            pass
        time.sleep(0.15)
        if self._proc.poll() is not None:
            err = self._proc.stderr.read().decode(errors="replace").strip()
            raise RuntimeError(f"pacat could not start ({err or 'no PulseAudio server?'}). "
                               "In WSL2 you need WSLg (Windows 11 / recent WSL) for sound.")
        self._t0 = self._time()
        self._thread = threading.Thread(target=self._run, name="pytidal-pulse", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            block = self.mixer.process(self.blocksize)
            try:
                self._proc.stdin.write(block.astype("<f4").tobytes())
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                break

    def handle(self, ev) -> None:
        """Queue a scheduled event for playing at its time.

        Parameters
        ----------
        ev : SchedEvent
            The event.
        """
        start = int((ev.time - self._t0) * self.sr)  # absolute position on the sample timeline
        self.mixer.add_async(start, as_params(ev.value), ev.duration, track=getattr(ev, "channel", None))

    def hush(self) -> None:
        """Drop all playing and queued notes (reverb and echo tails keep ringing)."""
        self.mixer.clear()

    def stop_all(self) -> None:
        """Silence at once, reverb and echo tails included (what pause and stop use)."""
        self.mixer.silence()

    def set_volume(self, value: float) -> None:
        """Set the master volume (see :meth:`Mixer.set_volume`).

        Parameters
        ----------
        value : float
            0 to 2.
        """
        self.mixer.set_volume(value)

    def set_track_volume(self, track, value: float) -> None:
        """Set one track's fader (see :meth:`Mixer.set_track_volume`).

        Parameters
        ----------
        track : str
            The track name.
        value : float
            0 to 2.
        """
        self.mixer.set_track_volume(track, value)

    def levels(self) -> dict:
        """How loud each track is now (see :meth:`Mixer.levels`).

        Returns
        -------
        dict
            ``{track: loudness}``.
        """
        return self.mixer.levels()

    def set_silenced(self, names) -> None:
        """Say which tracks are silent (see :meth:`Mixer.set_silenced`).

        Parameters
        ----------
        names : iterable of str
            The tracks to silence.
        """
        self.mixer.set_silenced(names)

    def close(self) -> None:
        """Stop the playing thread, close the pipe and stop the mixer."""
        self._stop.set()
        try:
            self._proc.stdin.close()
        except Exception:
            pass
        self._proc.terminate()
        self.mixer.close()
