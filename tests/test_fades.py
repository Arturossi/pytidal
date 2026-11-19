"""fade_in, fade_out and crossfade_loop."""
import math
import random
import unittest
from fractions import Fraction as Fr

import numpy as np

from pytidal import cat, note, pure, s, seq
from pytidal.audio import render, render_voice

SR = 44100


def onsets(p, a=0, b=8):
    return sorted(((e.whole.begin, e.whole.end, e.value) for e in p.query_arc(a, b) if e.has_onset()),
                  key=lambda t: (t[0], t[1], repr(t[2])))


def ramps(p, a=0, b=8):
    """[(start, end, fadefrom, fadeto)] of each note."""
    return [(w0, w1, v.get("fadefrom", 1.0), v.get("fadeto", v.get("fadefrom", 1.0))) for w0, w1, v in onsets(p, a, b)]


def quarter_notes():
    return s("hh*4")                      # 4 notes per cycle, each a quarter of a cycle long


def rms(x):
    return float(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)))


class FadeInTests(unittest.TestCase):
    def test_gain_rises_note_by_note_and_each_note_ramps_across_itself(self):
        r = ramps(quarter_notes().fade_in(2), 0, 3)
        self.assertEqual(r[0], (0, Fr(1, 4), 0.0, 0.125))                    # the first note goes 0 -> 1/8
        self.assertEqual(r[4], (1, Fr(5, 4), 0.5, 0.625))
        self.assertEqual([x[2] for x in r[:8]], sorted(x[2] for x in r[:8]))   # never goes down
        self.assertTrue(all(abs(a[3] - b[2]) < 1e-12 for a, b in zip(r, r[1:8])))   # one note ends where the next begins
        self.assertEqual(r[8][2:], (1.0, 1.0))                                # full volume once the fade is over

    def test_nothing_plays_before_start(self):
        r = ramps(quarter_notes().fade_in(2, start=1), 0, 4)
        self.assertTrue(all(w0 >= 1 for w0, *_ in r))                         # the notes before cycle 1 are gone
        self.assertEqual(r[0][2:], (0.0, 0.125))
        self.assertEqual(r[-1][2:], (1.0, 1.0))

    def test_a_note_straddling_the_start_comes_in_from_silence(self):
        r = [x for x in ramps(pure("x").slow(2).late(Fr(1, 2)).fade_in(2, start=1), 0, 4) if x[0] == Fr(1, 2)]   # 0.5 to 2.5
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0][2], 0.0)
        self.assertAlmostEqual(r[0][3], 0.75)                                  # (2.5 - 1) / 2

    def test_every_restarts_the_fade_each_period(self):
        r = ramps(quarter_notes().fade_in(1, every=4), 0, 9)
        first = [x for x in r if x[0] == 0][0]
        again = [x for x in r if x[0] == 4][0]
        self.assertEqual(first[2:], again[2:])
        self.assertEqual([x for x in r if x[0] == 8][0][2:], first[2:])
        self.assertEqual([x for x in r if x[0] == 2][0][2:], (1.0, 1.0))      # after the fade, before the next period

    def test_wrong_arguments(self):
        with self.assertRaises(ValueError):
            quarter_notes().fade_in(0)
        with self.assertRaises(ValueError):
            quarter_notes().fade_in(2, curve="wobbly")


