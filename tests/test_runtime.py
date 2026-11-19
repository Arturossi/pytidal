import os
import socket
import tempfile
import unittest
import wave

import numpy as np

from pytidal import Clock, ListSink, Scheduler, mini, s, note
from pytidal.audio import mix_voices, render, render_voice, write_wav
from pytidal.osc import SuperDirtSink, decode_message, encode_bundle, encode_message


class FakeTime:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class SchedulerTests(unittest.TestCase):
    def make(self, cps=1.0):
        ft = FakeTime()
        sink = ListSink()
        sched = Scheduler(sink, clock=Clock(cps, now=ft), lookahead=0.1)
        return ft, sink, sched

    def test_events_sent_once_with_correct_times(self):
        ft, sink, sched = self.make(cps=1.0)
        sched.set("d1", s("bd sn"))
        for _ in range(40):  # 2 seconds in 50 ms steps
            ft.t += 0.05
            sched.tick()
        got = [(round(e.cycle, 3), e.value["s"]) for e in sink.events]
        self.assertEqual(got[:4], [(0.0, "bd"), (0.5, "sn"), (1.0, "bd"), (1.5, "sn")])
        self.assertEqual(len(set(e.cycle for e in sink.events)), len(sink.events))
        self.assertAlmostEqual(sink.events[1].time, 100.5, places=6)
        self.assertAlmostEqual(sink.events[1].duration, 0.5, places=6)

    def test_cps_change_does_not_jump(self):
        ft, sink, sched = self.make(cps=1.0)
        sched.set("d1", s("hh*4"))
        for _ in range(10):
            ft.t += 0.1
            sched.tick()
        sched.set_cps(2.0)
        for _ in range(10):
            ft.t += 0.1
            sched.tick()
        cycles = [e.cycle for e in sink.events]
        self.assertEqual(cycles, sorted(cycles))
        self.assertEqual(len(cycles), len(set(cycles)))
        # 1 s at 1 cps + 1 s at 2 cps = 3 cycles (+ lookahead) => 12 events
        self.assertGreaterEqual(len(cycles), 12)

    def test_hush_and_replace(self):
        ft, sink, sched = self.make()
        sched.set("d1", s("bd"))
        ft.t += 0.5
        sched.tick()
        sched.hush()
        n = len(sink.events)
        ft.t += 2
        sched.tick()
        self.assertEqual(len(sink.events), n)

    def test_broken_pattern_does_not_stop_others(self):
        ft, sink, sched = self.make()
        errors = []
        sched.on_error = lambda name, exc: errors.append(name)
        from pytidal import Pattern

        def boom(span):
            raise RuntimeError("x")

        sched.set("bad", Pattern(boom))
        sched.set("good", s("bd*4"))
        ft.t += 1
        sched.tick()
        self.assertEqual(errors, ["bad"])
        self.assertGreaterEqual(len(sink.events), 4)


class OscTests(unittest.TestCase):
    def test_message_roundtrip(self):
        data = encode_message("/dirt/play", ["s", "bd", "gain", 0.5, "orbit", 1])
        self.assertEqual(len(data) % 4, 0)
        addr, args = decode_message(data)
        self.assertEqual(addr, "/dirt/play")
        self.assertEqual(args, ["s", "bd", "gain", 0.5, "orbit", 1])

    def test_bundle_header(self):
        b = encode_bundle(1000.0, [encode_message("/x", [1])])
        self.assertTrue(b.startswith(b"#bundle\0"))
        self.assertEqual(len(b) % 4, 0)

    def test_sink_sends_udp(self):
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rx.bind(("127.0.0.1", 0))
        rx.settimeout(2)
        port = rx.getsockname()[1]
        sink = SuperDirtSink(port=port)
        ft = FakeTime()
        sched = Scheduler(sink, clock=Clock(1.0, now=ft))
        sched.set("d1", s("bd:3").gain(0.8))
        ft.t += 0.5
        sched.tick()
        data, _ = rx.recvfrom(4096)
        self.assertTrue(data.startswith(b"#bundle\0"))
        msg = data[20:]  # 8 header + 8 timetag + 4 size
        addr, args = decode_message(msg)
        self.assertEqual(addr, "/dirt/play")
        d = dict(zip(args[::2], args[1::2]))
        self.assertEqual(d["s"], "bd")
        self.assertEqual(d["n"], 3.0)
        self.assertAlmostEqual(d["gain"], 0.8, places=5)
        self.assertAlmostEqual(d["cps"], 1.0)
        sink.close()
        rx.close()


