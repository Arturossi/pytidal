"""SoundFont 2 (``.sf2``) reader and note player, numpy only.

Written from the public SoundFont 2.04 technical specification, not from any other implementation.

What it does:

* reads the file (samples are memory-mapped, so a 145 MB font costs almost no memory);
* finds the zones that answer to a note (key and velocity ranges, preset and instrument levels);
* plays them: pitch-shifts the sample with cubic interpolation, loops it while the note is held, and shapes it with the
  font's volume envelope, attenuation, velocity and low-pass filter.

What it leaves out is the modulator table (mod-wheel and controller routings); see the README for the current list.

Inspect a font from the command line::

    python -m pytidal.sf2 FluidR3_GM.sf2 [text to search for in preset names]
"""
from __future__ import annotations

import math
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import numpy as np


class SoundFontError(ValueError):
    """The file is not a SoundFont 2 that can be read."""


# generator numbers (spec section 8.1.2)
G_START, G_END, G_STARTLOOP, G_ENDLOOP, G_START_COARSE = 0, 1, 2, 3, 4
G_FILTER_FC, G_FILTER_Q, G_END_COARSE, G_PAN = 8, 9, 12, 17
G_VOL_DELAY, G_VOL_ATTACK, G_VOL_HOLD, G_VOL_DECAY, G_VOL_SUSTAIN, G_VOL_RELEASE = 33, 34, 35, 36, 37, 38
G_INSTRUMENT, G_KEY_RANGE, G_VEL_RANGE, G_STARTLOOP_COARSE = 41, 43, 44, 45
G_ATTENUATION, G_ENDLOOP_COARSE, G_COARSE_TUNE, G_FINE_TUNE = 48, 50, 51, 52
G_SAMPLE_ID, G_SAMPLE_MODES, G_SCALE_TUNING, G_ROOT_KEY = 53, 54, 56, 58
G_EXCLUSIVE = 57
# modulation generators: a low-frequency oscillator (modulation or vibrato) and a second envelope can move the pitch,
# the filter cutoff and the loudness. The values are in cents (pitch, filter) or centibels (volume).
G_MOD_LFO_PITCH, G_VIB_LFO_PITCH, G_MOD_ENV_PITCH = 5, 6, 7
G_MOD_LFO_FILTER, G_MOD_ENV_FILTER, G_MOD_LFO_VOLUME = 10, 11, 13
G_MOD_LFO_DELAY, G_MOD_LFO_FREQ, G_VIB_LFO_DELAY, G_VIB_LFO_FREQ = 21, 22, 23, 24
G_MOD_ENV_DELAY, G_MOD_ENV_ATTACK, G_MOD_ENV_HOLD, G_MOD_ENV_DECAY, G_MOD_ENV_SUSTAIN, G_MOD_ENV_RELEASE = 25, 26, 27, 28, 29, 30
_MODULATORS = (G_MOD_LFO_PITCH, G_VIB_LFO_PITCH, G_MOD_ENV_PITCH, G_MOD_LFO_FILTER, G_MOD_ENV_FILTER, G_MOD_LFO_VOLUME)

_DEFAULTS = {G_FILTER_FC: 13500, G_VOL_DELAY: -12000, G_VOL_ATTACK: -12000, G_VOL_HOLD: -12000,
             G_VOL_DECAY: -12000, G_VOL_SUSTAIN: 0, G_VOL_RELEASE: -12000, G_SCALE_TUNING: 100, G_ROOT_KEY: -1}
# generators a preset may add to (offsets); everything else only means something inside an instrument
_ADDITIVE = {5, 6, 7, 8, 9, 10, 11, 13, 15, 16, 17, *range(21, 41), 48, 51, 52, 56}
_UNSIGNED = {G_INSTRUMENT, G_SAMPLE_ID, G_SAMPLE_MODES}

_PHDR = np.dtype([("name", "S20"), ("program", "<u2"), ("bank", "<u2"), ("bag", "<u2"),
                  ("library", "<u4"), ("genre", "<u4"), ("morph", "<u4")])
_BAG = np.dtype([("gen", "<u2"), ("mod", "<u2")])
_GEN = np.dtype([("oper", "<u2"), ("raw", "<u2")])
_INST = np.dtype([("name", "S20"), ("bag", "<u2")])
_SHDR = np.dtype([("name", "S20"), ("start", "<u4"), ("end", "<u4"), ("loop_start", "<u4"), ("loop_end", "<u4"),
                  ("rate", "<u4"), ("root", "u1"), ("correction", "i1"), ("link", "<u2"), ("kind", "<u2")])


def _s16(raw: int) -> int:
    return raw - 65536 if raw >= 32768 else raw


def _text(b: bytes) -> str:
    return b.split(b"\0", 1)[0].decode("latin-1").strip()


@dataclass
class Sample:
    """One sample of a font, as the ``shdr`` chunk describes it.

    Attributes
    ----------
    name : str
        The sample's name.
    start, end : int
        Where it lies in the font's sample pool, in sample points.
    loop_start, loop_end : int
        The loop, in sample points of the pool.
    rate : int
        The sample rate in hertz.
    root : int
        The MIDI key at which the sample sounds at its own pitch.
    correction : int
        A tuning correction in cents.
    link : int
        The linked sample (the other channel of a stereo pair).
    kind : int
        The sample type (mono, right, left, linked, ...).
    """
    name: str
    start: int
    end: int
    loop_start: int
    loop_end: int
    rate: int
    root: int
    correction: int
    link: int
    kind: int


