"""Tracing notes back to the characters of the code that made them (what the editor highlights while it plays)."""
import json
import time
import unittest
from fractions import Fraction as Fr

from pytidal import Clock, ListSink, Scheduler, arrange, note, s, stack
from pytidal.mini import LocStr, mini, mini_at
from pytidal.pattern import Event, Span
from pytidal.repl import build_namespace
from pytidal.scheduler import SchedEvent
from pytidal.web import Gui


def contexts(p, a=0, b=1):
    """[(start, contexts)] of the notes of a pattern."""
    return sorted(((e.whole.begin, tuple(sorted(e.context))) for e in p.query_arc(a, b) if e.has_onset()),
                  key=lambda t: t[0])


class MiniTests(unittest.TestCase):
    def test_every_atom_knows_its_place_in_the_string(self):
        got = contexts(mini_at("bd sn  hh", 7))
        self.assertEqual([c for _, c in got], [((7, 0, 2),), ((7, 3, 5),), ((7, 7, 9),)])

    def test_numbers_groups_repeats_and_alternation(self):
        self.assertEqual([c for _, c in contexts(mini_at("0 [1 2]*2", 1), 0, 1)][0], ((1, 0, 1),))
        pairs = contexts(mini_at("[a b]*2", 2))
        self.assertEqual([c for _, c in pairs], [((2, 1, 2),), ((2, 3, 4),), ((2, 1, 2),), ((2, 3, 4),)])
        self.assertEqual([c for _, c in contexts(mini_at("<a b>", 3), 0, 1)], [((3, 1, 2),)])
        self.assertEqual([c for _, c in contexts(mini_at("<a b>", 3), 1, 2)], [((3, 3, 4),)])

    def test_rests_have_nothing_and_euclid_and_polymeter_keep_the_word(self):
        self.assertEqual([c for _, c in contexts(mini_at("bd ~ sn", 4))], [((4, 0, 2),), ((4, 5, 7),)])
        euclid = [c for _, c in contexts(mini_at("bd(3,8)", 5))]
        self.assertEqual(len(euclid), 3)
        self.assertTrue(all(c[-1] == (5, 0, 2) for c in euclid))                  # the word; (0, 0, 0) first: the (3,8) is no text
        self.assertEqual({c for _, c in contexts(mini_at("{a b c}%4", 6))}, {((6, 1, 2),), ((6, 3, 4),), ((6, 5, 6),)})

    def test_a_plain_string_carries_no_location_and_the_cache_does_not_mix_them_up(self):
        self.assertEqual(contexts(mini("bd sn")), [(0, ()), (Fr(1, 2), ())])
        self.assertEqual(contexts(mini_at("bd sn", 9))[0][1], ((9, 0, 2),))
        self.assertEqual(contexts(mini("bd sn"))[0][1], ())

    def test_locstr_is_a_string_and_reify_uses_its_place(self):
        text = LocStr("bd sn", 11)
        self.assertEqual(text, "bd sn")
        self.assertEqual(text.upper(), "BD SN")
        self.assertEqual(text.loc_id, 11)
        self.assertEqual(contexts(s(text))[0][1], ((11, 0, 2),))
        self.assertEqual([e.value for e in s(text).query_arc(0, 1)], [{"s": "bd"}, {"s": "sn"}])


