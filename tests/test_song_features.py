"""Features needed to port a full Strudel song: arp, arrange, ADSR, instruments, FM, reverb, delay."""
import os
import tempfile
import time
import unittest

import numpy as np

from pytidal import ListSink, Scheduler, arrange, cat, note, pure, s, stack
from pytidal.audio import (Mixer, _Delay, _Reverb, adsr, render, render_voice, write_wav,
                           INSTRUMENT_NAMES)
from pytidal.repl import main as cli_main


def vals(p, cycle=0):
    return [e.value for e in p.first_cycle(cycle) if e.has_onset()]


def dominant_freq(buf, sr=44100):
    spec = np.abs(np.fft.rfft(buf * np.hanning(len(buf))))
    return int(np.argmax(spec)) * sr / len(buf)


class ArpTests(unittest.TestCase):
    def test_arp_indexes_into_chord_in_written_order(self):
        p = note("[c3,e3,g3,b3]").arp("0 1 2 3")
        self.assertEqual([v["note"] for v in vals(p)], [48, 52, 55, 59])

    def test_arp_index_wraps_and_can_repeat(self):
        p = note("[c3,e3,g3]").arp("0 2 4 1")
        # chord has 3 notes: index 4 wraps to 1 (e3)
        self.assertEqual([v["note"] for v in vals(p)], [48, 55, 52, 52])

    def test_arp_pattern_changes_per_cycle_and_per_chord(self):
        p = note("<[c3,e3] [d3,f3]>").arp("<[0 1] [1 0]>")
        self.assertEqual([v["note"] for v in vals(p, 0)], [48, 52])
        self.assertEqual([v["note"] for v in vals(p, 1)], [53, 50])

    def test_arp_events_fill_the_chord_whole(self):
        ev = [e for e in note("[c3,e3,g3,b3]").arp("0 1 2 3").first_cycle()]
        self.assertEqual([(e.whole.begin, e.whole.end) for e in ev][-1], (0.75, 1))

    def test_arp_named_modes(self):
        chord = note("[c3,e3,g3]")
        self.assertEqual([v["note"] for v in vals(chord.arp("up"))], [48, 52, 55])
        self.assertEqual([v["note"] for v in vals(chord.arp("down"))], [55, 52, 48])
        self.assertEqual([v["note"] for v in vals(chord.arp("updown"))], [48, 52, 55, 52])

    def test_two_chords_per_cycle(self):
        p = note("[c3,e3] [g3,b3]").arp("0 1")
        self.assertEqual([v["note"] for v in vals(p)], [48, 52, 55, 59])


class ArrangeTests(unittest.TestCase):
    def test_sections_play_in_order_and_loop(self):
        a = arrange((2, cat("a", "b")), (1, pure("c")))
        self.assertEqual([vals(a, c) for c in range(6)], [["a"], ["b"], ["c"], ["a"], ["b"], ["c"]])

    def test_each_section_starts_at_its_own_cycle_zero(self):
        a = arrange((1, pure("x")), (2, cat("a", "b")))
        self.assertEqual([vals(a, c) for c in range(3)], [["x"], ["a"], ["b"]])

    def test_sections_may_be_stacks(self):
        a = arrange((1, stack("a", "b")), (1, "c"))
        self.assertEqual(sorted(vals(a, 0)), ["a", "b"])
        self.assertEqual(vals(a, 1), ["c"])


class EnvelopeTests(unittest.TestCase):
    def test_adsr_shape(self):
        sr = 1000
        env = adsr(2000, 1000, 0.1, 0.2, 0.5, 0.5, sr)
        self.assertAlmostEqual(float(env[0]), 0.0, places=3)
        self.assertAlmostEqual(float(env[100]), 1.0, places=2)      # end of attack
        self.assertAlmostEqual(float(env[300]), 0.5, places=2)      # end of decay -> sustain
        self.assertAlmostEqual(float(env[900]), 0.5, places=2)      # holding
        self.assertAlmostEqual(float(env[1250]), 0.25, places=2)    # halfway through release
        self.assertAlmostEqual(float(env[1600]), 0.0, places=3)

    def test_release_from_before_sustain_is_continuous(self):
        env = adsr(2000, 50, 0.1, 0.2, 0.5, 0.5, 1000)  # note ends mid-attack
        self.assertLess(float(env[50]), 0.6)
        self.assertTrue(np.all(np.diff(env[50:]) <= 1e-9))

    def test_sustain_zero_decays_to_silence_before_the_note_ends(self):
        buf = render_voice({"s": "sine", "note": 60, "decay": 0.1, "sustain": 0, "gain": 1}, 2.0)
        self.assertLess(float(np.abs(buf[int(0.5 * 44100):]).max()), 1e-4)
        self.assertGreater(float(np.abs(buf[: int(0.05 * 44100)]).max()), 0.05)

    def test_attack_fades_in(self):
        buf = render_voice({"s": "tri", "note": 60, "attack": 0.5}, 2.0)
        early = float(np.abs(buf[: int(0.05 * 44100)]).max())
        late = float(np.abs(buf[int(0.6 * 44100): int(0.9 * 44100)]).max())
        self.assertLess(early, 0.2 * late)

    def test_gain_curve_is_squared(self):
        full = float(np.abs(render_voice({"s": "sine", "note": 60, "gain": 1.0}, 0.5)).max())
        half = float(np.abs(render_voice({"s": "sine", "note": 60, "gain": 0.5}, 0.5)).max())
        self.assertAlmostEqual(half / full, 0.25, places=2)


