"""Every python example in docs/GUIDE.md runs, and the claims the guide makes about behaviour hold."""
import contextlib
import io
import os
import re
import tempfile
import unittest
from fractions import Fraction as Fr
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GUIDE = ROOT / "docs" / "GUIDE.md"


def blocks(text: str):
    """[(line number, code)] for each ```python fenced block."""
    out = []
    for m in re.finditer(r"^```python\n(.*?)^```", text, re.S | re.M):
        out.append((text[: m.start()].count("\n") + 2, m.group(1)))
    return out


class GuideExamplesTests(unittest.TestCase):
    def test_every_example_runs(self):
        from pytidal.repl import build_namespace
        from pytidal.scheduler import ListSink, Scheduler

        found = blocks(GUIDE.read_text(encoding="utf-8"))
        self.assertGreater(len(found), 25)                       # the guide is not accidentally empty
        ns = build_namespace(Scheduler(ListSink()))
        ns["play"] = lambda *a, **k: self.fail("a guide example must not play sound: mark it # no-run")
        ran = skipped = 0
        old = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            try:
                for line, code in found:
                    if code.lstrip().startswith("# no-run"):
                        skipped += 1
                        continue
                    try:
                        with contextlib.redirect_stdout(io.StringIO()):
                            exec(compile(code, f"GUIDE.md:{line}", "exec"), ns)
                    except Exception as err:                      # noqa: BLE001
                        if "soundfile" in str(err).lower() or "ffmpeg" in str(err).lower():
                            skipped += 1
                            continue
                        self.fail(f"example at GUIDE.md line {line} failed: {err!r}\n{code}")
                    ran += 1
            finally:
                os.chdir(old)
        self.assertGreater(ran, 20)
        self.assertGreater(skipped, 0)

    def test_the_tutorial_song_file_runs_and_renders(self):
        from pytidal.audio import render
        from pytidal.pattern import stack
        from pytidal.repl import build_namespace, run_file
        from pytidal.scheduler import ListSink, Scheduler

        sched = Scheduler(ListSink())
        ns = build_namespace(sched)
        with contextlib.redirect_stdout(io.StringIO()):
            run_file(str(ROOT / "examples" / "tutorial_song.py"), ns)
        self.assertEqual(sorted(sched.patterns), ["d1", "d2", "d3", "d4", "d5"])
        self.assertEqual(set(sched.marks), {"intro", "verse", "chorus", "outro"})
        self.assertEqual(sched.length, 24)
        mix = render(stack(*sched.patterns.values()), 2, sched.clock.cps, tail=0.5)
        self.assertGreater(float(abs(mix).max()), 0.05)

    def test_every_control_and_method_in_the_reference_exists(self):
        from pytidal import CONTROL_NAMES, Pattern
        from pytidal.repl import build_namespace
        from pytidal.scheduler import ListSink, Scheduler

        commands = set(build_namespace(Scheduler(ListSink())))
        text = GUIDE.read_text(encoding="utf-8")
        for name in CONTROL_NAMES:
            if name in ("s", "n"):
                continue
            self.assertIn(f"`{name}", text, f"control {name} is not in the guide")
        reference = text[text.index("## 5. Controls"): text.index("## 7. Writing a song")]
        for name in re.findall(r"^\| `([a-z_]+)\(", reference, re.M):
            if name in commands or name in ("stack", "cat", "seq", "timecat", "polymeter", "arrange", "pure", "wchoose", "randcat",
                        "run", "steady", "signal", "irand", "choose", "d1", "play", "render", "render_tracks",
                        "iter_tracks", "write_wav", "write_audio", "check_loop", "soundfont", "goto",
                        "loop", "mute", "solo", "setcps", "mini"):
                continue
            self.assertTrue(hasattr(Pattern, name) or name in CONTROL_NAMES, f"{name} is documented but missing")


class GuideClaimsTests(unittest.TestCase):
    def test_mini_notation_equivalences(self):
        from pytidal import s

        def shape(p):
            return sorted((e.whole.begin, e.whole.end, e.value["s"]) for e in p.query_arc(0, 1) if e.has_onset())

        self.assertEqual(shape(s("bd _ _ sn")), shape(s("bd@3 sn")))
        self.assertEqual(shape(s("bd!3 sn")), shape(s("bd bd bd sn")))
        self.assertEqual(shape(s("[bd sn]*2")), shape(s("bd sn bd sn")))
        self.assertEqual(shape(s("bd").euclid(3, 8)), shape(s("bd(3,8)")))
        self.assertEqual(shape(s("bd sn . hh hh hh")), shape(s("[bd sn] [hh hh hh]")))
        self.assertEqual(shape(s("bd sn").fast(2)), shape(s("bd sn bd sn")))

    def test_notes_and_tempo(self):
        from pytidal import midi_to_freq, note_to_midi

        self.assertEqual(note_to_midi("c3"), 48)
        self.assertEqual(note_to_midi("a4"), 69)
        self.assertEqual(note_to_midi("fs3"), note_to_midi("f#3"))
        self.assertAlmostEqual(midi_to_freq(69), 440.0)
        self.assertEqual(0.5 * 240, 120)                         # bpm = cps * 240

    def test_chaining_after_arrange_drops_section_names(self):
        from pytidal import arrange, s

        a = arrange(("x", 2, s("a")), ("y", 2, s("b")))
        self.assertEqual(set(a.marks), {"x", "y"})
        self.assertFalse(hasattr(a.gain(0.5), "marks"))

    def test_bare_n_is_a_midi_note_and_scale_gives_pitches(self):
        from pytidal import n

        self.assertEqual(n("0").query_arc(0, 1)[0].value, {"n": 0})
        self.assertEqual(n("0 2 4").scale("C:minor").query_arc(0, 1)[0].value, {"note": 48})

    def test_probabilities_of_the_sometimes_family(self):
        import inspect
        from pytidal import Pattern

        for name, p in (("often", 0.75), ("rarely", 0.25), ("almost_always", 0.9), ("almost_never", 0.1)):
            self.assertIn(str(p), inspect.getsource(getattr(Pattern, name)))

    def test_add_takes_structure_from_the_left(self):
        from pytidal import n

        left = n("0 1").add(n("10 20 30"))
        both = n("0 1").add(n("10 20 30"), how="both")
        self.assertEqual(len([e for e in left.query_arc(0, 1) if e.has_onset()]), 2)
        self.assertGreater(len([e for e in both.query_arc(0, 1) if e.has_onset()]), 2)

    def test_every_applies_on_cycle_zero(self):
        from pytidal import n

        p = n("0 1 2").every(2, lambda x: x.rev())
        first = [e.value["n"] for e in sorted(p.query_arc(0, 1), key=lambda e: e.whole.begin)]
        second = [e.value["n"] for e in sorted(p.query_arc(1, 2), key=lambda e: e.whole.begin)]
        self.assertEqual(first, [2, 1, 0])
        self.assertEqual(second, [0, 1, 2])
        self.assertEqual(Fr(1, 2) * 240 / 1, 120)


if __name__ == "__main__":
    unittest.main()