class FollowTheNoteTests(unittest.TestCase):
    A, B = LocStr("bd sn", 1), LocStr("0.5 1", 2)

    def test_values_set_by_other_patterns_add_their_origin(self):
        got = contexts(s(self.A).gain(self.B))
        self.assertEqual(got[0][1], ((1, 0, 2), (2, 0, 3)))
        self.assertEqual(got[1][1], ((1, 3, 5), (2, 4, 5)))

    def test_time_changes_keep_the_origin(self):
        for pat in (s(self.A).fast(2), s(self.A).slow(2), s(self.A).rev(), s(self.A).late(0.25), s(self.A).iter(2),
                    s(self.A).every(2, lambda p: p.fast(2)), s(self.A).off(0.25, lambda p: p.gain(0.5)),
                    s(self.A).euclid(3, 8), s(self.A).degrade_by(0.1), s(self.A).swing(4), s(self.A).linger(0.5),
                    s(self.A).ply(2), s(self.A).palindrome(), s(self.A).segment(4), s(self.A).chunk(2, lambda p: p.rev()),
                    s(self.A).jux(lambda p: p.rev()), s(self.A).press(), s(self.A).rolled(), s(self.A).zoom(0, 0.5),
                    s(self.A).rev_range(0, 1), s(self.A).fade_in(2), s(self.A).superimpose(lambda p: p.fast(2))):
            events = [e for e in pat.query_arc(0, 4) if e.has_onset()]
            self.assertTrue(events)
            for e in events:
                self.assertTrue(any(c[0] == 1 for c in e.context), (pat, e))

    def test_a_note_keeps_the_origin_of_its_own_string_when_notes_are_shuffled(self):
        got = {tuple(e.value["note"] for _ in [0]): e.context for e in note(LocStr("c3 e3 g3", 3)).rot(1).query_arc(0, 1)}
        self.assertEqual(got[(52,)], ((3, 3, 5),))                                        # e3 still points at "e3"
        self.assertEqual(got[(48,)], ((3, 0, 2),))

    def test_combining_patterns(self):
        both = stack(s(self.A), s(LocStr("hh", 4)))
        self.assertEqual({c for _, c in contexts(both)}, {((1, 0, 2),), ((1, 3, 5),), ((4, 0, 2),)})
        summed = note(LocStr("c3 e3", 5)) + note(LocStr("12", 6))
        self.assertEqual(contexts(summed)[0][1], ((5, 0, 2), (6, 0, 2)))
        grouped = note(LocStr("c3,e3", 7)).collect()
        self.assertEqual(sorted(grouped.query_arc(0, 1)[0].context), [(7, 0, 2), (7, 3, 5)])

    def test_joins_and_arguments_that_are_patterns(self):
        got = contexts(s(self.A).fast(LocStr("1 2", 8)), 0, 1)
        locs = {c[0] for _, ctx in got for c in ctx}
        self.assertEqual(locs, {1, 8})                                                    # the speed string lit up too

    def test_arrange_and_loops_keep_origins(self):
        song = arrange(("a", 2, s(self.A)), ("b", 2, s(LocStr("hh", 9))), loop_from="b")
        self.assertTrue(all(any(c[0] == 1 for c in e.context) for e in song.query_arc(0, 1) if e.has_onset()))
        self.assertTrue(all(any(c[0] == 9 for c in e.context) for e in song.query_arc(2, 3) if e.has_onset()))
        later = [e for e in song.query_arc(6, 7) if e.has_onset()]                       # past the end: the repeating body
        self.assertTrue(later and all(any(c[0] == 9 for c in e.context) for e in later))

    def test_events_default_to_no_context_and_equality_of_values_is_untouched(self):
        e = Event(Span(Fr(0), Fr(1)), Span(Fr(0), Fr(1)), "x")
        self.assertEqual(e.context, ())
        self.assertEqual(e.with_value(lambda v: v + "y").value, "xy")
        self.assertEqual(s("bd sn").query_arc(0, 1)[0].value, {"s": "bd"})


class SchedulerTests(unittest.TestCase):
    def test_sched_events_carry_the_origin_and_listeners_are_told(self):
        ft = [100.0]
        sink, heard = ListSink(), []
        sched = Scheduler(sink, clock=Clock(1.0, now=lambda: ft[0]), lookahead=0.1)
        sched.listeners.append(heard.append)
        sched.listeners.append(lambda ev: 1 / 0)                                          # a broken listener changes nothing
        sched.set("d1", s(LocStr("bd sn", 5)))
        for _ in range(30):
            ft[0] += 0.05
            sched.tick()
        self.assertGreaterEqual(len(sink.events), 2)
        self.assertEqual(len(heard), len(sink.events))
        self.assertEqual(sink.events[0].context, ((5, 0, 2),))
        self.assertEqual(SchedEvent(0, 0, 0, 0, None, "d1").context, ())