class InstrumentTests(unittest.TestCase):
    def test_every_instrument_renders_at_the_right_pitch(self):
        for name in INSTRUMENT_NAMES:
            if name == "gm_choir_aahs":
                continue  # formant filter moves the loudest partial
            buf = render_voice({"s": name, "note": 57, "gain": 1.0, "attack": 0.01}, 1.0)
            self.assertIsNotNone(buf, name)
            f0 = dominant_freq(buf[:, 0])
            self.assertTrue(abs(f0 - 220) < 6 or abs(f0 - 440) < 8 or abs(f0 - 880) < 15,
                            f"{name}: dominant {f0:.1f} Hz")
            self.assertGreater(float(np.abs(buf).max()), 0.02, name)

    def test_choir_is_loud_enough_and_finite(self):
        buf = render_voice({"s": "gm_choir_aahs", "note": 50, "attack": 0.3, "release": 0.5}, 1.5)
        self.assertTrue(np.isfinite(buf).all())
        self.assertGreater(float(np.abs(buf).max()), 0.02)

    def test_bells_decay_basses_pluck(self):
        for name in ("gm_celesta", "gm_glockenspiel", "gm_acoustic_bass"):
            buf = render_voice({"s": name, "note": 48}, 2.0)[:, 0]
            first = float(np.abs(buf[:4410]).max())
            later = float(np.abs(buf[int(1.0 * 44100): int(1.2 * 44100)]).max())
            self.assertLess(later, 0.2 * first, name)

    def test_cello_and_violin_sustain_while_held(self):
        for name in ("gm_cello", "gm_violin"):
            buf = render_voice({"s": name, "note": 55, "attack": 0.1}, 2.0)[:, 0]
            mid = float(np.abs(buf[int(1.0 * 44100): int(1.5 * 44100)]).max())
            self.assertGreater(mid, 0.03, name)

    def test_unknown_gm_name_still_makes_sound_but_unknown_name_is_silent(self):
        self.assertIsNotNone(render_voice({"s": "gm_kalimba", "note": 60}, 0.5))
        self.assertIsNone(render_voice({"s": "nope", "note": 60}, 0.5))

    def test_fm_adds_sidebands(self):
        plain = render_voice({"s": "sine", "note": 57, "gain": 1.0, "release": 0.01}, 1.0)[:, 0]
        fm = render_voice({"s": "sine", "note": 57, "gain": 1.0, "release": 0.01, "fm": 2, "fmh": 3}, 1.0)[:, 0]

        def partials(x):
            spec = np.abs(np.fft.rfft(x))
            return int((spec > 0.05 * spec.max()).sum())

        self.assertGreater(partials(fm), 3 * partials(plain))

    def test_filters_use_lpf_hpf_aliases(self):
        dull = s("x").lpf(500).first_cycle()[0].value
        self.assertEqual(dull["cutoff"], 500)
        self.assertEqual(s("x").hpf(300).first_cycle()[0].value["hcutoff"], 300)


