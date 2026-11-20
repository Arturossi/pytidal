"""Editing the code from the piano roll: the helpers, and the whole round trip (roll note -> edit -> new code -> new roll)."""
import http.client
import json
import unittest

from pytidal import ListSink, Scheduler
from pytidal.repl import build_namespace
from pytidal.rolledit import (EditError, flat_tokens, infer_grid, key_name, parse_scale, shift_atom, shift_degree,
                              step_at, swap_tokens, token_index)
from pytidal.web import Gui


class HelperTests(unittest.TestCase):
    def test_plain_sequences_have_tokens_and_anything_else_has_none(self):
        self.assertEqual(flat_tokens("c3 e3 ~ g3"), [(0, 2, "c3"), (3, 5, "e3"), (6, 7, "~"), (8, 10, "g3")])
        self.assertEqual([t for _, _, t in flat_tokens("bd:3 0.5 -1 gm_flute c#3")], ["bd:3", "0.5", "-1", "gm_flute", "c#3"])
        for text in ("c3 [e3 g3]", "bd*2", "<a b>", "a, b", "a . b", "a _ b", "bd(3,8)", "a? b", "a@3", "a ..", "{a b}%4", ""):
            self.assertIsNone(flat_tokens(text), text)

    def test_swapping_steps_keeps_the_spacing(self):
        self.assertEqual(swap_tokens("c3 e3 ~ g3", 1, 2), "c3 ~ e3 g3")
        self.assertEqual(swap_tokens("c3  e3   ~ g3", 0, 3), "g3  e3   ~ c3")
        self.assertEqual(swap_tokens("c3 e3", 1, 0), "e3 c3")
        self.assertEqual(swap_tokens("c3 e3", 1, 1), "c3 e3")
        with self.assertRaises(EditError):
            swap_tokens("c3 [e3]", 0, 1)
        with self.assertRaises(EditError):
            swap_tokens("c3 e3", 0, 5)

    def test_token_index_finds_the_step_an_offset_is_in(self):
        tokens = flat_tokens("c3 e3 ~")
        self.assertEqual([token_index(tokens, o) for o in (0, 1, 3, 6)], [0, 0, 1, 2])
        self.assertIsNone(token_index(tokens, 2))

    def test_note_names_keep_their_style(self):
        self.assertEqual(shift_atom("c3", 2), "d3")
        self.assertEqual(shift_atom("c3", 1), "c#3")
        self.assertEqual(shift_atom("db3", 1), "d3")
        self.assertEqual(shift_atom("bb3", 1), "b3")
        self.assertEqual(shift_atom("bb3", 2), "c4")
        self.assertEqual(shift_atom("c#4", -2), "b3")
        self.assertEqual(shift_atom("eb3", 1), "e3")
        self.assertEqual(shift_atom("e3", -12), "e2")
        self.assertEqual(shift_atom("C3", 2), "D3")
        self.assertEqual(shift_atom("c", 1), "c#")                      # no octave written, none added
        self.assertEqual(shift_atom("c", 12), "c4")                     # unless the octave changes

    def test_numbers_and_unsuitable_atoms(self):
        self.assertEqual(shift_atom("48", 3), "51")
        self.assertEqual(shift_atom("-2", 1), "-1")
        self.assertEqual(shift_atom("48.5", 1), "49.5")
        with self.assertRaises(EditError):
            shift_atom("bd", 1)
        with self.assertRaises(EditError):
            shift_atom("c-1", -1)

    def test_key_names(self):
        self.assertEqual([key_name(k) for k in (48, 49, 60, 21)], ["c3", "c#3", "c4", "a0"])
        self.assertEqual(key_name(49, flats=True), "db3")

    def test_scale_degrees(self):
        # C minor: degrees 0 1 2 3 4 are c d eb f g
        self.assertEqual(shift_degree("2", 2, 51, "C:minor"), "3")                      # eb -> f
        self.assertEqual(shift_degree("0", -1, 48, "C:minor"), "-1")                    # below the root: the degree before
        self.assertEqual(shift_degree("0", 12, 48, "C:minor"), "7")                     # an octave up is 7 degrees on
        self.assertEqual(shift_degree("2", 2, 51 + 12, "C:minor"), "3")                 # an octave added afterwards is kept
        self.assertEqual(shift_degree("2", 1, 51, "C:minor"), "3")                      # one row up is always the next degree
        self.assertEqual(shift_degree("2", -1, 51, "C:minor"), "1")                     # and one row down the previous one
        self.assertEqual(shift_degree("2", 0, 51, "C:minor"), "2")
        with self.assertRaises(EditError):
            shift_degree("x", 1, 50, "C:minor")

    def test_the_degree_nearest_a_key(self):
        from pytidal.rolledit import degree_for_key

        self.assertEqual(degree_for_key(53, "C:minor"), "3")                            # f
        self.assertEqual(degree_for_key(48, "C:minor"), "0")
        self.assertEqual(degree_for_key(53 + 12, "C:minor", offset=12), "3")

    def test_scale_text(self):
        self.assertEqual(parse_scale("C:minor"), ("C", "minor"))
        self.assertEqual(parse_scale(":dorian"), ("c", "dorian"))
        self.assertEqual(parse_scale("D"), ("D", "major"))
        with self.assertRaises(EditError):
            parse_scale("C:nonsense")

    def test_grid_from_the_notes_a_sequence_makes(self):
        tokens = flat_tokens("c3 e3 ~ g3")
        events = [(0, 0.0, 0.25), (3, 0.25, 0.5), (8, 0.75, 1.0), (0, 1.0, 1.25), (3, 1.25, 1.5), (8, 1.75, 2.0)]
        grid = infer_grid(events, tokens)
        self.assertEqual((grid["w"], grid["n"]), (0.25, 4))
        self.assertEqual([step_at(grid, t) for t in (0.0, 0.3, 0.5, 0.8, 1.01, 2.6)], [0, 1, 2, 3, 0, 2])

    def test_a_grid_is_refused_when_the_steps_cannot_be_told_apart(self):
        tokens = flat_tokens("c3 e3 ~ g3")
        self.assertIsNone(infer_grid([], tokens))
        self.assertIsNone(infer_grid([(0, 0.0, 0.25), (3, 0.75, 1.0)], tokens))                    # step 1 is at 0.25, not 0.75
        self.assertIsNone(infer_grid([(0, 0.0, 0.25), (3, 0.25, 0.4)], tokens))                    # different lengths
        self.assertIsNone(infer_grid([(2, 0.0, 0.25)], tokens))                                    # not on a step
        reversed_notes = [(0, 0.75, 1.0), (3, 0.5, 0.75), (8, 0.0, 0.25)]
        self.assertIsNone(infer_grid(reversed_notes, tokens))