class GuiTests(unittest.TestCase):
    def setUp(self):
        self.sched = Scheduler(ListSink(), cps=1.0)
        self.ns = build_namespace(self.sched)
        self.gui = Gui(self.sched, self.ns, None, port=0, token="t")
        self.gui.start()

    def tearDown(self):
        self.gui.stop()
        self.sched.stop()

    def run_code(self, code, **kw):
        return self.gui.run(code, **kw)

    def locations(self):
        return sorted(self.gui.loc_table.values())

    def test_pattern_strings_are_marked_with_line_and_column(self):
        r = self.run_code('setcps(1)\nd1(s("bd sn").gain("1 .5"))\nd2(note("c3").s("saw"))\n')
        self.assertTrue(r["ok"])
        self.assertEqual(r["run_id"], 1)
        run, rows = 1, self.locations()
        self.assertIn((run, 2, 6), rows)           # the "bd sn" content starts at column 6 of line 2: d1(s("
        self.assertIn((run, 2, 20), rows)          # "1 .5"
        self.assertIn((run, 3, 9), rows)
        self.assertIn((run, 3, 17), rows)          # "saw"

    def test_columns_count_characters_not_bytes(self):
        self.run_code('x = "é"; d1(s("bd"))\n')
        self.assertIn((1, 1, 15), self.locations())              # x = "é"; d1(s(" is 15 characters before bd

    def test_a_block_run_uses_the_lines_of_the_whole_file(self):
        self.run_code('d1(s("bd"))', mode="block", first_line=7)
        self.assertEqual([row[1] for row in self.locations()], [7])

    def test_strings_that_cannot_be_traced_are_left_alone(self):
        r = self.run_code('d1(s("bd\\tsn"))\nd2(s("""hh\nsn"""))\nd3(s(f"{1}"))\nname = "bd sn"\nd4(s(name))\n')
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.locations(), [])
        for name in ("d1", "d2", "d4"):
            self.assertIn(name, self.sched.patterns)

    def test_other_calls_and_their_strings_are_untouched(self):
        r = self.run_code('import os\nd1(s("bd"))\nprint(os.path.join("a", "b"))\n')
        self.assertTrue(r["ok"])
        self.assertIn("a", r["output"])
        self.assertEqual(len(self.locations()), 1)

    def test_errors_still_report_the_right_line_and_a_run_id(self):
        r = self.run_code('d1(s("bd"))\nx = 1 / 0\n')
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"]["line"], 2)
        self.assertEqual(r["run_id"], 1)
        bad = self.run_code("d1(s('bd')")
        self.assertIn("SyntaxError", bad["error"]["message"])
        self.assertEqual(bad["run_id"], 2)

    def test_notes_that_sound_map_back_to_the_text(self):
        self.run_code('d1(s("bd sn").gain("1 .5"))\n')
        events = [e for e in self.sched.patterns["d1"].query_arc(0, 1) if e.has_onset()]
        self.assertEqual(len(events), 2)
        now = time.perf_counter()
        for e in events:
            self.gui._on_event(SchedEvent(now - self.gui.highlight_latency, 0.0, 1.0, 1.0, e.value, "d1", e.context))
        active = self.gui.active_locations()
        self.assertIn([1, 1, 6, 8], active)                       # "bd"
        self.assertIn([1, 1, 9, 11], active)                      # "sn"
        self.assertIn([1, 1, 20, 21], active)                     # the "1" of the gain string
        self.assertIn([1, 1, 22, 24], active)                     # the whole ".5"

    def test_only_notes_that_are_sounding_now_are_reported(self):
        self.run_code('d1(s("bd"))\n')
        e = self.sched.patterns["d1"].query_arc(0, 1)[0]
        now = time.perf_counter()
        self.gui._on_event(SchedEvent(now + 5.0, 0.0, 0.5, 1.0, e.value, "d1", e.context))     # not yet
        self.gui._on_event(SchedEvent(now - 5.0, 0.0, 0.5, 1.0, e.value, "d1", e.context))     # long over
        self.assertEqual(self.gui.active_locations(), [])
        self.gui._on_event(SchedEvent(now - self.gui.highlight_latency - 0.01, 0.0, 0.5, 1.0, e.value, "d1", e.context))
        self.assertEqual(len(self.gui.active_locations()), 1)
        time.sleep(0.7)
        self.assertEqual(self.gui.active_locations(), [])                                      # it has ended

    def test_short_notes_stay_lit_long_enough_to_see(self):
        self.run_code('d1(s("hh"))\n')
        e = self.sched.patterns["d1"].query_arc(0, 1)[0]
        now = time.perf_counter()
        self.gui._on_event(SchedEvent(now - self.gui.highlight_latency, 0.0, 0.001, 1.0, e.value, "d1", e.context))
        self.assertEqual(len(self.gui.active_locations()), 1)

    def test_nothing_is_lit_while_paused(self):
        self.run_code('d1(s("bd"))\n')
        e = self.sched.patterns["d1"].query_arc(0, 1)[0]
        self.gui._on_event(SchedEvent(time.perf_counter() - self.gui.highlight_latency, 0.0, 1.0, 1.0, e.value, "d1", e.context))
        self.sched.pause()
        self.assertEqual(self.gui.active_locations(), [])
        self.sched.resume()
        self.assertEqual(self.gui.active_locations(), [])                                      # forgotten, not just hidden

    def test_the_listener_is_removed_when_the_gui_stops(self):
        self.assertIn(self.gui._on_event, self.sched.listeners)
        self.gui.stop()
        self.assertNotIn(self.gui._on_event, self.sched.listeners)

    def test_the_event_stream_includes_the_active_list(self):
        import http.client

        self.run_code('d1(s("bd"))\n')
        conn = http.client.HTTPConnection("127.0.0.1", self.gui.port, timeout=5)
        conn.request("GET", "/api/events?t=t", headers={"Host": f"127.0.0.1:{self.gui.port}"})
        r = conn.getresponse()
        r.fp.readline()
        payload = json.loads(r.fp.readline()[len(b"data: "):])
        conn.close()
        self.assertIn("active", payload)
        self.assertIsInstance(payload["active"], list)

    def test_a_song_still_plays_the_same_with_traced_strings(self):
        from pytidal.audio import render

        plain = render(s("bd sn").gain("1 .5"), 1, 1.0, tail=0.2)
        self.run_code('d1(s("bd sn").gain("1 .5"))\n')
        traced = render(self.sched.patterns["d1"], 1, 1.0, tail=0.2)
        self.assertEqual(plain.shape, traced.shape)
        self.assertTrue((abs(plain) > 0).any() and (abs(traced) > 0).any())


if __name__ == "__main__":
    unittest.main()