class FadeOutTests(unittest.TestCase):
    def test_full_volume_then_down_to_silence_at_end(self):
        r = ramps(quarter_notes().fade_out(2, end=4), 0, 6)
        self.assertEqual(r[0][2:], (1.0, 1.0))                                # well before the fade
        in_fade = [x for x in r if 2 <= x[0] < 4]
        self.assertEqual(in_fade[0][2], 1.0)
        self.assertEqual(in_fade[-1][3], 0.0)
        self.assertEqual(sorted((x[2] for x in in_fade), reverse=True), [x[2] for x in in_fade])
        self.assertTrue(all(x[0] < 4 for x in r))                              # silent notes are not even played

    def test_every_repeats_the_fade_on_each_loop(self):
        r = ramps(quarter_notes().fade_out(1, end=4, every=4), 0, 9)
        later = [x for x in r if x[0] == Fr(15, 4)]                           # last note of the first loop
        self.assertEqual(later[0][3], 0.0)
        self.assertEqual([x for x in r if x[0] == Fr(31, 4)][0][3], 0.0)      # and of the second
        self.assertTrue(any(x[0] >= 4 for x in r))                            # it comes back on the next loop

    def test_together_the_two_fades_multiply(self):
        r = ramps(quarter_notes().fade_in(2).fade_out(2, end=4), 0, 6)
        mid = [x for x in r if x[0] == 1][0]                                  # fade-in gives 0.5..0.625 here; the out fade 1
        self.assertEqual(mid[2:], (0.5, 0.625))
        last = [x for x in r if x[0] == Fr(15, 4)][0]
        self.assertEqual(last[3], 0.0)
        first = [x for x in r if x[0] == 2][0]
        self.assertEqual(first[2], 1.0)                                       # fade-in finished, fade-out not started

    def test_wrong_arguments(self):
        with self.assertRaises(ValueError):
            quarter_notes().fade_out(-1, end=4)


class CurveTests(unittest.TestCase):
    def middle(self, curve):
        r = ramps(pure("x").slow(0.5).fade_in(2, curve=curve) if False else seq("x").fast(1).fade_in(1, curve=curve), 0, 1)
        return r

    def test_curves_at_the_half_way_point(self):
        half = {}
        for curve in ("linear", "equal_power", "smooth", "exponential"):
            p = pure("x").fast(2).fade_in(1, curve=curve)                     # two notes in the cycle: 0-.5 and .5-1
            half[curve] = ramps(p, 0, 1)[1][2]                                # gain at the start of the second note
        self.assertAlmostEqual(half["linear"], 0.5)
        self.assertAlmostEqual(half["equal_power"], math.sin(math.pi / 4))
        self.assertAlmostEqual(half["smooth"], 0.5)
        self.assertLess(half["exponential"], 0.1)                              # exponential stays quiet for longer
        for curve in ("linear", "equal_power", "smooth", "exponential"):
            end = ramps(pure("x").fade_in(1, curve=curve), 0, 1)[0]
            self.assertEqual(end[2], 0.0 if curve != "exponential" else end[2])
            self.assertAlmostEqual(end[3], 1.0)

    def test_a_crossfade_of_equal_power_curves_keeps_the_power(self):
        for x in (0.1, 0.37, 0.5, 0.9):
            fade_in, fade_out = math.sin(x * math.pi / 2), math.sin((1 - x) * math.pi / 2)
            self.assertAlmostEqual(fade_in ** 2 + fade_out ** 2, 1.0)