# ------------------------------------------------------------------------------------------------ the round trip
def apply_edits(code: str, edits: list) -> str:
    """What the page does with the answer: replace each string's text in the code (last edit first)."""
    lines = code.split("\n")
    for e in sorted(edits, key=lambda e: (e["line"], e["col"]), reverse=True):
        line = lines[e["line"] - 1]
        assert line[e["col"]: e["col"] + len(e["old"])] == e["old"], (line, e)
        lines[e["line"] - 1] = line[: e["col"]] + e["new"] + line[e["col"] + len(e["old"]):]
    return "\n".join(lines)


class Roll(unittest.TestCase):
    def setUp(self):
        self.sched = Scheduler(ListSink(), cps=1.0)
        self.gui = Gui(self.sched, build_namespace(self.sched), None, port=0, token="t")
        self.gui.start()

    def tearDown(self):
        self.gui.stop()
        self.sched.stop()

    def run_code(self, code):
        r = self.gui.run(code, "all")
        self.assertTrue(r["ok"], r)
        return code

    def notes(self, track=0, begin=0, end=1):
        data = self.gui.roll(begin, end)
        return sorted((n for n in data["notes"] if n["t"] == track), key=lambda n: (n["a"], n["k"]))

    def keys(self, track=0, begin=0, end=1):
        return [n["k"] for n in self.notes(track, begin, end)]

    def edit(self, code, note, *actions, track="d1"):
        plan = self.gui.plan_edit({"track": track, "note": note, "actions": list(actions)})
        self.assertTrue(plan["ok"])
        return apply_edits(code, plan["edits"]), plan

    def refuses(self, note, *actions, track="d1", text=""):
        with self.assertRaises(EditError) as cm:
            self.gui.plan_edit({"track": track, "note": note, "actions": list(actions)})
        self.assertIn(text, str(cm.exception))


