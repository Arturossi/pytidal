"""The reverb is written for speed (delay lines as contiguous slices, one stage at a time over a whole block). This test keeps the
simple, slow version of the same algorithm as a reference: the two must give exactly the same samples, whatever the block size."""
import math
import unittest

import numpy as np

from pytidal.audio import _ALLPASS, _COMB, _REVERB_NORM, _SOFTEN, _Reverb, _size_to_feedback


class ReferenceReverb:
    """Freeverb with softened comb loops, written plainly: small chunks, delay lines indexed with a modulo."""

    def __init__(self, sr, feedback, damp):
        k = sr / 44100
        self.g, self.sr, self.damp = feedback, sr, damp
        self.chunk = max(16, int(min(_ALLPASS) * k))
        self.ar = np.arange(self.chunk)
        self.combs = [[[np.zeros(int((d + ch * 23) * k)), 0, 0.0] for d in _COMB] for ch in (0, 1)]
        self.allp = [[[np.zeros(int((d + ch * 23) * k)), 0] for d in _ALLPASS] for ch in (0, 1)]
        self.last = np.zeros(2)
        self.lp = np.zeros(2)

    def process(self, x):
        n = len(x)
        out = np.empty((n, 2))
        for i in range(0, n, self.chunk):
            seg = x[i:i + self.chunk]
            m = len(seg)
            for ch in (0, 1):
                acc = np.zeros(m)
                for c in self.combs[ch]:
                    buf, ptr, last = c
                    idx = (ptr + self.ar[:m]) % len(buf)
                    o = buf[idx]
                    previous = np.concatenate(([last], o[:-1]))      # each loop averages neighbouring samples
                    buf[idx] = seg + self.g * ((1 - _SOFTEN) * o + _SOFTEN * previous)
                    c[2] = o[-1]
                    c[1] = (ptr + m) % len(buf)
                    acc += o
                for a in self.allp[ch]:
                    buf, ptr = a
                    idx = (ptr + self.ar[:m]) % len(buf)
                    o = buf[idx]
                    buf[idx] = acc + 0.5 * o
                    a[1] = (ptr + m) % len(buf)
                    acc = -acc + o
                out[i:i + m, ch] = acc
        out *= _REVERB_NORM
        smooth = out.copy()
        smooth[1:] = 0.5 * (out[1:] + out[:-1])
        smooth[0] = 0.5 * (out[0] + self.last)
        self.last = out[-1].copy()
        if self.damp > 0:
            fc = 12000.0 * (1.0 - self.damp) + 1000.0
            a = math.exp(-2 * math.pi * fc / self.sr)
            smooth = self.one_pole(smooth, a)
        return smooth

    def one_pole(self, x, a):
        out = np.empty_like(x)
        step = 32
        powers = a ** np.arange(1, step + 1)
        inverse = a ** -np.arange(step)
        for i in range(0, len(x), step):
            seg = x[i:i + step]
            m = len(seg)
            acc = np.cumsum(seg * inverse[:m, None], axis=0) * (1 - a)
            out[i:i + m] = acc * (a ** np.arange(m))[:, None] + self.lp[None, :] * powers[:m, None]
            self.lp = out[i + m - 1].copy()
        return out


def through(reverb, signal, block):
    return np.concatenate([reverb.process(signal[i:i + block]) for i in range(0, len(signal), block)])


class ReverbTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(7)
        self.signal = rng.standard_normal(30000) * 0.3
        self.signal[12000:] *= 0.1                                                    # a tail that rings out

    def test_the_fast_reverb_gives_exactly_the_reference_samples(self):
        for sr, size, damp, block in ((44100, 0.5, 0.0, 512), (44100, 1.0, 0.6, 512), (22050, 0.2, 0.0, 512),
                                      (48000, 0.7, 0.3, 333), (44100, 0.5, 0.0, 1500), (44100, 0.5, 0.0, 17)):
            fast = through(_Reverb(sr, _size_to_feedback(size), damp), self.signal, block)
            slow = through(ReferenceReverb(sr, _size_to_feedback(size), damp), self.signal, block)
            self.assertTrue(np.array_equal(fast, slow), (sr, size, damp, block))

    def test_the_block_size_does_not_change_the_sound(self):
        whole = _Reverb(44100, _size_to_feedback(0.5), 0.0).process(self.signal)
        for block in (512, 333, 100, 4096):
            pieces = through(_Reverb(44100, _size_to_feedback(0.5), 0.0), self.signal, block)
            self.assertTrue(np.array_equal(whole, pieces), block)

    def test_the_tail_rings_out_and_the_reverb_reports_when_it_is_empty(self):
        reverb = _Reverb(44100, _size_to_feedback(0.0), 0.0)
        reverb.process(self.signal[:2000])
        self.assertFalse(reverb.drained())
        silence = np.zeros(512)
        for _ in range(400):
            reverb.process(silence)
        self.assertTrue(reverb.drained())


if __name__ == "__main__":
    unittest.main()