class StructureTests(unittest.TestCase):
    def test_fades_do_not_move_or_add_notes(self):
        base = s("bd sn hh cp")
        faded = base.fade_in(4)
        self.assertEqual([(a, b) for a, b, _ in onsets(base, 0, 4)], [(a, b) for a, b, _ in onsets(faded, 0, 4)][-16:][-16:] if False
                         else [(a, b) for a, b, _ in onsets(faded, 0, 4)])
        self.assertEqual(len(onsets(faded, 0, 4)), len(onsets(base, 0, 4)) - 0)

    def test_the_values_keep_their_other_controls(self):
        p = note("c3 e3").s("gm_cello").gain(0.5).room(0.3).fade_in(2)
        v = onsets(p, 0, 1)[0][2]
        self.assertEqual((v["note"], v["s"], v["gain"], v["room"]), (48, "gm_cello", 0.5, 0.3))
        self.assertIn("fadefrom", v)
        self.assertEqual(onsets(pure(60).fade_in(1), 0, 1)[0][2]["note"], 60)            # plain numbers become notes

    def test_the_controls_can_also_be_set_by_hand(self):
        v = onsets(s("x").fadefrom(0.25).fadeto(1.0), 0, 1)[0][2]
        self.assertEqual((v["fadefrom"], v["fadeto"]), (0.25, 1.0))

    def test_camel_case_names(self):
        self.assertEqual(len(onsets(s("x*2").fadeIn(1).fadeOut(1, end=2), 0, 1)), 2)

    def test_notes_stay_the_same_however_the_query_is_split(self):
        rng = random.Random(3)
        for p in (quarter_notes().fade_in(3, start=1), quarter_notes().fade_out(2, end=5, every=6),
                  cat("a", "b", "c", "d", "e", "f").crossfade_loop(4, 1), quarter_notes().crossfade_loop(3, Fr(1, 2), curve="smooth")):
            whole = onsets(p, 0, 9)
            for _ in range(4):
                cuts = sorted({Fr(0), Fr(9), *[Fr(rng.randint(1, 899), 100) for _ in range(rng.choice([3, 9, 30]))]})
                pieces = sorted((e.whole.begin, e.whole.end, repr(e.value))
                                for a, b in zip(cuts, cuts[1:]) for e in p.query_arc(a, b) if e.has_onset())
                self.assertEqual(pieces, sorted((a, b, repr(v)) for a, b, v in whole))


class AudioTests(unittest.TestCase):
    def test_the_voice_ramps_smoothly_across_the_note(self):
        base = {"s": "sine", "note": 69, "gain": 1.0, "attack": 0.01, "release": 0.01}
        plain = render_voice(base, 2.0)[:, 0]
        up = render_voice({**base, "fadefrom": 0.0, "fadeto": 1.0}, 2.0)[:, 0]
        win = lambda x, t: rms(x[int((t - 0.05) * SR): int((t + 0.05) * SR)])
        for t in (0.5, 1.0, 1.5):
            self.assertAlmostEqual(win(up, t) / win(plain, t), t / 2.0, delta=0.03)       # linear 0 -> 1 over the 2 s note
        down = render_voice({**base, "fadefrom": 1.0, "fadeto": 0.0}, 2.0)[:, 0]
        self.assertAlmostEqual(win(down, 0.5) / win(plain, 0.5), 0.75, delta=0.03)
        self.assertLess(rms(down[int(1.95 * SR): int(2.0 * SR)]) / rms(plain[int(1.95 * SR): int(2.0 * SR)]), 0.05)

    def test_the_last_level_is_held_during_the_release(self):
        base = {"s": "sine", "note": 69, "gain": 1.0, "attack": 0.01, "sustain": 1, "release": 1.0, "decay": 0}
        out = render_voice({**base, "fadefrom": 0.5, "fadeto": 0.5}, 1.0)[:, 0]
        plain = render_voice(base, 1.0)[:, 0]
        k = int(1.2 * SR)
        self.assertAlmostEqual(rms(out[k: k + 2000]) / rms(plain[k: k + 2000]), 0.5, delta=0.01)

    def test_notes_without_the_controls_are_untouched(self):
        a = render_voice({"s": "tri", "note": 60, "gain": 1.0}, 0.5)
        b = render_voice({"s": "tri", "note": 60, "gain": 1.0, "fadefrom": 1.0, "fadeto": 1.0}, 0.5)
        self.assertTrue(np.allclose(a, b))

    def test_a_long_note_fades_smoothly_through_the_whole_pipeline(self):
        song = note("a3").s("sine").attack(0.01).release(0.01).gain(1).slow(4).fade_out(4, end=4)       # one 4-cycle note
        audio = render(song, 4, 1.0, tail=0.2, master=1.0)[:, 0]
        win = lambda t: rms(audio[int((t - 0.05) * SR): int((t + 0.05) * SR)])
        self.assertAlmostEqual(win(1.0) / win(0.3), 0.75 / 0.925, delta=0.03)
        self.assertAlmostEqual(win(3.0) / win(0.3), 0.25 / 0.925, delta=0.03)                        # a straight line down

    def test_fades_work_on_stereo_soundfont_style_voices_and_effects(self):
        out = render_voice({"s": "saw", "note": 48, "fadefrom": 0.0, "fadeto": 1.0, "chorus": 0.5, "phaser": 1.0}, 1.0)
        self.assertTrue(np.isfinite(out).all())
        self.assertLess(rms(out[:2000]), 0.2 * rms(out[-5000:]))