class RollDescribesNotesTests(Roll):
    def test_each_note_says_where_it_was_written(self):
        code = self.run_code('d1(note("c3 e3").s("sine").gain("1 .5"))\n')
        first, second = self.notes()
        self.assertEqual([x["f"] for x in first["x"]], ["note", "s", "gain"])
        e = first["x"][0]
        self.assertEqual((e["t"], e["a"], e["b"], e["l"], e["r"]), ("c3", 0, 2, 1, 1))
        self.assertEqual(code[e["c"] + e["a"]: e["c"] + e["b"]], "c3")                    # the column points at the atom
        self.assertEqual(second["x"][0]["t"], "e3")
        self.assertEqual(second["x"][2]["t"], ".5")

    def test_notes_whose_rhythm_is_not_text_are_marked_so_and_cannot_be_edited(self):
        self.run_code('name = "c3"\nd1(note(name).s("sine"))\nd2(note(irand(8).segment(2)))\n')
        first = self.notes(0)[0]
        self.assertEqual(first["x"][0]["i"], 0)                                           # the marker: the rhythm is not text
        self.assertEqual(first["x"][1]["f"], "s")                                         # the sound string is there, behind it
        self.refuses(first, {"action": "delete"}, text="not written as text")
        self.refuses(first, {"action": "move", "steps": 1}, text="not written as text")
        self.refuses(first, {"action": "pitch", "delta": 1}, text="note(...)")
        self.assertNotIn("x", self.notes(1)[0])                                           # nothing traced at all

    def test_the_roll_endpoint_carries_the_places_too(self):
        self.run_code('d1(note("c3").s("sine"))\n')
        conn = http.client.HTTPConnection("127.0.0.1", self.gui.port, timeout=5)
        conn.request("GET", "/api/roll?from=0&to=1", headers={"Host": f"127.0.0.1:{self.gui.port}", "X-Pytidal-Token": "t"})
        data = json.loads(conn.getresponse().read())
        conn.close()
        self.assertEqual(data["places"][data["notes"][0]["p"]][0]["f"], "note")            # each list of places is sent once


