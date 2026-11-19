"""The song-file linter: what it reports, and what it must leave alone."""
import unittest

from pytidal.lint import known_sounds, lint


def messages(code, severity=None):
    return [(d["line"], d["severity"], d["message"]) for d in lint(code) if severity in (None, d["severity"])]


def has(code, text, severity=None):
    return any(text in m for _, _, m in messages(code, severity))


class SyntaxTests(unittest.TestCase):
    def test_a_syntax_error_is_reported_with_its_place_and_nothing_else(self):
        out = lint("d1(s('bd sn')\n")
        self.assertEqual(len(out), 1)
        self.assertEqual((out[0]["severity"], out[0]["line"]), ("error", 1))
        self.assertIn("syntax", out[0]["message"])

    def test_the_line_of_a_later_error(self):
        out = lint("a = 1\nb = 2\nc = (\n")
        self.assertIn(out[0]["line"], (3, 4))

    def test_empty_and_comment_only_files(self):
        self.assertEqual(lint(""), [])
        self.assertEqual(lint("# nothing here\n"), [])

    def test_clean_code_has_no_problems(self):
        code = '''setcps(0.5)
kick = s("bd*4").gain(0.9)
bass = note("c2 [~ c2] eb2 g1").s("saw").cutoff(500).every(4, lambda p: p.fast(2))
d1(stack(kick, bass))
d2(n("0 2 4").scale("C:minor").s("gm_acoustic_grand_piano"))
d3(sine.range(100, 200).segment(4).fmap(lambda v: v))
'''
        self.assertEqual(messages(code), [])


class MiniNotationTests(unittest.TestCase):
    def test_a_broken_pattern_string_is_an_error_on_that_string(self):
        out = lint('d1(s("bd*2 [sn"))\n')
        self.assertEqual(out[0]["severity"], "error")
        self.assertIn("mini-notation", out[0]["message"])
        self.assertEqual(out[0]["col"], 5)                                # the start of the string

    def test_other_functions_with_pattern_strings_are_checked_too(self):
        self.assertTrue(has('d1(s("bd").gain("1 [0.5"))', "mini-notation", "error"))
        self.assertTrue(has('d1(s("bd").fast("<1 2"))', "mini-notation", "error"))

    def test_valid_strings_pass(self):
        self.assertEqual(messages('d1(s("bd(3,8,2) <sn cp>*2 hh?0.3 ~ [oh|cp]").gain("1 .5"))'), [])