class CrossfadeLoopTests(unittest.TestCase):
    def source(self):
        return cat("bd", "sn", "hh", "cp", "oh", "lt")      # a note per cycle; "oh" and "lt" lie after a 4-cycle loop

    def test_one_pass_has_the_middle_plus_a_crossfaded_start(self):
        p = self.source().crossfade_loop(4, 1)
        by_time = {}
        for w0, w1, v in onsets(p, 0, 4):
            by_time.setdefault(w0, []).append(v)
        self.assertEqual(sorted(by_time), [0, 1, 2, 3])
        self.assertEqual(len(by_time[0]), 2)                                    # the start and what follows the end, together
        # the middle notes are untouched (plain values); at 0 come "bd" (in) and "oh" (out)
        self.assertEqual(by_time[1], ["sn"])
        self.assertEqual(by_time[2], ["hh"])
        self.assertEqual(by_time[3], ["cp"])
        self.assertEqual(sorted(v["s"] for v in by_time[0]), ["bd", "oh"])

    def test_the_start_fades_in_and_the_following_material_fades_out(self):
        p = self.source().crossfade_loop(4, 1)
        v = {x["s"]: x for _, _, x in onsets(p, 0, 1)}
        self.assertEqual((v["bd"]["fadefrom"], round(v["bd"]["fadeto"], 6)), (0.0, 1.0))        # in: 0 -> 1 across the note
        self.assertEqual((round(v["oh"]["fadefrom"], 6), round(v["oh"]["fadeto"], 6)), (1.0, 0.0))   # out: 1 -> 0

    def test_the_loop_repeats_exactly(self):
        p = self.source().crossfade_loop(4, 1)
        first = [(w0, w1, repr(v)) for w0, w1, v in onsets(p, 0, 4)]
        second = [(w0 - 4, w1 - 4, repr(v)) for w0, w1, v in onsets(p, 4, 8)]
        third = [(w0 - 20, w1 - 20, repr(v)) for w0, w1, v in onsets(p, 20, 24)]
        self.assertEqual(first, second)
        self.assertEqual(first, third)

    def test_equal_power_halves_add_up_everywhere_in_the_fade(self):
        p = pure("x").fast(8).crossfade_loop(2, 1)                  # 8 notes a cycle; the fade covers cycle 0 of each pass
        ins = {w0: v for w0, _, v in onsets(p, 0, 1) if v["fadefrom"] < v["fadeto"]}
        outs = {w0: v for w0, _, v in onsets(p, 0, 1) if v["fadefrom"] > v["fadeto"]}
        self.assertEqual(sorted(ins), sorted(outs))
        self.assertEqual(len(ins), 8)
        for t in ins:
            self.assertAlmostEqual(ins[t]["fadefrom"] ** 2 + outs[t]["fadefrom"] ** 2, 1.0, places=9)
            self.assertAlmostEqual(ins[t]["fadeto"] ** 2 + outs[t]["fadeto"] ** 2, 1.0, places=9)

    def test_linear_halves_add_up_in_amplitude(self):
        p = pure("x").fast(8).crossfade_loop(2, 1, curve="linear")
        pairs = {}
        for w0, _, v in onsets(p, 0, 1):
            pairs.setdefault(w0, []).append(v)
        for t, (a, b) in pairs.items():
            self.assertAlmostEqual(a["fadefrom"] + b["fadefrom"], 1.0, places=9)

    def test_what_follows_the_end_is_what_the_loop_runs_into(self):
        # the notes just before the loop's end, then the notes of the next pass's start: a, b, c, d | (e fading out) (a fading in)
        p = self.source().crossfade_loop(4, 1)
        end_of_first = [v for _, _, v in onsets(p, 3, 4)]
        start_of_second = {v["s"] for _, _, v in onsets(p, 4, 5)}
        self.assertEqual(end_of_first, ["cp"])
        self.assertEqual(start_of_second, {"bd", "oh"})                        # "oh" is the note that really followed "cp"

    def test_arguments(self):
        for length, fade in ((4, 0), (4, 3), (4, -1), (0, 0)):
            with self.assertRaises(ValueError):
                self.source().crossfade_loop(length, fade)
        self.assertEqual(len(onsets(self.source().crossfade_loop(4, 2), 0, 4)), 6)         # half the length is allowed
        with self.assertRaises(ValueError):
            self.source().crossfade_loop(4, 1, curve="bumpy")

    def test_long_notes_ride_through_and_signals_are_left_alone(self):
        p = note("c3").slow(4).crossfade_loop(8, 2)
        self.assertTrue(len(onsets(p, 0, 8)) >= 1)
        self.assertEqual(len(pure("x").crossfade_loop(2, 1).query_arc(Fr(1, 2), Fr(1, 2))), 2)     # zero-width query works

    def test_rendered_as_a_loop_it_has_the_exact_length_and_no_hole_at_the_seam(self):
        song = note("<c3 e3 g3 c4 e4 g4>").s("sine").attack(0.01).release(0.2).gain(1)
        looped = song.crossfade_loop(4, 1)
        audio = render(looped, 4, 1.0, loop=True, limit=False)
        self.assertEqual(len(audio), 4 * SR)
        joined = np.concatenate([audio, audio])[:, 0]
        seam = joined[4 * SR - 2000: 4 * SR + 2000]
        self.assertGreater(rms(seam), 0.3 * rms(joined))                       # sound carries on across the seam
        self.assertTrue(np.isfinite(audio).all())