class VolumeTests(Roll):
    def test_a_plain_gain_number_is_traced_and_dragging_rewrites_it(self):
        code = self.run_code('d1(note("c3 e3").s("sine").gain(0.8))\n')
        first = self.notes()[0]
        gain = [x for x in first["x"] if x["f"] == "gain"][0]
        self.assertEqual((gain["t"], gain["n"]), ("0.8", 1))                              # a number, marked as one
        self.assertEqual(code[gain["c"]: gain["c"] + len(gain["t"])], "0.8")
        new, plan = self.edit(code, first, {"action": "gain", "value": 0.456})
        self.assertEqual(new, 'd1(note("c3 e3").s("sine").gain(0.46))\n')
        self.assertEqual(plan["message"], "volume 0.8 to 0.46")
        self.run_code(new)
        self.assertEqual([n["g"] for n in self.notes()], [0.46, 0.46])                      # one gain call: both notes follow

    def test_a_whole_number_and_a_string_of_numbers_work_too(self):
        code = self.run_code('d1(note("c3 e3").s("sine").gain(1))\nd2(s("bd sn").gain("1 .5"))\n')
        new, _ = self.edit(code, self.notes(0)[0], {"action": "gain", "value": 0.5})
        self.assertIn(".gain(0.5)", new)
        new, _ = self.edit(code, self.notes(1)[1], {"action": "gain", "value": 0.25}, track="d2")
        self.assertIn('.gain("1 0.25")', new)                                            # only that step changes

    def test_the_value_is_limited_to_the_range_of_the_faders(self):
        code = self.run_code('d1(s("bd").gain(0.8))\n')
        self.assertIn(".gain(2)", self.edit(code, self.notes()[0], {"action": "gain", "value": 9})[0])
        self.assertIn(".gain(0)", self.edit(code, self.notes()[0], {"action": "gain", "value": -3})[0])

    def test_a_note_without_a_traced_gain_says_what_to_do(self):
        self.run_code('d1(s("bd sn"))\nvol = 0.5\nd2(s("hh").gain(vol))\n')
        self.refuses(self.notes(0)[0], {"action": "gain", "value": 0.5}, text="add .gain(1)")
        self.refuses(self.notes(1)[0], {"action": "gain", "value": 0.5}, track="d2", text="add .gain(1)")   # a variable

    def test_other_numbers_are_left_alone(self):
        self.run_code('d1(s("bd").gain(0.8).cutoff(900).fast(2))\n')
        self.assertEqual([x["f"] for x in self.notes()[0]["x"]], ["s", "gain"])

    def test_a_number_is_never_taken_for_the_rhythm(self):
        code = self.run_code('d1(gain(0.8).s("bd sn"))\n')
        note = self.notes()[0]
        self.assertEqual(note["x"][0].get("n"), 1)                                        # the first origin is a number
        self.refuses(note, {"action": "delete"}, text="not written as text")              # so no delete rewrites the 0.8
        self.refuses(note, {"action": "move", "steps": 1}, text="not written as text")
        self.assertEqual(code, 'd1(gain(0.8).s("bd sn"))\n')

    def test_inserting_a_note_ignores_the_numbers(self):
        code = self.run_code('d1(s("bd ~ sn ~").gain(0.9))\n')
        new, _ = self.edit(code, None, {"action": "insert", "time": 0.25, "key": 0, "label": "hh", "drum": True})
        self.assertEqual(new, 'd1(s("bd hh sn ~").gain(0.9))\n')