class AudioTests(unittest.TestCase):
    def test_drums_and_synths_render(self):
        for name in ("bd", "sn", "hh", "oh", "cp", "rim", "sine", "saw", "square", "tri", "noise"):
            buf = render_voice({"s": name, "note": 57}, 0.25)
            self.assertEqual(buf.shape[1], 2, name)
            self.assertGreater(float(np.abs(buf).max()), 0.05, name)
            self.assertLessEqual(float(np.abs(buf).max()), 1.0, name)
        self.assertIsNone(render_voice({"s": "nonsense"}, 0.25))

    def test_pitch_is_right(self):
        sr = 44100
        buf = render_voice({"s": "sine", "note": 69, "release": 0.01}, 1.0, sr)[:, 0]
        spec = np.abs(np.fft.rfft(buf))
        freq = np.argmax(spec) * sr / len(buf)
        self.assertAlmostEqual(freq, 440.0, delta=2.0)

    def test_pan_and_cutoff(self):
        left = render_voice({"s": "sine", "note": 60, "pan": 0}, 0.2)
        self.assertGreater(np.abs(left[:, 0]).max(), 10 * np.abs(left[:, 1]).max())
        bright = render_voice({"s": "saw", "note": 60}, 0.3)[:, 0]
        dull = render_voice({"s": "saw", "note": 60, "cutoff": 300}, 0.3)[:, 0]
        self.assertLess(np.abs(np.diff(dull)).mean(), np.abs(np.diff(bright)).mean())

    def test_render_places_events_in_time(self):
        audio = render(s("~ bd"), cycles=1, cps=1.0, tail=0.5)
        self.assertEqual(audio.shape[0], int(1.5 * 44100))
        first = np.abs(audio[:, 0]).argmax()
        self.assertGreater(first, 0.5 * 44100)
        self.assertLess(np.abs(audio[: int(0.49 * 44100)]).max(), 1e-6)

    def test_render_accepts_notes_and_strings(self):
        audio = render(note("c3 e3 g3"), cycles=1, cps=1.0)
        self.assertGreater(np.abs(audio).max(), 0.05)
        audio2 = render("bd sn", cycles=1, cps=1.0)
        self.assertGreater(np.abs(audio2).max(), 0.05)

    def test_write_wav(self):
        audio = render(s("bd"), cycles=1, cps=1.0)
        path = os.path.join(tempfile.mkdtemp(), "t.wav")
        write_wav(path, audio)
        with wave.open(path) as w:
            self.assertEqual((w.getnchannels(), w.getframerate(), w.getsampwidth()), (2, 44100, 2))
            self.assertEqual(w.getnframes(), len(audio))

    def test_mixer(self):
        a = np.ones((100, 2), dtype=np.float32)
        voices = [[10, a], [500, a]]
        out = mix_voices(voices, 0, 64)
        self.assertEqual(float(out[9, 0]), 0.0)
        self.assertEqual(float(out[10, 0]), 1.0)
        self.assertEqual(len(voices), 2)
        out = mix_voices(voices, 64, 64)  # first voice ends at 110
        self.assertEqual(float(out[45, 0]), 1.0)
        self.assertEqual(float(out[46, 0]), 0.0)
        self.assertEqual(len(voices), 1)


if __name__ == "__main__":
    unittest.main()