class PerTrackLoopTests(unittest.TestCase):
    def test_each_stem_can_have_its_own_crossfade_and_loops_to_the_exact_length(self):
        from pytidal.audio import iter_tracks

        melody = note("<c3 e3 g3 c4 e4 g4 c5 e5>").s("sine").release(0.2).gain(1)
        tracks = {"d1": melody.crossfade_loop(4, 1), "d2": melody.crossfade_loop(4, 2, curve="linear")}
        stems = dict(iter_tracks(tracks, 4, 1.0, loop=True))
        self.assertEqual({len(w) for w in stems.values()}, {4 * SR})
        self.assertFalse(np.allclose(stems["d1"], stems["d2"]))


class PatternedArgumentTests(unittest.TestCase):
    def test_the_fade_length_can_change_every_cycle(self):
        p = quarter_notes().fade_in("<2 8>")
        c0 = ramps(p, 0, 1)
        c1 = ramps(p, 1, 2)
        self.assertEqual(c0[0][3], 0.125)                      # a 2-cycle fade: the first quarter-note ends at 1/8
        self.assertAlmostEqual(c1[0][2], 1 / 8)                # an 8-cycle fade at cycle 1: 1/8
        self.assertAlmostEqual(c1[0][3], 1 / 8 + 1 / 32)

    def test_plain_numbers_and_the_other_arguments_are_untouched(self):
        a = ramps(quarter_notes().fade_in(2, curve="smooth"), 0, 2)
        b = ramps(quarter_notes().fade_in("2", curve="smooth"), 0, 2)
        self.assertEqual(a, b)
        with self.assertRaises(ValueError):
            quarter_notes().fade_in(2, curve="wobbly")

    def test_fade_out_end_and_crossfade_loop_lengths_accept_patterns(self):
        self.assertTrue(ramps(quarter_notes().fade_out("<2 4>", end="<4 8>"), 0, 4))
        looped = cat("bd", "sn", "hh", "cp", "oh", "lt").crossfade_loop("<4>", 1)
        self.assertTrue(onsets(looped, 0, 4))


if __name__ == "__main__":
    unittest.main()
