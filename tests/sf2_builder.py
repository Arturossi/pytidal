"""Builds small valid SoundFont 2 files for the tests, so no real soundfont is needed.

Written from the SoundFont 2.04 file format: RIFF 'sfbk' with INFO, sdta and pdta lists.
"""
import struct

import numpy as np

# generator numbers used by the tests
ROOT_KEY, SAMPLE_MODES, COARSE, FINE, ATTENUATION, PAN = 58, 54, 51, 52, 48, 17
FILTER_FC = 8
V_DELAY, V_ATTACK, V_HOLD, V_DECAY, V_SUSTAIN, V_RELEASE = 33, 34, 35, 36, 37, 38
KEY_RANGE, VEL_RANGE, INSTRUMENT, SAMPLE_ID = 43, 44, 41, 53


def _name(text: str) -> bytes:
    raw = text.encode("ascii")[:19]
    return raw + b"\0" * (20 - len(raw))


def _chunk(cid: bytes, data: bytes) -> bytes:
    return cid + struct.pack("<I", len(data)) + data + (b"\0" if len(data) % 2 else b"")


def _list(kind: bytes, *chunks: bytes) -> bytes:
    return _chunk(b"LIST", kind + b"".join(chunks))


def _text(cid: bytes, text: str) -> bytes:
    raw = text.encode("ascii") + b"\0"
    return _chunk(cid, raw + (b"\0" if len(raw) % 2 else b""))


def _gen(oper: int, amount) -> bytes:
    if oper in (KEY_RANGE, VEL_RANGE):
        return struct.pack("<HBB", oper, amount[0], amount[1])
    if oper in (INSTRUMENT, SAMPLE_ID, SAMPLE_MODES):
        return struct.pack("<HH", oper, amount)
    return struct.pack("<Hh", oper, amount)


def sine_cycle(points=100, amp=20000):
    """One cycle of a sine as int16."""
    return (np.sin(2 * np.pi * np.arange(points) / points) * amp).astype(np.int16)


def sine(freq, rate=44100, seconds=1.0, amp=20000):
    t = np.arange(int(rate * seconds)) / rate
    return (np.sin(2 * np.pi * freq * t) * amp).astype(np.int16)