@dataclass
class Layer:
    """One sample, with the key and velocity range it answers to and its resolved generators.

    Attributes
    ----------
    key, vel : tuple of int
        The first and last key and velocity the layer answers to.
    sample : int
        The index of the sample.
    gens : dict
        The generators with preset and instrument levels combined.
    """
    key: tuple
    vel: tuple
    sample: int
    gens: dict


@dataclass
class Preset:
    """An instrument of a font (a program in a bank).

    Attributes
    ----------
    name : str
        The preset's name.
    bank, program : int
        Where it is: bank 0 holds the General MIDI instruments, bank 128 the drum kits.
    zones : list
        The zones as read from the file; resolved on first use into ``layers``.
    layers : list or None
        The resolved layers (see :meth:`SoundFont.layers`).
    """
    name: str
    bank: int
    program: int
    zones: list = field(default_factory=list)       # (generators, is_global) as read; resolved lazily
    layers: list | None = None


MAX_KEY_STRETCH = 12    # a note this many semitones outside an instrument's samples still plays, stretched
TARGET_RMS = 0.30       # loudest quarter-second of a reference note after balancing (see SoundFont.trim)
PEAK_LIMIT = 1.0        # ...but no louder than this peak, so sharp sounds (woodblock, kalimba) are not boosted wildly


class _Geometry(NamedTuple):
    start: int       # first sample of the layer in the pool
    end: int
    ls: int          # loop start and end, relative to `start`
    le: int
    ratio: float     # pool samples read per output sample (pitch and rate)
    looped: bool


def _merge(*dicts) -> dict:
    out: dict = {}
    for d in dicts:
        if d:
            out.update(d)
    return out


def _intersect(a: tuple, b: tuple):
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    return (lo, hi) if lo <= hi else None