class SoundNameTests(unittest.TestCase):
    def test_an_unknown_sound_gets_a_suggestion_and_a_precise_column(self):
        out = lint('d1(s("bd bdd sn"))\n')
        d = [x for x in out if "unknown sound" in x["message"]][0]
        self.assertEqual(d["severity"], "warning")
        self.assertIn("'bd'", d["message"])
        self.assertEqual((d["col"], d["end_col"]), (9, 12))                # exactly "bdd" inside the quotes

    def test_known_sounds_pass(self):
        for sound in ("bd", "kick", "hh", "saw", "sine", "gm_violin", "gm_acoustic_grand_piano", "gm_piano", "lt", "cr",
                      "gm_drums"):
            self.assertNotIn("unknown sound", " ".join(m for _, _, m in messages(f'd1(s("{sound}"))')), sound)

    def test_sample_numbers_and_euclid_numbers_are_not_sounds(self):
        self.assertEqual(messages('d1(s("bd:3 sn(3,8) hh*16"))'), [])

    def test_registered_samples_are_known(self):
        import io
        import os
        import tempfile
        import wave
        from contextlib import redirect_stdout

        from pytidal import samples

        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "mykick"))
        with wave.open(os.path.join(d, "mykick", "a.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(44100)
            w.writeframes(b"\0\0" * 100)
        try:
            with redirect_stdout(io.StringIO()):
                samples(d)
            self.assertIn("mykick", known_sounds())
            self.assertEqual(messages('d1(s("mykick:0"))'), [])
        finally:
            samples(None)
        self.assertTrue(has('d1(s("mykick"))', "unknown sound"))

    def test_note_names_in_note_strings(self):
        self.assertTrue(has('d1(note("c3 foo e3"))', "'foo' is not a note name"))
        self.assertEqual(messages('d1(note("c3 eb4 f#2 48 ~ [g3,b3]"))'), [])


class MethodTests(unittest.TestCase):
    def test_a_misspelt_method_is_an_error_with_a_suggestion(self):
        self.assertTrue(has('d1(s("bd").fats(2))', "no 'fats'", "error"))
        self.assertTrue(has('d1(s("bd").fats(2))', "fast"))

    def test_the_column_is_the_method_name(self):
        out = lint('d1(s("bd").fats(2))\n')
        d = [x for x in out if "fats" in x["message"]][0]
        self.assertEqual((d["col"], d["end_col"]), (11, 15))

    def test_chains_through_variables_and_lambdas_are_followed(self):
        self.assertTrue(has('x = s("bd")\nd1(x.fats(2))', "no 'fats'"))
        self.assertTrue(has('d1(s("bd").every(2, lambda p: p.revv()))', "no 'revv'"))
        self.assertTrue(has('d1(sine.range(0, 1).segmnt(4))', "no 'segmnt'"))

    def test_other_objects_are_left_alone(self):
        code = 'song = load_midi("x.mid") if False else None\nd1(song.anything if song else s("bd"))\nprint("a".upper())\n'
        self.assertEqual([m for m in messages(code) if "no '" in m[2]], [])

    def test_a_variable_that_stops_being_a_pattern_is_not_checked(self):
        self.assertEqual([m for m in messages('x = s("bd")\nx = 5\ny = x.bit_length()') if "no '" in m[2]], [])

    def test_all_real_methods_pass(self):
        code = 'd1(s("bd").fast(2).slow(2).every(2, lambda p: p.rev()).gain(0.5).fade_in(2).room(0.3).slice(4, "0 1"))'
        self.assertEqual([m for m in messages(code) if m[1] == "error"], [])

    def test_camel_case_aliases_exist(self):
        self.assertEqual([m for m in messages('d1(s("bd").degradeBy(0.3).fadeIn(2))') if m[1] == "error"], [])


class ArityTests(unittest.TestCase):
    def test_too_few_and_too_many_arguments(self):
        self.assertTrue(has('d1(s("bd").fast())', "missing factor", "error"))
        self.assertTrue(has('d1(s("bd").every(2))', "missing f", "error"))
        self.assertTrue(has('d1(s("bd").rev(3))', "takes at most 0", "error"))
        self.assertTrue(has('d1(s("bd").fast(2, 3))', "takes at most 1", "error"))

    def test_keywords_count_and_unknown_keywords_are_found(self):
        self.assertEqual([m for m in messages('d1(s("bd").fade_in(cycles=2, curve="smooth"))') if m[1] == "error"], [])
        self.assertTrue(has('d1(s("bd").fade_in(2, speed=3))', "no argument called speed", "error"))

    def test_variable_arguments_and_star_args_are_fine(self):
        self.assertEqual(messages('d1(stack(s("bd"), s("sn"), s("hh")))'), [])
        self.assertEqual([m for m in messages('args = [2]\nd1(s("bd").fast(*args))') if m[1] == "error"], [])

    def test_top_level_functions(self):
        self.assertTrue(has('d1(s("bd", "sn"))', "takes at most 1", "error"))
        self.assertTrue(has('d1(irand())', "missing n", "error"))
        self.assertEqual([m for m in messages('d1(arrange((4, s("bd")), (2, s("sn")), loop_from=1))') if m[1] == "error"], [])


class NameTests(unittest.TestCase):
    def test_undefined_names_are_errors_with_suggestions(self):
        self.assertTrue(has('d1(stakc(s("a"), s("b")))', "'stakc' is not defined", "error"))
        self.assertTrue(has('d1(stakc(s("a")))', "stack"))

    def test_names_the_file_defines_are_fine(self):
        code = ('import math\ndef f(a, b=2):\n    return a * b\nclass C: pass\nfor i in range(3):\n    z = f(i)\n'
                'd1(s("bd").gain(math.pi / z if z else 1))\n')
        self.assertEqual([m for m in messages(code) if "not defined" in m[2]], [])

    def test_comprehensions_lambdas_with_and_except(self):
        code = ('xs = [i * 2 for i in range(4)]\nf = lambda a, *rest, **kw: a\nwith open("f") as fh: pass\ntry:\n    pass\n'
                'except Exception as e:\n    print(e)\n')
        self.assertEqual([m for m in messages(code) if "not defined" in m[2]], [])

    def test_commands_and_tracks_are_known(self):
        code = 'setcps(0.5)\nmute("d1")\nhush()\ngoto("a")\nd12(s("bd"))\nsoundfont(None)\nsamples(None)\nload_midi\n'
        self.assertEqual([m for m in messages(code) if "not defined" in m[2]], [])

    def test_shadowing_a_library_name_is_a_warning(self):
        self.assertTrue(has('s = 3\nd1(s)', "hides pytidal's own s", "warning"))
        self.assertTrue(has('for note in range(3):\n    pass', "hides pytidal's own note", "warning"))
        self.assertEqual([m for m in messages('bass = s("bd")\ndrums = s("sn")') if "hides" in m[2]], [])

    def test_exec_silences_unknown_names_too(self):
        code = 'exec(open("other.py").read())\nd1(pad(prog_a))\n'
        self.assertEqual([m for m in messages(code) if "not defined" in m[2]], [])

    def test_star_import_silences_unknown_names(self):
        self.assertEqual([m for m in messages('from math import *\nd1(s("bd").gain(sqrt(4)))') if "not defined" in m[2]], [])


class HintTests(unittest.TestCase):
    def test_bare_n_with_an_instrument_gets_a_hint(self):
        self.assertTrue(has('d1(n("0 2 4").s("gm_flute"))', "MIDI notes", "info"))
        self.assertEqual(messages('d1(n("0 2 4").scale("C:minor").s("gm_flute"))'), [])
        self.assertEqual(messages('d1(n("0 1").s("bd"))'), [])               # n picks the sample number there

    def test_never_raises_on_odd_input(self):
        for code in ("(", "x = ", "def f(:\n", "d1(s(", "\t\tx", "'''unterminated", "lambda: (yield)", "d1(s(f'{1}'))",
                     "d1(s('a' 'b'))", "d1(s('''bd\nsn'''))", "x = s('bd')\nx.fast.slow"):
            self.assertIsInstance(lint(code), list, code)

    def test_results_are_sorted_and_unique(self):
        out = lint('d1(s("bdd bdd").fats(2))\n')
        keys = [(d["line"], d["col"]) for d in out]
        self.assertEqual(keys, sorted(keys))

    def test_the_example_songs_have_no_errors(self):
        import glob
        import os

        root = os.path.join(os.path.dirname(__file__), "..", "examples")
        for path in glob.glob(os.path.join(root, "*.py")):
            text = open(path, encoding="utf-8").read()
            errors = [d for d in lint(text) if d["severity"] == "error"]
            self.assertEqual(errors, [], f"{os.path.basename(path)}: {errors[:2]}")


if __name__ == "__main__":
    unittest.main()