class SeveralNotesTests(Roll):
    def edit_many(self, code, notes, *actions, track="d1"):
        plan = self.gui.plan_edit({"track": track, "notes": notes, "actions": list(actions)})
        self.assertTrue(plan["ok"])
        return apply_edits(code, plan["edits"]), plan

    def test_several_notes_are_transposed_together_even_when_the_names_change_length(self):
        code = self.run_code('d1(note("c3 e3 ~ g3").s("sine"))\n')
        first, second, third = self.notes()
        new, plan = self.edit_many(code, [third, first, second], {"action": "pitch", "delta": 1})   # any order
        self.assertEqual(new, 'd1(note("c#3 f3 ~ g#3").s("sine"))\n')
        self.assertEqual(plan["message"], "3 notes changed")

    def test_several_notes_are_deleted_together(self):
        code = self.run_code('d1(note("c3 e3 ~ g3").s("sine"))\n')
        first, second, third = self.notes()
        self.assertEqual(self.edit_many(code, [second, third], {"action": "delete"})[0], 'd1(note("c3 ~ ~ ~").s("sine"))\n')

    def test_the_same_characters_are_only_changed_once(self):
        code = self.run_code('d1(note("c3 e3 ~ g3").s("sine"))\n')
        every_c3 = [n for n in self.notes(begin=0, end=3) if n["l"] == "c3"]
        self.assertEqual(len(every_c3), 3)                                                # one atom, three cycles
        self.assertEqual(self.edit_many(code, every_c3, {"action": "delete"})[0], 'd1(note("~ e3 ~ g3").s("sine"))\n')
        self.assertIn('note("d3 e3', self.edit_many(code, every_c3, {"action": "pitch", "delta": 2})[0])

    def test_notes_of_two_tracks_are_edited_in_one_go(self):
        code = self.run_code('d1(note("c3 e3").s("sine"))\nd2(note("g3 b3").s("sine"))\n')
        a, b = self.notes(0)[0], self.notes(1)[1]
        new, _ = self.edit_many(code, [a, b], {"action": "pitch", "delta": -1})
        self.assertEqual(new, 'd1(note("b2 e3").s("sine"))\nd2(note("g3 a#3").s("sine"))\n')

    def test_the_volume_of_several_notes_is_set_together(self):
        code = self.run_code('d1(s("bd sn").gain("1 .5"))\n')
        new, _ = self.edit_many(code, self.notes(), {"action": "gain", "value": 0.25})
        self.assertEqual(new, 'd1(s("bd sn").gain("0.25 0.25"))\n')

    def test_a_change_of_volume_is_added_to_each_note_and_clamped(self):
        code = self.run_code('d1(s("bd sn").gain("1 .5"))\nd2(s("hh cp").gain(0.2).gain(1.9))\n')
        new, _ = self.edit_many(code, self.notes(0), {"action": "gain", "delta": -0.25})
        self.assertIn('.gain("0.75 0.25")', new)                                         # each by the same amount
        new, _ = self.edit_many(code, self.notes(1)[:1], {"action": "gain", "delta": 0.5}, track="d2")
        self.assertIn(".gain(0.2).gain(2)", new)                                         # the last gain wins; limited to 2
        new, _ = self.edit_many(code, self.notes(0), {"action": "gain", "delta": -3})
        self.assertIn('.gain("0 0")', new)

    def test_moving_and_adding_work_on_one_note_at_a_time(self):
        self.run_code('d1(note("c3 e3 ~ g3").s("sine"))\n')
        first, second, _ = self.notes()
        with self.assertRaises(EditError) as cm:
            self.gui.plan_edit({"track": "d1", "notes": [first, second], "actions": [{"action": "move", "steps": 1}]})
        self.assertIn("one note at a time", str(cm.exception))

    def test_one_note_that_cannot_be_edited_stops_the_whole_edit(self):
        self.run_code('d1(note("c3 e3").s("sine"))\nname = "g3"\nd2(note(name).s("sine"))\n')
        with self.assertRaises(EditError) as cm:
            self.gui.plan_edit({"track": "d1", "notes": [self.notes(0)[0], self.notes(1)[0]],
                                "actions": [{"action": "delete"}]})
        self.assertIn("not written as text", str(cm.exception))