class SF2Builder:
    def __init__(self, name="Test Font", copyright="Copyright (c) test", version=(2, 1)):
        self.name, self.copyright, self.version = name, copyright, version
        self.pool, self.low = [], []
        self.pool_len = 0
        self.samples, self.instruments, self.presets = [], [], []
        self.ogg, self.ogg_len = [], 0                      # compressed samples (an .sf3 font)

    def add_sample(self, name, data, rate=44100, root=60, correction=0, loop=None, kind=1, link=0, low=None):
        """data: int16 samples. loop: (start, end) relative to the sample start. low: optional uint8 24-bit extras."""
        data = np.asarray(data, dtype="<i2")
        start = self.pool_len
        end = start + len(data)
        ls, le = (start + loop[0], start + loop[1]) if loop else (start, start)
        self.pool.append(data)
        self.pool.append(np.zeros(46, dtype="<i2"))
        self.low.append(np.asarray(low, dtype=np.uint8) if low is not None else np.zeros(len(data), dtype=np.uint8))
        self.low.append(np.zeros(46, dtype=np.uint8))
        self.pool_len = end + 46
        self.samples.append((name, start, end, ls, le, rate, root, correction, link, kind))
        return len(self.samples) - 1

    def add_ogg_sample(self, name, data, rate=44100, root=60, correction=0, loop=None, kind=1):
        """A sample stored as an Ogg Vorbis file (SoundFont 3). Loop points are relative to the sample's start."""
        import io

        import soundfile

        buf = io.BytesIO()
        soundfile.write(buf, np.asarray(data, dtype="<i2"), rate, format="OGG", subtype="VORBIS")
        blob = buf.getvalue()
        blob += b"\0" * (len(blob) & 1)
        start = self.ogg_len
        self.ogg.append(blob)
        self.ogg_len += len(blob)
        ls, le = loop if loop else (0, 0)
        self.samples.append((name, start, start + len(blob), ls, le, rate, root, correction, 0, kind | 0x10))
        return len(self.samples) - 1

    def add_instrument(self, name, zones, global_gens=None):
        """zones: [{"sample": idx, "key": (lo, hi), "vel": (lo, hi), "gens": {oper: amount}}]"""
        self.instruments.append((name, global_gens, zones))
        return len(self.instruments) - 1

    def add_preset(self, name, program, zones, bank=0, global_gens=None):
        """zones: [{"instrument": idx, "key": ..., "vel": ..., "gens": {...}}]"""
        self.presets.append((name, program, bank, global_gens, zones))
        return len(self.presets) - 1

    @staticmethod
    def _zone_gens(zone, terminal_oper, terminal_value):
        gens = b""
        if zone.get("key"):
            gens += _gen(KEY_RANGE, zone["key"])
        if zone.get("vel"):
            gens += _gen(VEL_RANGE, zone["vel"])
        for oper, amount in (zone.get("gens") or {}).items():
            gens += _gen(oper, amount)
        return gens + _gen(terminal_oper, terminal_value)

    def build(self, with_24=False) -> bytes:
        bags_i, gens_i, inst_rec = [], [], []
        for name, glob, zones in self.instruments:
            inst_rec.append(_name(name) + struct.pack("<H", len(bags_i)))
            if glob:
                bags_i.append(len(gens_i))
                gens_i += [b"".join(_gen(o, a) for o, a in glob.items())]
            for z in zones:
                bags_i.append(len(gens_i))
                gens_i.append(self._zone_gens(z, SAMPLE_ID, z["sample"]))
        inst_rec.append(_name("EOI") + struct.pack("<H", len(bags_i)))
        # generator index of each bag: count generators (each 4 bytes) cumulatively
        ibag, igen_bytes, count = b"", b"", 0
        for g in gens_i:
            ibag += struct.pack("<HH", count, 0)
            count += len(g) // 4
            igen_bytes += g
        ibag += struct.pack("<HH", count, 0)
        igen_bytes += struct.pack("<HH", 0, 0)

        pgens, phdr = [], []
        for name, program, bank, glob, zones in self.presets:
            phdr.append(_name(name) + struct.pack("<HHHIII", program, bank, len(pgens), 0, 0, 0))
            if glob:
                pgens.append(b"".join(_gen(o, a) for o, a in glob.items()))
            for z in zones:
                pgens.append(self._zone_gens(z, INSTRUMENT, z["instrument"]))
        phdr.append(_name("EOP") + struct.pack("<HHHIII", 0, 0, len(pgens), 0, 0, 0))
        pbag, pgen_bytes, count = b"", b"", 0
        for g in pgens:
            pbag += struct.pack("<HH", count, 0)
            count += len(g) // 4
            pgen_bytes += g
        pbag += struct.pack("<HH", count, 0)
        pgen_bytes += struct.pack("<HH", 0, 0)

        shdr = b"".join(_name(n) + struct.pack("<IIIIIBbHH", s, e, ls, le, rate, root, corr, link, kind)
                        for n, s, e, ls, le, rate, root, corr, link, kind in self.samples)
        shdr += _name("EOS") + struct.pack("<IIIIIBbHH", 0, 0, 0, 0, 0, 0, 0, 0, 0)

        pool = b"".join(self.ogg) if self.ogg else (np.concatenate(self.pool).astype("<i2").tobytes() if self.pool else b"")
        sdta = [_chunk(b"smpl", pool)]
        if with_24:
            sdta.append(_chunk(b"sm24", np.concatenate(self.low).tobytes()))
        info = [_chunk(b"ifil", struct.pack("<HH", *((3, 0) if self.ogg else self.version))), _text(b"isng", "EMU8000"),
                _text(b"INAM", self.name), _text(b"ICOP", self.copyright)]
        pdta = [_chunk(b"phdr", b"".join(phdr)), _chunk(b"pbag", pbag), _chunk(b"pmod", b"\0" * 10),
                _chunk(b"pgen", pgen_bytes), _chunk(b"inst", b"".join(inst_rec)), _chunk(b"ibag", ibag),
                _chunk(b"imod", b"\0" * 10), _chunk(b"igen", igen_bytes), _chunk(b"shdr", shdr)]
        body = b"sfbk" + _list(b"INFO", *info) + _list(b"sdta", *sdta) + _list(b"pdta", *pdta)
        return b"RIFF" + struct.pack("<I", len(body)) + body

    def save(self, path, with_24=False):
        with open(path, "wb") as fh:
            fh.write(self.build(with_24))
        return path        # the caller owns the file; the test temp folders are left to the OS