class EffectsTests(unittest.TestCase):
    def test_reverb_is_stable_and_has_a_tail(self):
        rv = _Reverb()
        imp = np.zeros(512)
        imp[0] = 1.0
        out = [rv.process(imp)] + [rv.process(np.zeros(512)) for _ in range(300)]
        sig = np.concatenate(out)
        self.assertTrue(np.isfinite(sig).all())
        self.assertGreater(float(np.abs(sig[44100 // 4: 44100 // 2]).max()), 1e-4)   # still ringing at 0.25 s
        self.assertLess(float(np.abs(sig[-4410:]).max()), 1e-3)                        # gone after ~3 s

    def test_reverb_sits_under_the_dry_sound_for_noise(self):
        rv = _Reverb()
        x = np.random.default_rng(1).uniform(-1, 1, 44100 * 4) * 0.1
        y = np.concatenate([rv.process(x[i:i + 512]) for i in range(0, len(x) - 511, 512)])
        ratio = float(y[44100:].std() / x.std())
        self.assertTrue(0.15 < ratio < 0.5, ratio)

    def test_reverb_works_with_odd_block_sizes(self):
        rv = _Reverb()
        for n in (1, 7, 100, 128, 129, 1000):
            self.assertEqual(rv.process(np.ones(n) * 0.1).shape, (n, 2))

    def test_delay_echoes_at_the_delay_time(self):
        d = _Delay(time=0.25, feedback=0.5)
        x = np.zeros((44100, 2))
        x[0] = 1.0
        out = np.concatenate([d.process(x[i:i + 512]) for i in range(0, 44100 - 511, 512)])
        first = int(np.argmax(np.abs(out[:, 0]) > 0.4))
        self.assertAlmostEqual(first / 44100, 0.25, delta=0.001)
        second = int(np.argmax(np.abs(out[first + 1000:, 0]) > 0.2)) + first + 1000
        self.assertAlmostEqual((second - first) / 44100, 0.25, delta=0.001)
        self.assertAlmostEqual(float(out[second, 0]) / float(out[first, 0]), 0.5, places=2)

    def test_room_send_makes_a_tail_after_the_dry_note_ends(self):
        dry = render(note("c4").s("sine").gain(1).release(0.01), 1, 1.0, tail=2.0)
        wet = render(note("c4").s("sine").gain(1).release(0.01).room(0.8), 1, 1.0, tail=2.0)
        after = slice(int(1.2 * 44100), int(1.8 * 44100))
        self.assertLess(float(np.abs(dry[after]).max()), 1e-4)
        self.assertGreater(float(np.abs(wet[after]).max()), 0.002)

    def test_delay_send_repeats_the_note(self):
        dry = render(note("c4").s("sine").gain(1).decay(0.05).sustain(0), 1, 1.0, tail=1.0)
        wet = render(note("c4").s("sine").gain(1).decay(0.05).sustain(0).delay(0.8), 1, 1.0, tail=1.0)
        at_echo = slice(int(0.26 * 44100), int(0.32 * 44100))
        self.assertLess(float(np.abs(dry[at_echo]).max()), 1e-4)
        self.assertGreater(float(np.abs(wet[at_echo]).max()), 0.005)

    def test_mixer_async_voices_arrive_and_clear_works(self):
        m = Mixer()
        for i in range(6):
            m.add_async(i * 100, {"s": "gm_celesta", "note": 60 + i}, 0.3)
        deadline = time.time() + 5
        while len(m.voices) < 6 and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(m.voices), 6)
        self.assertGreater(float(np.abs(m.process(512)).max()), 0.001)
        m.clear()
        self.assertEqual(m.voices, [])
        m.close()

    def test_late_voices_are_clamped_to_now(self):
        m = Mixer()
        m.process(2048)
        m.add(0, {"s": "sine", "note": 60}, 0.2)
        self.assertGreaterEqual(m.voices[0][0], m.pos)

    def test_soft_limiter_keeps_output_in_range(self):
        m = Mixer(master=50.0)
        for _ in range(8):
            m.add(0, {"s": "bd", "gain": 1.0}, 0.2)
        self.assertLessEqual(float(np.abs(m.process(512)).max()), 1.0)


class SchedulerHooksTests(unittest.TestCase):
    def test_lookahead_comes_from_sink_and_hush_reaches_sink(self):
        class Sink(ListSink):
            lookahead = 0.6
            hushed = 0

            def hush(self):
                self.hushed += 1

        sink = Sink()
        sched = Scheduler(sink)
        self.assertEqual(sched.lookahead, 0.6)
        sched.hush()
        self.assertEqual(sink.hushed, 1)
        self.assertEqual(Scheduler(ListSink()).lookahead, 0.1)


class CliRenderTests(unittest.TestCase):
    def test_render_flag_writes_a_wav(self):
        d = tempfile.mkdtemp()
        song = os.path.join(d, "song.py")
        out = os.path.join(d, "out.wav")
        with open(song, "w", encoding="utf-8") as fh:
            fh.write('setcps(1)\nd1(s("bd sn"))\nd2(note("c3").s("gm_cello").room(.5))\n')
        self.assertEqual(cli_main([song, "--render", out, "--cycles", "2"]), 0)
        self.assertGreater(os.path.getsize(out), 100_000)


if __name__ == "__main__":
    unittest.main()