class PitchTests(Roll):
    def test_dragging_a_note_up_rewrites_its_name_and_the_roll_agrees(self):
        code = self.run_code('d1(note("c3 e3 g3 c4").s("sine"))\n')
        new, plan = self.edit(code, self.notes()[1], {"action": "pitch", "delta": 2})
        self.assertEqual(new, 'd1(note("c3 f#3 g3 c4").s("sine"))\n')
        self.assertEqual(len(plan["edits"]), 1)
        self.assertEqual(plan["edits"][0]["old"], "c3 e3 g3 c4")
        self.run_code(new)
        self.assertEqual(self.keys(), [48, 54, 55, 60])

    def test_flats_numbers_and_chords(self):
        code = self.run_code('d1(note("bb3 d4").s("sine"))\n')
        new, _ = self.edit(code, self.notes()[0], {"action": "pitch", "delta": -1})
        self.assertEqual(new, 'd1(note("a3 d4").s("sine"))\n')
        code = self.run_code('d1(note("48 52").s("sine"))\n')
        new, _ = self.edit(code, self.notes()[1], {"action": "pitch", "delta": 3})
        self.assertEqual(new, 'd1(note("48 55").s("sine"))\n')
        code = self.run_code('d1(note("c3,e3,g3").s("sine"))\n')
        chord = [n for n in self.notes() if n["k"] == 52][0]
        new, _ = self.edit(code, chord, {"action": "pitch", "delta": 1})
        self.assertEqual(new, 'd1(note("c3,f3,g3").s("sine"))\n')

    def test_it_works_inside_brackets_and_alternations(self):
        code = self.run_code('d1(note("<c3 e3> [g3 c4]*2").s("sine"))\n')
        g3 = [n for n in self.notes() if n["k"] == 55][0]
        new, _ = self.edit(code, g3, {"action": "pitch", "delta": 2})
        self.assertEqual(new, 'd1(note("<c3 e3> [a3 c4]*2").s("sine"))\n')

    def test_scale_degrees_follow_the_scale_and_what_is_added_after_it(self):
        code = self.run_code('d1(n("0 2 4").scale("C:minor").s("sine"))\n')
        eb = self.notes()[1]
        self.assertEqual(eb["k"], 51)
        new, _ = self.edit(code, eb, {"action": "pitch", "delta": 2})
        self.assertEqual(new, 'd1(n("0 3 4").scale("C:minor").s("sine"))\n')
        code = self.run_code('d1(n("0 2 4").scale("C:minor").add(note(12)).s("sine"))\n')
        new, _ = self.edit(code, self.notes()[1], {"action": "pitch", "delta": 2})
        self.assertEqual(new, 'd1(n("0 3 4").scale("C:minor").add(note(12)).s("sine"))\n')

    def test_what_cannot_be_changed_says_why(self):
        self.run_code('d1(n("0 2").s("sine"))\nd2(s("bd sn"))\n')
        self.refuses(self.notes(0)[0], {"action": "pitch", "delta": 1}, text="scale")
        self.refuses(self.notes(1)[0], {"action": "pitch", "delta": 1}, track="d2", text="note(...)")

    def test_a_zero_change_is_no_change(self):
        self.run_code('d1(note("c3").s("sine"))\n')
        plan = self.gui.plan_edit({"track": "d1", "note": self.notes()[0], "actions": [{"action": "pitch", "delta": 0}]})
        self.assertEqual(plan["edits"], [])


class DeleteTests(Roll):
    def test_a_deleted_note_becomes_a_rest(self):
        code = self.run_code('d1(note("c3 e3 g3 c4").s("sine"))\n')
        new, _ = self.edit(code, self.notes()[1], {"action": "delete"})
        self.assertEqual(new, 'd1(note("c3 ~ g3 c4").s("sine"))\n')
        self.run_code(new)
        self.assertEqual(self.keys(), [48, 55, 60])

    def test_drums_and_brackets(self):
        code = self.run_code('d1(s("bd [sn sn] hh"))\n')
        notes = self.notes()
        new, _ = self.edit(code, notes[2], {"action": "delete"})
        self.assertEqual(new, 'd1(s("bd [sn ~] hh"))\n')

    def test_the_last_note_leaves_a_silent_pattern(self):
        code = self.run_code('d1(note("c3").s("sine"))\n')
        new, _ = self.edit(code, self.notes()[0], {"action": "delete"})
        self.assertEqual(new, 'd1(note("~").s("sine"))\n')
        self.run_code(new)
        self.assertEqual(self.notes(), [])

    def test_a_shared_string_changes_everywhere_it_is_used(self):
        code = self.run_code('beat = s("bd ~ sn ~")\nd1(beat)\nd2(beat.fast(2))\n')
        new, plan = self.edit(code, self.notes(0)[0], {"action": "delete"})
        self.assertEqual(len(plan["edits"]), 1)
        self.assertEqual(new.split("\n")[0], 'beat = s("~ ~ sn ~")')
        self.run_code(new)
        self.assertEqual(len(self.notes(0)), 1)
        self.assertEqual(len(self.notes(1)), 2)