class SoundFont:
    """A loaded SoundFont: its presets, instruments and samples, and the means to play a note.

    Use :meth:`SoundFont.load` to read a file.

    Attributes
    ----------
    path : str
        The file.
    info : dict
        The font's information (name, version, copyright, ...).
    samples : list of Sample
        Every sample.
    presets : dict
        ``(bank, program)`` to :class:`Preset`.
    instruments : list
        The font's instruments.
    compressed : bool
        Whether this is an ``.sf3`` font (every sample a small Ogg Vorbis file).
    """
    def __init__(self):
        self.path = ""
        self.info: dict = {}
        self.samples: list[Sample] = []
        self.presets: dict = {}                       # (bank, program) -> Preset
        self.instruments: list = []                   # (name, global gens, [zone gens])
        self._pool = None
        self._low24 = None
        self.id = None
        self._trim: dict = {}
        self.compressed = False                          # .sf3: every sample is a small Ogg Vorbis file
        self._decoded: dict = {}
        self._raw = None
        self._smpl = (0, 0)

    # ---- reading -----------------------------------------------------------------------------
    @classmethod
    def load(cls, path) -> "SoundFont":
        """Read a SoundFont file.

        Parameters
        ----------
        path : str or path-like
            The ``.sf2`` (or ``.sf3``) file.

        Returns
        -------
        SoundFont
            The font. The samples stay on disk (memory-mapped) until they are played.

        Raises
        ------
        SoundFontError
            If the file is missing, too small or not a SoundFont.
        """
        p = Path(path)
        if not p.is_file():
            raise SoundFontError(f"soundfont not found: {path}")
        if p.stat().st_size < 12:
            raise SoundFontError(f"{path} is too small to be a SoundFont")
        font = cls()
        font.path = str(p)
        font.id = (str(p.resolve()), p.stat().st_mtime_ns, p.stat().st_size)
        mm = np.memmap(p, dtype=np.uint8, mode="r")
        raw = memoryview(mm)
        if bytes(raw[:4]) != b"RIFF" or bytes(raw[8:12]) != b"sfbk":
            raise SoundFontError(f"{path} is not a SoundFont (.sf2) file")
        try:
            font._parse(raw)
        except (struct.error, IndexError, KeyError, ValueError) as err:
            if isinstance(err, SoundFontError):
                raise
            raise SoundFontError(f"{path} is damaged or truncated ({err})") from err
        return font

    @staticmethod
    def _walk(raw, pos: int, end: int):
        while pos + 8 <= end:
            cid = bytes(raw[pos:pos + 4])
            size = struct.unpack_from("<I", raw, pos + 4)[0]
            if pos + 8 + size > end:
                raise SoundFontError("a chunk runs past the end of the file")
            yield cid, pos + 8, size
            pos += 8 + size + (size & 1)

    def _parse(self, raw) -> None:
        total = min(len(raw), 8 + struct.unpack_from("<I", raw, 4)[0])
        tables: dict = {}
        for cid, data, size in self._walk(raw, 12, total):
            if cid != b"LIST":
                continue
            kind = bytes(raw[data:data + 4])
            for sid, sdata, ssize in self._walk(raw, data + 4, data + size):
                if kind == b"INFO":
                    self._info_chunk(raw, sid, sdata, ssize)
                elif kind == b"sdta":
                    if sid == b"smpl":
                        self._smpl = (sdata, ssize)
                        self._pool = np.frombuffer(raw, dtype="<i2", count=ssize // 2, offset=sdata)
                    elif sid == b"sm24":
                        self._low24 = np.frombuffer(raw, dtype=np.uint8, count=ssize, offset=sdata)
                elif kind == b"pdta":
                    tables[sid] = (sdata, ssize)
        self._raw = raw
        if self._pool is None:
            raise SoundFontError("the file has no sample data (smpl chunk)")
        if self._low24 is not None and len(self._low24) < len(self._pool):
            self._low24 = None                           # an incomplete 24-bit extension is ignored
        need = [b"phdr", b"pbag", b"pgen", b"inst", b"ibag", b"igen", b"shdr"]
        missing = [n.decode() for n in need if n not in tables]
        if missing:
            raise SoundFontError(f"the file is missing the {', '.join(missing)} table(s)")

        def table(name, dtype):
            off, size = tables[name]
            return np.frombuffer(raw, dtype=dtype, count=size // dtype.itemsize, offset=off)

        shdr = table(b"shdr", _SHDR)[:-1]                # the last record is the terminator
        for s in shdr:
            self.samples.append(Sample(_text(bytes(s["name"])), int(s["start"]), int(s["end"]), int(s["loop_start"]),
                                       int(s["loop_end"]), int(s["rate"]), int(s["root"]), int(s["correction"]),
                                       int(s["link"]), int(s["kind"])))
            if self.samples[-1].kind & 0x10:
                self.compressed = True
        if self.compressed:
            import importlib.util

            if importlib.util.find_spec("soundfile") is None:
                raise SoundFontError("this font stores compressed samples (.sf3); reading them needs "
                                     "the soundfile package (pip install soundfile)")
        ibag, igen, inst = table(b"ibag", _BAG), table(b"igen", _GEN), table(b"inst", _INST)
        for i in range(len(inst) - 1):
            glob, zones = self._zones(ibag, igen, int(inst[i]["bag"]), int(inst[i + 1]["bag"]), G_SAMPLE_ID)
            self.instruments.append((_text(bytes(inst[i]["name"])), glob, zones))
        pbag, pgen, phdr = table(b"pbag", _BAG), table(b"pgen", _GEN), table(b"phdr", _PHDR)
        for i in range(len(phdr) - 1):
            glob, zones = self._zones(pbag, pgen, int(phdr[i]["bag"]), int(phdr[i + 1]["bag"]), G_INSTRUMENT)
            preset = Preset(_text(bytes(phdr[i]["name"])), int(phdr[i]["bank"]), int(phdr[i]["program"]))
            preset.zones = [glob, zones]
            self.presets[(preset.bank, preset.program)] = preset

    @staticmethod
    def _zones(bags, gens, first: int, last: int, terminal: int):
        """(global generators or None, [generator dicts]) of one preset or instrument."""
        glob, zones = None, []
        for b in range(first, last):
            g0, g1 = int(bags[b]["gen"]), int(bags[b + 1]["gen"])
            d = {int(gens[i]["oper"]): int(gens[i]["raw"]) for i in range(g0, g1)}
            if g1 > g0 and int(gens[g1 - 1]["oper"]) == terminal:
                zones.append(d)
            elif b == first and d:
                glob = d
        return glob, zones

    def _info_chunk(self, raw, sid: bytes, data: int, size: int) -> None:
        if sid == b"ifil":
            self.info["version"] = struct.unpack_from("<HH", raw, data)
            return
        names = {b"INAM": "name", b"ICOP": "copyright", b"IENG": "engineers", b"ICMT": "comment",
                 b"isng": "engine", b"ISFT": "tool", b"ICRD": "date", b"IPRD": "product"}
        if sid in names:
            self.info[names[sid]] = _text(bytes(raw[data:data + size]))

    # ---- looking things up ---------------------------------------------------------------------
    def preset(self, program: int, bank: int = 0):
        """Look up a preset.

        Parameters
        ----------
        program : int
            The program number, 0 to 127.
        bank : int, default 0
            The bank (128 for drum kits).

        Returns
        -------
        Preset or None
            The preset, or ``None`` if the font has none there.
        """
        return self.presets.get((bank, program))

    def has_program(self, program: int, bank: int = 0) -> bool:
        """Whether the font has a preset.

        Parameters
        ----------
        program : int
            The program number.
        bank : int, default 0
            The bank.

        Returns
        -------
        bool
            ``True`` if the font has it.
        """
        return (bank, program) in self.presets

    def find(self, text: str) -> list:
        """Search the presets by name.

        Parameters
        ----------
        text : str
            Part of a preset name; the case does not matter.

        Returns
        -------
        list of Preset
            The presets whose name contains the text.
        """
        text = text.lower()
        return [p for p in self.presets.values() if text in p.name.lower()]

    def layers(self, preset: Preset) -> list:
        """Every sample zone of a preset, with preset and instrument settings combined.

        Parameters
        ----------
        preset : Preset
            The preset.

        Returns
        -------
        list of Layer
            The layers (cached on the preset after the first call).
        """
        if preset.layers is not None:
            return preset.layers
        pre_global, pre_zones = preset.zones
        out = []
        for pz in pre_zones:
            pre = _merge(pre_global, pz)
            inst_index = pre.get(G_INSTRUMENT)
            if inst_index is None or inst_index >= len(self.instruments):
                continue
            _, inst_global, inst_zones = self.instruments[inst_index]
            pre_key = _range(pre.get(G_KEY_RANGE))
            pre_vel = _range(pre.get(G_VEL_RANGE))
            for iz in inst_zones:
                ins = _merge(inst_global, iz)
                sample = ins.get(G_SAMPLE_ID)
                if sample is None or sample >= len(self.samples):
                    continue
                key = _intersect(pre_key, _range(ins.get(G_KEY_RANGE)))
                vel = _intersect(pre_vel, _range(ins.get(G_VEL_RANGE)))
                if key is None or vel is None:
                    continue
                gens = {}
                for oper in set(_DEFAULTS) | set(ins) | set(pre):
                    if oper in (G_KEY_RANGE, G_VEL_RANGE, G_INSTRUMENT, G_SAMPLE_ID):
                        continue
                    value = _signed(oper, ins[oper]) if oper in ins else _DEFAULTS.get(oper, 0)
                    if oper in _ADDITIVE and oper in pre:
                        value += _signed(oper, pre[oper])
                    gens[oper] = value
                out.append(Layer(key, vel, sample, gens))
        preset.layers = out
        return out

    # ---- playing ------------------------------------------------------------------------------
    def _decode(self, index: int) -> np.ndarray:
        """The whole decoded sample (float32) of a compressed (.sf3) sample, cached."""
        data = self._decoded.get(index)
        if data is None:
            import io

            import soundfile

            s = self.samples[index]
            base, size = self._smpl
            blob = bytes(self._raw[base + s.start: base + min(s.end, size)])
            try:
                pcm, _ = soundfile.read(io.BytesIO(blob), dtype="float32", always_2d=True)
            except Exception as err:                     # a damaged Ogg stream
                raise SoundFontError(f"sample {s.name!r} could not be decoded ({err})") from err
            data = np.ascontiguousarray(pcm[:, 0])
            self._decoded[index] = data
        return data

    def _read(self, start: int, end: int, sample: int | None = None) -> np.ndarray:
        if sample is not None and self.samples[sample].kind & 0x10:
            data = self._decode(sample)
            start, end = max(0, start), min(len(data), end)
            return data[start:end] if end > start else np.zeros(0, dtype=np.float32)
        start, end = max(0, start), min(len(self._pool), end)
        if end <= start:
            return np.zeros(0, dtype=np.float32)
        hi = self._pool[start:end]
        if self._low24 is not None:
            return ((hi.astype(np.int32) * 256 + self._low24[start:end]) / 8388608.0).astype(np.float32)
        return hi.astype(np.float32) / 32768.0

    def render(self, program: int, key: float, velocity: int, gate: float, sr: int, bank: int = 0,
               tail: float | None = None, font_envelope: bool = True):
        """Play one note.

        Parameters
        ----------
        program : int
            The preset's program number.
        key : float
            The MIDI note number; fractions detune.
        velocity : int
            The strength, 1 to 127.
        gate : float
            The seconds the key is held.
        sr : int
            The sample rate to render at, in hertz.
        bank : int, default 0
            The bank (128 for drums).
        tail : float, optional
            Seconds added after the gate for the release (used with ``font_envelope=False``).
        font_envelope : bool, default True
            Use the font's own volume envelope; with ``False`` the caller shapes the note.

        Returns
        -------
        numpy.ndarray or None
            A stereo float32 array ``(frames, 2)``, or ``None`` when the preset has nothing for that note.
        """
        preset = self.preset(program, bank)
        if preset is None:
            return None
        vel = int(min(max(velocity, 1), 127))
        pool = self.layers(preset)
        k = round(key)
        hit = [layer for layer in pool if layer.key[0] <= k <= layer.key[1] and layer.vel[0] <= vel <= layer.vel[1]]
        if not hit and bank != DRUM_BANK:       # (a drum key without a drum is silence, never another drum)
            # a note just outside what the instrument was recorded for (a contrabass above its range, say):
            # stretch the nearest zone rather than drop to silence, up to MAX_KEY_STRETCH semitones away
            near = [layer for layer in pool if layer.vel[0] <= vel <= layer.vel[1]]
            if near:
                dist = lambda layer: max(layer.key[0] - k, k - layer.key[1], 0)
                best = min(dist(layer) for layer in near)
                if best <= MAX_KEY_STRETCH:
                    hit = [layer for layer in near if dist(layer) == best]
        if not hit:
            return None
        geometry = [self._geometry(layer, key, sr) for layer in hit]
        gate_n = max(1, int(gate * sr))
        if font_envelope:
            release = max(2.0 ** (layer.gens[G_VOL_RELEASE] / 1200.0) for layer in hit)
            total = gate_n + max(1, int(min(release * 0.8, 20.0) * sr))
        else:
            total = gate_n + max(0, int((tail or 0.0) * sr))
        total = min(total, 40 * sr)
        if not any(geo.looped for geo in geometry):
            # only one-shot samples: nothing is left to play once the longest of them has ended, however
            # long the font's release is (a xylophone note would otherwise be 8 seconds of silence)
            total = min(total, max(int((geo.end - geo.start) / geo.ratio) + 16 for geo in geometry))
        out = np.zeros((max(total, 1), 2), dtype=np.float32)
        for layer, geo in zip(hit, geometry):
            self._add_layer(out, layer, geo, vel, gate_n, sr, font_envelope)
        return out

    def exclusive_class(self, program: int, key: int, bank: int = 128, velocity: int = 100) -> int:
        """The exclusive class of a drum.

        Sounds of one class cut each other off: a closed hi-hat ends an open one still ringing.

        Parameters
        ----------
        program : int
            The kit's program number.
        key : int
            The drum's key.
        bank : int, default 128
            The bank.
        velocity : int, default 100
            The velocity, which can select between layers.

        Returns
        -------
        int
            The class (1 and up), or 0 for none.
        """
        preset = self.preset(program, bank)
        if preset is None:
            return 0
        for layer in self.layers(preset):
            if layer.key[0] <= key <= layer.key[1] and layer.vel[0] <= velocity <= layer.vel[1]:
                return int(layer.gens.get(G_EXCLUSIVE, 0))
        return 0

    def _geometry(self, layer: Layer, key: float, sr: int) -> "_Geometry":
        """Where a layer's sample lives in the pool, its loop, and how fast to read it for this key."""
        s, g = self.samples[layer.sample], layer.gens
        first, last = (0, len(self._decode(layer.sample))) if s.kind & 0x10 else (s.start, s.end)
        start = first + g.get(G_START, 0) + 32768 * g.get(G_START_COARSE, 0)
        end = last + g.get(G_END, 0) + 32768 * g.get(G_END_COARSE, 0)
        loop_start = (first if s.kind & 0x10 else 0) + s.loop_start + g.get(G_STARTLOOP, 0) + 32768 * g.get(G_STARTLOOP_COARSE, 0)
        loop_end = (first if s.kind & 0x10 else 0) + s.loop_end + g.get(G_ENDLOOP, 0) + 32768 * g.get(G_ENDLOOP_COARSE, 0)
        root = g[G_ROOT_KEY] if g.get(G_ROOT_KEY, -1) >= 0 else (s.root if s.root < 128 else 60)
        cents = ((key - root) * g.get(G_SCALE_TUNING, 100) + 100 * g.get(G_COARSE_TUNE, 0)
                 + g.get(G_FINE_TUNE, 0) + s.correction)
        ratio = 2.0 ** (cents / 1200.0) * s.rate / sr
        ls, le = loop_start - start, loop_end - start
        looped = (g.get(G_SAMPLE_MODES, 0) & 3) in (1, 3) and 0 <= ls < le <= end - start
        return _Geometry(start, end, ls, le, ratio, looped)

    def _add_layer(self, out, layer: Layer, geo: "_Geometry", vel: int, gate_n: int, sr: int,
                   font_envelope: bool) -> None:
        g = layer.gens
        start, end, ls, le, ratio, looped = geo
        n = out.shape[0]
        pitch, filt, vol = _modulators(g, gate_n, n, sr)
        if pitch is None:
            positions = np.arange(n) * ratio
        else:                                    # vibrato and pitch envelopes change how fast the sample is read
            positions = np.concatenate([[0.0], np.cumsum(ratio * 2.0 ** (pitch / 1200.0))[:-1]])
        needed = int(positions[-1]) + 8
        if looped:
            data = self._read(start, start + le, layer.sample)
            period = data[ls:le]
            reps = max(1, -(-(needed - le) // len(period)) + 2) if needed > le else 1
            data = np.concatenate([data, np.tile(period, reps)]) if reps > 1 or needed > le else data
        else:
            data = self._read(start, min(end, start + needed + 8), layer.sample)
        if len(data) < 2:
            return
        x = _cubic(data, positions)
        if font_envelope:
            x *= _volume_envelope(g, gate_n, n, sr)
        if vol is not None:
            x *= (10.0 ** (vol / 200.0)).astype(np.float32)
        gain = 10.0 ** (-max(g.get(G_ATTENUATION, 0), -960) / 200.0) * (vel / 127.0) ** 2
        fc_cents = g.get(G_FILTER_FC, 13500)
        q_cb = max(g.get(G_FILTER_Q, 0), 0)
        if filt is not None:
            cents = fc_cents + filt
            if float(cents.min()) < 1200 * np.log2(min(0.45 * sr, 19000) / 8.176):
                x = _swept_lowpass(x, cents, q_cb, sr)
        else:
            fc = 8.176 * 2.0 ** (fc_cents / 1200.0)
            if fc < 0.45 * sr and fc < 19000:
                x = _lowpass(x, fc, sr, q_cb)
        angle = (min(max(g.get(G_PAN, 0), -500), 500) / 1000.0 + 0.5) * (math.pi / 2)
        out[:, 0] += x * np.float32(gain * math.cos(angle))
        out[:, 1] += x * np.float32(gain * math.sin(angle))

    def trim(self, program: int, bank: int = 0, target_rms: float = TARGET_RMS,
             peak_limit: float = PEAK_LIMIT, stereo: bool = False, key: int = 60) -> float:
        """A gain that brings a preset to a typical loudness.

        Measured once on a 2 s note at velocity 100: the loudest quarter-second must reach about ``target_rms``, but never so
        much that the peak passes ``peak_limit`` (short, sharp sounds such as a woodblock are held back by the peak rather than
        boosted by their quiet tail). ``TARGET_RMS`` was chosen so that a soundfont note is about as loud as the built-in
        synthesised instrument of the same name, which keeps the ``gain(...)`` values already in a song meaningful.

        Parameters
        ----------
        program : int
            The preset's program number.
        bank : int, default 0
            The bank.
        target_rms : float
            The loudness to reach.
        peak_limit : float
            The peak that must not be passed.
        stereo : bool, default False
            Measure the total power of both channels instead of the mono mix-down, so a note is equally loud in either mode.
        key : int, default 60
            The note to measure with.

        Returns
        -------
        float
            The gain to multiply the preset by.
        """
        k = (bank, program, stereo, key)
        if k not in self._trim:
            sr = 44100
            note = self.render(program, key, 100, 2.0, sr, bank)
            trim = 1.0
            if note is not None:
                if stereo:      # sqrt(L^2 + R^2) per frame: a centred mono sample [.707x, .707x] reads as x
                    mono = np.sqrt(note[:, 0].astype(np.float64) ** 2 + note[:, 1].astype(np.float64) ** 2)
                    mono = mono.astype(np.float32)
                else:
                    mono = (note[:, 0] + note[:, 1]) / math.sqrt(2)
                block = sr // 4
                energy = np.concatenate([[0.0], np.cumsum(mono.astype(np.float64) ** 2)])
                if len(mono) > block:
                    loudest = float(np.sqrt(np.max((energy[block:] - energy[:-block]) / block)))
                else:
                    loudest = float(np.sqrt(energy[-1] / max(len(mono), 1)))
                peak = float(np.abs(mono).max())
                if loudest > 1e-6:
                    trim = target_rms / loudest
                    if peak > 1e-6:
                        trim = min(trim, peak_limit / peak)
                    trim = min(max(trim, 0.05), 30.0)
            self._trim[k] = trim
        return self._trim[k]


def _range(raw):
    return (0, 127) if raw is None else (raw & 0xFF, raw >> 8)


def _signed(oper: int, raw: int) -> int:
    return raw if oper in _UNSIGNED else _s16(raw)


def _cubic(x: np.ndarray, pos: np.ndarray) -> np.ndarray:
    """Catmull-Rom interpolation of x at fractional positions (zero beyond the end)."""
    n = len(x)
    i = np.floor(pos).astype(np.int64)
    f = (pos - i).astype(np.float32)
    clip = lambda k: np.clip(k, 0, n - 1)
    xm1, x0, x1, x2 = x[clip(i - 1)], x[clip(i)], x[clip(i + 1)], x[clip(i + 2)]
    a = -0.5 * xm1 + 1.5 * x0 - 1.5 * x1 + 0.5 * x2
    b = xm1 - 2.5 * x0 + 2.0 * x1 - 0.5 * x2
    c = -0.5 * xm1 + 0.5 * x1
    y = ((a * f + b) * f + c) * f + x0
    y[i >= n - 1] = 0.0
    return y.astype(np.float32)


def _volume_envelope(g: dict, gate_n: int, n: int, sr: int) -> np.ndarray:
    """Delay, attack (linear), hold, decay (falling 100 dB per decay-time), sustain, and release."""
    tc = lambda oper: 2.0 ** (g.get(oper, -12000) / 1200.0)
    delay, attack, hold = tc(G_VOL_DELAY), tc(G_VOL_ATTACK), tc(G_VOL_HOLD)
    decay, release = tc(G_VOL_DECAY), tc(G_VOL_RELEASE)
    sustain_db = min(max(g.get(G_VOL_SUSTAIN, 0), 0) / 10.0, 100.0)
    t = np.arange(n) / sr
    amp = np.zeros(n)
    t_att1 = delay + attack
    t_hold1 = t_att1 + hold
    rising = (t >= delay) & (t < t_att1)
    amp[rising] = (t[rising] - delay) / attack
    amp[(t >= t_att1) & (t < t_hold1)] = 1.0
    falling = t >= t_hold1
    db = np.minimum(100.0 * (t[falling] - t_hold1) / decay, sustain_db)
    amp[falling] = 10.0 ** (-db / 20.0)
    if gate_n < n:
        level = amp[gate_n - 1] if gate_n > 0 else 0.0
        after = t[gate_n:] - gate_n / sr
        amp[gate_n:] = level * 10.0 ** (-(100.0 / release) * after / 20.0)
    return amp.astype(np.float32)


def _fast_len(n: int) -> int:
    """The next length at or above n whose only prime factors are 2, 3 and 5 (the FFT is much quicker on those)."""
    m = max(n, 1)
    while True:
        k = m
        for p in (2, 3, 5):
            while k % p == 0:
                k //= p
        if k == 1:
            return m
        m += 1


def _response(ratio, q_cb: float):
    """Magnitude of a 2nd-order low-pass at f/fc = ratio. With no resonance (Q = 0) it is the smooth
    1/sqrt(1+r^4); a font's initialFilterQ (centibels) raises a peak of about that many dB at the cutoff."""
    if q_cb <= 0:
        return 1.0 / np.sqrt(1.0 + ratio ** 4)
    q = 0.70710678 * 10.0 ** (min(q_cb, 960.0) / 200.0)
    return 1.0 / np.sqrt((1.0 - ratio ** 2) ** 2 + (ratio / q) ** 2)


def _lowpass(x: np.ndarray, fc: float, sr: int, q_cb: float = 0.0) -> np.ndarray:
    """A 2nd-order low-pass (magnitude 1/sqrt(1+(f/fc)^4), plus a resonant peak if q_cb > 0) applied through the
    FFT; zero-padded, so the end of the note does not wrap round to its start."""
    n = len(x)
    size = _fast_len(n + n // 8)
    spec = np.fft.rfft(x.astype(np.float32), size)
    f = np.fft.rfftfreq(size, 1 / sr).astype(np.float32)
    spec *= _response(f / np.float32(fc), q_cb).astype(np.float32)
    return np.fft.irfft(spec, size)[:n].astype(np.float32)


def _swept_lowpass(x: np.ndarray, cents: np.ndarray, q_cb: float, sr: int) -> np.ndarray:
    """A low-pass whose cutoff (absolute cents, one value per sample) moves over the note."""
    from .audio import _stft_apply

    n = len(x)

    def response(freqs, t_mid):
        idx = np.clip((t_mid * sr).astype(int), 0, n - 1)
        corner = np.clip(8.176 * 2.0 ** (cents[idx] / 1200.0), 20.0, 0.49 * sr)
        return _response(freqs[None, :] / corner[:, None], q_cb)

    return _stft_apply(x.astype(np.float64), response, sr).astype(np.float32)


def _lfo(freq_cents: float, delay_tc: float, n: int, sr: int) -> np.ndarray:
    """A triangle LFO (-1..1) that starts at 0 after its delay, as the SoundFont spec describes."""
    t = np.maximum(np.arange(n) / sr - 2.0 ** (delay_tc / 1200.0), 0.0)
    p = (8.176 * 2.0 ** (min(max(freq_cents, -16000), 4500) / 1200.0) * t) % 1.0
    return np.where(p < 0.25, 4 * p, np.where(p < 0.75, 2 - 4 * p, 4 * p - 4))


def _mod_envelope(g: dict, gate_n: int, n: int, sr: int) -> np.ndarray:
    """The modulation envelope (0..1): delay, linear attack, hold, linear decay to the sustain level, release."""
    tc = lambda oper: 2.0 ** (g.get(oper, -12000) / 1200.0)
    delay, attack, hold, decay, release = (tc(G_MOD_ENV_DELAY), tc(G_MOD_ENV_ATTACK), tc(G_MOD_ENV_HOLD),
                                           tc(G_MOD_ENV_DECAY), tc(G_MOD_ENV_RELEASE))
    sustain = 1.0 - min(max(g.get(G_MOD_ENV_SUSTAIN, 0), 0), 1000) / 1000.0
    t = np.arange(n) / sr
    t1 = delay + attack
    t2 = t1 + hold
    env = np.zeros(n)
    rising = (t >= delay) & (t < t1)
    env[rising] = (t[rising] - delay) / attack
    env[(t >= t1) & (t < t2)] = 1.0
    after = t >= t2
    env[after] = np.maximum(1.0 - (t[after] - t2) / decay, sustain)
    if gate_n < n:
        level = env[gate_n - 1] if gate_n > 0 else 0.0
        env[gate_n:] = level * np.maximum(1.0 - (t[gate_n:] - gate_n / sr) / release, 0.0)
    return env


def _modulators(g: dict, gate_n: int, n: int, sr: int):
    """(pitch in cents, filter cents added, volume in centibels) per sample, from the layer's LFOs and envelope;
    each is None when the font does not use it."""
    if not any(g.get(o, 0) for o in _MODULATORS):
        return None, None, None
    mod_lfo = vib_lfo = env = None
    if g.get(G_MOD_LFO_PITCH, 0) or g.get(G_MOD_LFO_FILTER, 0) or g.get(G_MOD_LFO_VOLUME, 0):
        mod_lfo = _lfo(g.get(G_MOD_LFO_FREQ, 0), g.get(G_MOD_LFO_DELAY, -12000), n, sr)
    if g.get(G_VIB_LFO_PITCH, 0):
        vib_lfo = _lfo(g.get(G_VIB_LFO_FREQ, 0), g.get(G_VIB_LFO_DELAY, -12000), n, sr)
    if g.get(G_MOD_ENV_PITCH, 0) or g.get(G_MOD_ENV_FILTER, 0):
        env = _mod_envelope(g, gate_n, n, sr)
    pitch = filt = vol = None
    if mod_lfo is not None and g.get(G_MOD_LFO_PITCH, 0):
        pitch = mod_lfo * g[G_MOD_LFO_PITCH]
    if vib_lfo is not None:
        pitch = (0 if pitch is None else pitch) + vib_lfo * g[G_VIB_LFO_PITCH]
    if env is not None and g.get(G_MOD_ENV_PITCH, 0):
        pitch = (0 if pitch is None else pitch) + env * g[G_MOD_ENV_PITCH]
    if mod_lfo is not None and g.get(G_MOD_LFO_FILTER, 0):
        filt = mod_lfo * g[G_MOD_LFO_FILTER]
    if env is not None and g.get(G_MOD_ENV_FILTER, 0):
        filt = (0 if filt is None else filt) + env * g[G_MOD_ENV_FILTER]
    if mod_lfo is not None and g.get(G_MOD_LFO_VOLUME, 0):
        vol = mod_lfo * g[G_MOD_LFO_VOLUME]
    return pitch, filt, vol


# ---- General MIDI names ---------------------------------------------------------------------------------
GM_NAMES = (
    "acoustic_grand_piano bright_acoustic_piano electric_grand_piano honkytonk_piano electric_piano_1 "
    "electric_piano_2 harpsichord clavinet celesta glockenspiel music_box vibraphone marimba xylophone "
    "tubular_bells dulcimer drawbar_organ percussive_organ rock_organ church_organ reed_organ accordion "
    "harmonica tango_accordion acoustic_guitar_nylon acoustic_guitar_steel electric_guitar_jazz "
    "electric_guitar_clean electric_guitar_muted overdriven_guitar distortion_guitar guitar_harmonics "
    "acoustic_bass electric_bass_finger electric_bass_pick fretless_bass slap_bass_1 slap_bass_2 "
    "synth_bass_1 synth_bass_2 violin viola cello contrabass tremolo_strings pizzicato_strings "
    "orchestral_harp timpani string_ensemble_1 string_ensemble_2 synth_strings_1 synth_strings_2 "
    "choir_aahs voice_oohs synth_choir orchestra_hit trumpet trombone tuba muted_trumpet french_horn "
    "brass_section synth_brass_1 synth_brass_2 soprano_sax alto_sax tenor_sax baritone_sax oboe "
    "english_horn bassoon clarinet piccolo flute recorder pan_flute blown_bottle shakuhachi whistle "
    "ocarina lead_1_square lead_2_sawtooth lead_3_calliope lead_4_chiff lead_5_charang lead_6_voice "
    "lead_7_fifths lead_8_bass_lead pad_1_new_age pad_2_warm pad_3_polysynth pad_4_choir pad_5_bowed "
    "pad_6_metallic pad_7_halo pad_8_sweep fx_1_rain fx_2_soundtrack fx_3_crystal fx_4_atmosphere "
    "fx_5_brightness fx_6_goblins fx_7_echoes fx_8_scifi sitar banjo shamisen koto kalimba bagpipe fiddle "
    "shanai tinkle_bell agogo steel_drums woodblock taiko_drum melodic_tom synth_drum reverse_cymbal "
    "guitar_fret_noise breath_noise seashore bird_tweet telephone_ring helicopter applause gunshot"
).split()

_ALIASES = {"piano": 0, "epiano1": 4, "epiano2": 5, "organ": 16, "bandoneon": 23, "guitar": 24, "bass": 32,
            "strings": 48, "voices": 52, "choir": 52, "horn": 60, "brass": 61, "sax": 65, "flute": 73}


def _squash(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


_BY_NAME = {_squash(n): i for i, n in enumerate(GM_NAMES)}
_BY_NAME.update({_squash(k): v for k, v in _ALIASES.items()})
assert len(GM_NAMES) == 128


def gm_program(sound: str):
    """The General MIDI program number for a sound name.

    Parameters
    ----------
    sound : str
        A name such as ``"gm_violin"`` or ``"gm_acoustic_grand_piano"``; case, spaces and underscores do not matter after
        the prefix, and short names like ``gm_piano`` and ``gm_bass`` work.

    Returns
    -------
    int or None
        The program (0 to 127), or ``None`` if the name is not a ``gm_`` instrument.

    Examples
    --------
    >>> from pytidal.sf2 import gm_program
    >>> gm_program("gm_violin"), gm_program("gm_piano"), gm_program("bd")
    (40, 0, None)
    """
    name = sound.lower()
    if not name.startswith("gm_"):
        return None
    return _BY_NAME.get(_squash(name[3:]))


# ---- drum kits (General MIDI percussion lives in bank 128; each key is one drum) ------------------------------
DRUM_BANK = 128

KITS = {"standard": 0, "std": 0, "room": 8, "power": 16, "electronic": 24, "808": 25, "tr808": 25, "jazz": 32,
        "brush": 40, "brushes": 40, "orchestra": 48, "sfx": 56}

# the General MIDI percussion key of each drum name pytidal knows (the built-in synth has the first six)
PIECES = {"bd": 36, "sn": 38, "rim": 37, "cp": 39, "hh": 42, "ph": 44, "oh": 46, "lt": 41, "mt": 47, "ht": 50,
          "cr": 49, "rd": 51, "cb": 56, "tamb": 54, "shaker": 70, "clave": 75}


def kit_program(kit) -> int:
    """The program number of a drum kit.

    Parameters
    ----------
    kit : str or int
        A kit name (``"808"``, ``"jazz"``, ``"standard"``, ...) or a program number (0, 8, 16, 24, 25, 32, ...).

    Returns
    -------
    int
        The program number in the drum bank.

    Raises
    ------
    ValueError
        If the name is not a kit and not a number.

    Examples
    --------
    >>> from pytidal.sf2 import kit_program
    >>> kit_program("808"), kit_program("jazz"), kit_program(16)
    (25, 32, 16)
    """
    text = str(kit).strip().lower()
    if text.endswith(".0"):
        text = text[:-2]
    if text in KITS:
        return KITS[text]
    try:
        return int(text)
    except ValueError:
        raise ValueError(f"unknown drum kit {kit!r}; use one of: {', '.join(sorted(set(KITS)))} or a program number")


def kit_for(font, kit) -> int | None:
    """Choose the kit to use in a font.

    Parameters
    ----------
    font : SoundFont
        The font.
    kit : str or int
        The kit that was asked for (see :func:`kit_program`).

    Returns
    -------
    int or None
        The kit the font has: the one asked for, else the nearest standard one of its group, else the standard kit (General
        MIDI's rule); ``None`` if the font has no drum kits at all.
    """
    program = kit_program(kit)
    for candidate in (program, program - program % 8, 0):
        if font.has_program(candidate, DRUM_BANK):
            return candidate
    return None


# ---- command line: python -m pytidal.sf2 FILE [search text] ------------------------------------------------------
def main(argv=None) -> int:
    """The ``python -m pytidal.sf2`` command: list the presets of a font.

    Parameters
    ----------
    argv : list of str, optional
        ``[font file, text to search for in the preset names]``; ``sys.argv[1:]`` by default.

    Returns
    -------
    int
        The exit status: 0 on success, 1 if the font cannot be read, 2 if no file was given.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(__doc__)
        return 2
    try:
        font = SoundFont.load(args[0])
    except SoundFontError as err:
        print(f"error: {err}")
        return 1
    info = font.info
    print(f"{info.get('name', '(no name)')}   SoundFont {'.'.join(map(str, info.get('version', ('?',))))}"
          f"   {len(font.presets)} presets, {len(font.instruments)} instruments, {len(font.samples)} samples")
    for key in ("copyright", "engineers", "comment"):
        if info.get(key):
            print(f"{key}: {info[key]}")
    wanted = args[1].lower() if len(args) > 1 else None
    rows = sorted(font.presets.values(), key=lambda p: (p.bank, p.program))
    shown = 0
    for p in rows:
        gm = GM_NAMES[p.program] if p.bank == 0 and p.program < 128 else ""
        if wanted and wanted not in p.name.lower() and wanted not in gm:
            continue
        print(f"  bank {p.bank:3d} program {p.program:3d}  {p.name:<22} {('gm_' + gm) if gm else ''}")
        shown += 1
        if shown >= 400 and not wanted:
            print("  ... (give a search text to narrow the list)")
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