class MoveTests(Roll):
    def test_moving_a_note_to_a_rest_swaps_the_steps(self):
        code = self.run_code('d1(note("c3 e3 ~ g3").s("sine"))\n')
        new, _ = self.edit(code, self.notes()[1], {"action": "move", "steps": 1})
        self.assertEqual(new, 'd1(note("c3 ~ e3 g3").s("sine"))\n')
        self.run_code(new)
        self.assertEqual([(n["a"], n["k"]) for n in self.notes()], [(0.0, 48), (0.5, 52), (0.75, 55)])

    def test_it_wraps_round_the_bar_and_works_backwards(self):
        code = self.run_code('d1(note("c3 e3 ~ g3").s("sine"))\n')
        g3 = self.notes()[2]
        new, _ = self.edit(code, g3, {"action": "move", "steps": 1})
        self.assertEqual(new, 'd1(note("g3 e3 ~ c3").s("sine"))\n')
        new, _ = self.edit(code, g3, {"action": "move", "steps": -2})
        self.assertEqual(new, 'd1(note("c3 g3 ~ e3").s("sine"))\n')

    def test_a_drum_pattern_and_the_pitch_in_the_same_drag(self):
        code = self.run_code('d1(s("bd ~ sn ~"))\n')
        new, _ = self.edit(code, self.notes()[0], {"action": "move", "steps": 1})
        self.assertEqual(new, 'd1(s("~ bd sn ~"))\n')
        code = self.run_code('d1(note("c3 e3 ~ g3").s("sine"))\n')
        new, _ = self.edit(code, self.notes()[1], {"action": "pitch", "delta": 2}, {"action": "move", "steps": 1})
        self.assertEqual(new, 'd1(note("c3 ~ f#3 g3").s("sine"))\n')

    def test_it_works_when_the_pattern_is_faster_or_slower(self):
        code = self.run_code('d1(note("c3 e3 ~ g3").fast(2).s("sine"))\n')
        new, _ = self.edit(code, self.notes()[1], {"action": "move", "steps": 1})
        self.assertEqual(new, 'd1(note("c3 ~ e3 g3").fast(2).s("sine"))\n')
        code = self.run_code('d1(note("c3 e3 ~ g3").slow(2).s("sine"))\n')
        new, _ = self.edit(code, self.notes(begin=0, end=2)[1], {"action": "move", "steps": 1})
        self.assertEqual(new, 'd1(note("c3 ~ e3 g3").slow(2).s("sine"))\n')

    def test_it_works_inside_a_section_of_a_song(self):
        code = self.run_code('d1(arrange(("a", 2, note("c3 e3 ~ g3").s("sine")), ("b", 2, s("hh*2"))))\n')
        e3 = [n for n in self.notes(begin=0, end=2) if n["k"] == 52][0]
        new, _ = self.edit(code, e3, {"action": "move", "steps": 1})
        self.assertIn('note("c3 ~ e3 g3")', new)

    def test_what_cannot_be_moved_says_why(self):
        self.run_code('d1(note("c3 [e3 g3]").s("sine"))\nd2(note("c3 e3 ~ g3").rev().s("sine"))\n'
                      'd3(note("c3 e3 ~ g3").every(2, lambda p: p.fast(2)).s("sine"))\nd4(note("c3*2").s("sine"))\n')
        self.refuses(self.notes(0)[0], {"action": "move", "steps": 1}, text="brackets")
        self.refuses(self.notes(1)[0], {"action": "move", "steps": 1}, track="d2", text="cannot be told apart")
        self.refuses(self.notes(2, 0, 4)[0], {"action": "move", "steps": 1}, track="d3", text="cannot be told apart")
        self.refuses(self.notes(3)[0], {"action": "move", "steps": 1}, track="d4", text="brackets")


class InsertTests(Roll):
    def test_a_note_goes_into_a_rest(self):
        code = self.run_code('d1(note("c3 ~ g3 ~").s("sine"))\n')
        new, _ = self.edit(code, {}, {"action": "insert", "time": 0.26, "key": 52, "drum": False})
        self.assertEqual(new, 'd1(note("c3 e3 g3 ~").s("sine"))\n')
        self.run_code(new)
        self.assertEqual(self.keys(), [48, 52, 55])

    def test_a_drum_goes_into_a_rest_with_the_sound_of_its_row(self):
        code = self.run_code('d1(s("bd ~ sn ~"))\n')
        new, _ = self.edit(code, {}, {"action": "insert", "time": 0.3, "key": 42, "label": "hh", "drum": True})
        self.assertEqual(new, 'd1(s("bd hh sn ~"))\n')

    def test_a_later_cycle_and_a_scale(self):
        code = self.run_code('d1(note("c3 ~ g3 ~").s("sine"))\n')
        new, _ = self.edit(code, {}, {"action": "insert", "time": 7.8, "key": 60, "drum": False})
        self.assertEqual(new, 'd1(note("c3 ~ g3 c4").s("sine"))\n')
        code = self.run_code('d1(n("0 ~ 4").scale("C:minor").s("sine"))\n')
        new, _ = self.edit(code, {}, {"action": "insert", "time": 0.4, "key": 53, "drum": False})
        self.assertEqual(new, 'd1(n("0 3 4").scale("C:minor").s("sine"))\n')

    def test_a_step_that_is_taken_and_tracks_without_a_sequence(self):
        self.run_code('d1(note("c3 e3 g3 ~").s("sine"))\nd2(note("c3*2").s("sine"))\nd3(s("~"))\n')
        self.refuses({}, {"action": "insert", "time": 0.3, "key": 50, "drum": False}, text="already has a note")
        self.refuses({}, {"action": "insert", "time": 0.3, "key": 50, "drum": False}, track="d2", text="no plain sequence")
        self.refuses({}, {"action": "insert", "time": 0.3, "key": 50, "drum": True, "label": "bd"}, track="d1",
                     text="no plain sequence")


class RequestTests(Roll):
    def test_bad_requests(self):
        self.run_code('d1(note("c3").s("sine"))\n')
        n = self.notes()[0]
        self.refuses(n, {"action": "pitch", "delta": 1}, track="d9", text="no track")
        with self.assertRaises(EditError):
            self.gui.plan_edit({"track": "d1", "note": n, "actions": []})
        self.refuses(n, {"action": "sing"}, text="unknown edit")
        self.refuses({}, {"action": "delete"}, text="cannot be edited here")
        self.refuses({"x": [{"i": 999999, "f": "note", "a": 0, "b": 2}]}, {"action": "delete"}, text="cannot be edited here")

    def test_the_endpoint_answers_edits_and_explains_refusals(self):
        self.run_code('d1(note("c3 e3").s("sine"))\n')
        conn = http.client.HTTPConnection("127.0.0.1", self.gui.port, timeout=5)
        headers = {"Host": f"127.0.0.1:{self.gui.port}", "X-Pytidal-Token": "t", "Content-Type": "application/json"}
        conn.request("POST", "/api/roll_edit", json.dumps({"track": "d1", "note": self.notes()[0],
                                                           "actions": [{"action": "pitch", "delta": 2}]}), headers)
        r = conn.getresponse()
        data = json.loads(r.read())
        self.assertEqual(r.status, 200)
        self.assertEqual(data["edits"][0]["new"], "d3 e3")
        conn.request("POST", "/api/roll_edit", json.dumps({"track": "d1", "note": self.notes()[0],
                                                           "actions": [{"action": "move", "steps": 5}]}), headers)
        r = conn.getresponse()
        r.read()
        conn.request("POST", "/api/roll_edit", json.dumps({"track": "zz", "note": {}, "actions": [{"action": "delete"}]}), headers)
        r = conn.getresponse()
        data = json.loads(r.read())
        conn.close()
        self.assertEqual(r.status, 400)
        self.assertIn("no track", data["error"]["message"])


if __name__ == "__main__":
    unittest.main()
