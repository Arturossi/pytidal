"""The browser front end's server: security, state, running code, linting, the roll, help, transport, saving."""
import http.client
import json
import os
import tempfile
import threading
import time
import unittest


from pytidal import Scheduler, ListSink, arrange, pure, s
from pytidal.audio import Mixer
from pytidal.repl import build_namespace
from pytidal.web import Gui, build_symbols, guide_docs, roll_notes


class Server:
    """A Gui on a free port with a real (not started) Scheduler."""

    def __init__(self, path=None, sink=None):
        self.sched = Scheduler(sink or ListSink(), cps=0.5)
        self.ns = build_namespace(self.sched)
        self.gui = Gui(self.sched, self.ns, path, port=0, token="test-token")
        self.gui.start()
        self.port = self.gui.port

    def request(self, method, path, body=None, token=True, host=None, headers=None, raw=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Host": host or f"127.0.0.1:{self.port}"}
        if token:
            h["X-Pytidal-Token"] = "test-token"
        h.update(headers or {})
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=h)
        r = conn.getresponse()
        payload = r.read()
        conn.close()
        try:
            return r.status, json.loads(payload)
        except ValueError:
            return r.status, payload.decode("utf-8", "replace")

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body, **kw):
        return self.request("POST", path, body, **kw)

    def close(self):
        self.gui.stop()
        self.sched.stop()


class Base(unittest.TestCase):
    def setUp(self):
        self.srv = Server()

    def tearDown(self):
        self.srv.close()


class SecurityTests(Base):
    def test_no_token_no_service(self):
        status, body = self.srv.get("/api/state", token=False)
        self.assertEqual(status, 401)
        self.assertFalse(body["ok"])
        self.assertEqual(self.srv.post("/api/run", {"code": "x = 1"}, token=False)[0], 401)
        self.assertEqual(self.srv.get("/api/state", headers={"X-Pytidal-Token": "wrong"})[0], 401)
        self.assertFalse("x" in self.srv.ns)

    def test_the_token_can_also_come_in_the_link(self):
        self.assertEqual(self.srv.get("/api/state?t=test-token", token=False)[0], 200)
        self.assertEqual(self.srv.get("/?t=test-token", token=False)[0], 200)
        self.assertEqual(self.srv.get("/", token=False)[0], 401)

    def test_a_foreign_host_header_is_refused(self):
        for host in ("evil.example.com", f"evil.example.com:{self.srv.port}", "127.0.0.1:1"):
            self.assertEqual(self.srv.get("/api/state", host=host)[0], 403, host)
            self.assertEqual(self.srv.post("/api/run", {"code": "x = 1"}, host=host)[0], 403)
        self.assertEqual(self.srv.get("/api/state", host=f"localhost:{self.srv.port}")[0], 200)

    def test_it_only_listens_on_the_loopback_address(self):
        self.assertEqual(self.srv.gui._httpd.server_address[0], "127.0.0.1")
        self.assertIn("127.0.0.1", self.srv.gui.url)

    def test_the_page_carries_the_token_and_the_assets_load(self):
        status, page = self.srv.get("/?t=test-token", token=False)
        self.assertEqual(status, 200)
        self.assertIn('"test-token"', page)
        self.assertNotIn("__TOKEN__", page)
        self.assertEqual(self.srv.get("/app.js", token=False)[0], 200)
        self.assertEqual(self.srv.get("/style.css", token=False)[0], 200)
        self.assertEqual(self.srv.get("/nope")[0], 404)
        self.assertEqual(self.srv.get("/../../etc/passwd", token=False)[0], 404)

    def test_oversized_and_malformed_requests(self):
        self.assertEqual(self.srv.post("/api/run", {"code": "x" * 2_100_000})[0], 413)
        self.assertEqual(self.srv.request("POST", "/api/run", raw=b"{nope")[0], 400)
        self.assertEqual(self.srv.post("/api/transport", {"action": "dance"})[0], 400)
        self.assertEqual(self.srv.post("/api/nothing", {})[0], 404)

    def test_the_port_search_skips_a_taken_port(self):
        other = Server()
        try:
            third = Gui(other.sched, other.ns, None, port=other.port, token="t")
            third.start()
            self.assertNotEqual(third.port, other.port)
            third.stop()
        finally:
            other.close()


class StateAndTransportTests(Base):
    def test_state_describes_the_song(self):
        self.srv.sched.set("d1", arrange(("a", 2, pure("A")), ("b", 2, pure("B"))))
        self.srv.sched.set("d2", s("hh*4"))
        st = self.srv.get("/api/state")[1]
        self.assertEqual(st["length"], 4)
        self.assertEqual([x[0] for x in st["sections"]], ["a", "b"])
        self.assertEqual([t["name"] for t in st["tracks"]], ["d1", "d2"])
        self.assertEqual(st["cps"], 0.5)
        self.assertFalse(st["paused"])
        self.assertGreater(st["version"], 0)

    def test_transport_pause_play_stop_seek(self):
        sched = self.srv.sched
        sched.set("d1", s("bd"))
        st = self.srv.post("/api/transport", {"action": "pause"})[1]
        self.assertTrue(st["paused"])
        st = self.srv.post("/api/transport", {"action": "seek", "cycle": 5.5})[1]
        self.assertEqual(st["pos"], 5.5)
        st = self.srv.post("/api/transport", {"action": "play"})[1]
        self.assertFalse(st["paused"])
        self.assertTrue(sched._thread and sched._thread.is_alive())
        st = self.srv.post("/api/transport", {"action": "stop"})[1]
        self.assertTrue(st["paused"])
        self.assertEqual(st["pos"], 0)
        st = self.srv.post("/api/transport", {"action": "toggle"})[1]
        self.assertFalse(st["paused"])

    def test_mute_solo_tempo_and_goto(self):
        sched = self.srv.sched
        sched.set("d1", arrange(("a", 2, pure("A")), ("b", 2, pure("B"))))
        sched.set("d2", s("hh"))
        st = self.srv.post("/api/mute", {"track": "d2", "on": True})[1]
        self.assertTrue(st["tracks"][1]["muted"])
        st = self.srv.post("/api/mute", {"track": "d2", "on": False})[1]
        self.assertFalse(st["tracks"][1]["muted"])
        st = self.srv.post("/api/solo", {"track": "d1", "on": True})[1]
        self.assertTrue(st["tracks"][0]["soloed"])
        self.assertFalse(st["tracks"][1]["audible"])
        st = self.srv.post("/api/solo", {"track": "d1", "on": False})[1]
        self.assertTrue(st["tracks"][1]["audible"])
        st = self.srv.post("/api/cps", {"cps": 0.75})[1]
        self.assertEqual(st["cps"], 0.75)
        self.assertEqual(self.srv.post("/api/cps", {"cps": 99})[0], 400)
        self.srv.post("/api/transport", {"action": "pause"})
        st = self.srv.post("/api/goto", {"where": "b"})[1]
        self.assertEqual(st["pos"], 2)
        self.assertEqual(self.srv.post("/api/goto", {"where": "nowhere"})[0], 400)
        self.assertEqual(self.srv.post("/api/mute", {})[0], 400)

    def test_a_stretch_can_be_looped_and_released_from_the_page(self):
        srv = Server()
        try:
            srv.sched.set("d1", s("bd"))
            state = srv.post("/api/transport", {"action": "loop", "cycle": 4, "end": 8})[1]
            self.assertEqual(state["loop"], [4.0, 8.0])
            self.assertTrue(state["looping"])
            self.assertIsNone(srv.post("/api/transport", {"action": "unloop"})[1]["loop"])
            self.assertEqual(srv.post("/api/transport", {"action": "loop", "cycle": 5, "end": 5})[0], 400)   # an empty stretch
            srv.post("/api/transport", {"action": "pause"})
            held = srv.post("/api/transport", {"action": "loop", "cycle": 6, "end": 7.5})[1]
            self.assertEqual((held["pos"], held["loop"], held["paused"]), (6.0, [6.0, 7.5], True))   # a held song waits at its start
        finally:
            srv.close()

    def test_a_note_can_be_auditioned_outside_the_song(self):
        srv = Server()
        try:
            played = srv.post("/api/audition", {"s": "sine", "note": 64, "gain": 0.7, "duration": 0.5})[1]
            self.assertEqual(played["played"], {"s": "sine", "gain": 0.7, "note": 64})
            drum = srv.post("/api/audition", {"s": "bd", "gain": 9, "duration": 99})[1]["played"]
            self.assertEqual(drum, {"s": "bd", "gain": 2.0})                              # a drum has no key; the volume is limited
            events = srv.sched.sink.events
            self.assertEqual([(e.channel, e.value["s"]) for e in events], [("audition", "sine"), ("audition", "bd")])
            self.assertEqual((events[0].duration, events[1].duration), (0.5, 2.0))        # the length is limited too
            self.assertEqual(srv.sched.patterns, {})                                      # nothing was put into the song
            for bad in ({}, {"s": ""}, {"s": "bd; x"}, {"s": "a" * 50}, {"s": "sine", "note": 200}):
                self.assertEqual(srv.post("/api/audition", bad)[0], 400, bad)
        finally:
            srv.close()

    def test_a_mini_notation_string_can_be_previewed_without_running_anything(self):
        srv = Server()
        try:
            r = srv.post("/api/mini", {"text": "bd*2 [sn,cp]"})[1]
            self.assertEqual(r["cycles"], 1)
            rows = [(e["v"], round(e["a"], 3), round(e["b"], 3), e["l"]) for e in r["events"]]
            self.assertEqual(rows, [("bd", 0.0, 0.25, 0), ("bd", 0.25, 0.5, 0), ("sn", 0.5, 1.0, 0), ("cp", 0.5, 1.0, 1)])
            self.assertEqual(r["lanes"], 2)                                            # the chord is stacked, not overlapped
            alternating = srv.post("/api/mini", {"text": "<a b>", "cycles": 4})[1]
            self.assertEqual([e["v"] for e in alternating["events"]], ["a", "b", "a", "b"])
            self.assertEqual(srv.post("/api/mini", {"text": "a", "cycles": 99})[1]["cycles"], 8)       # limited
            self.assertEqual(srv.sched.patterns, {})                                                    # nothing ran, nothing added
        finally:
            srv.close()

    def test_a_preview_says_what_is_wrong_and_refuses_the_absurd(self):
        srv = Server()
        try:
            self.assertTrue(srv.post("/api/mini", {"text": "bd [sn"})[1]["error"].startswith("MiniError"))
            self.assertIn("too long", srv.post("/api/mini", {"text": "a " * 300})[1]["error"])
            numbers = srv.post("/api/mini", {"text": "1 .5 {a b}%4"})[1]["events"]
            self.assertEqual(numbers[0]["v"], "1")
            self.assertEqual(numbers[1]["v"], "0.5")
            many = srv.post("/api/mini", {"text": "a*64", "cycles": 8})[1]["events"]
            self.assertEqual(len(many), 300)                                           # a pattern of 512 events is cut short
        finally:
            srv.close()

    def test_a_keyboard_take_is_written_as_code(self):
        srv = Server()
        try:
            asked = []
            srv.gui.recorder = lambda port, seconds: asked.append((port, seconds)) or [(0.0, 0.2, 60, 90), (1.0, 0.4, 64, 90)]
            r = srv.post("/api/record", {"cycles": 1, "steps": 4, "port": "loop"})[1]
            self.assertEqual(asked, [("loop", 2.0)])                                      # one cycle at 0.5 cps is two seconds
            self.assertEqual((r["code"], r["notes"], r["seconds"]), ('note("c4 ~ e4 ~")', 2, 2.0))
            self.assertEqual(srv.post("/api/record", {"cycles": 99})[1]["seconds"], 16.0)  # limited to 8 cycles
            self.assertEqual(srv.sched.patterns, {})                                      # nothing is put into the song
        finally:
            srv.close()

    def test_a_missing_keyboard_is_a_message_not_a_crash_and_only_one_take_at_a_time(self):
        import threading

        srv = Server()
        try:
            def no_keyboard(port, seconds):
                raise RuntimeError("no MIDI input devices found")

            srv.gui.recorder = no_keyboard
            status, r = srv.post("/api/record", {})
            self.assertEqual(status, 400)
            self.assertIn("no MIDI input", r["error"]["message"])
            release, started = threading.Event(), threading.Event()

            def slow(port, seconds):
                started.set()
                release.wait(5)
                return []

            srv.gui.recorder = slow
            first = threading.Thread(target=lambda: srv.post("/api/record", {}))
            first.start()
            self.assertTrue(started.wait(5))
            status, r = srv.post("/api/record", {})
            self.assertEqual(status, 400)
            self.assertIn("already running", r["error"]["message"])
            release.set()
            first.join(5)
            srv.gui.recorder = lambda port, seconds: []
            self.assertEqual(srv.post("/api/record", {})[1]["notes"], 0)                   # and it can record again
        finally:
            srv.close()

    def test_the_page_can_ask_whether_a_keyboard_is_there_before_a_count_in(self):
        import sys

        saved = sys.modules.get("mido", "absent")
        srv = Server()
        try:
            sys.modules["mido"] = None                                                   # no mido package
            status, r = srv.post("/api/record", {"check": True})
            self.assertEqual(status, 400)
            self.assertIn("mido package", r["error"]["message"])
            self.assertNotIn("ValueError", r["error"]["message"])                        # a message for the user, not a class name
            import types

            fake = types.ModuleType("mido")
            fake.get_input_names = lambda: ["Pad 1"]
            sys.modules["mido"] = fake
            self.assertEqual(srv.post("/api/record", {"check": True})[1], {"ok": True, "inputs": ["Pad 1"]})
            srv.gui.recorder = lambda port, seconds: []
            self.assertEqual(srv.post("/api/record", {"check": True})[1]["inputs"], ["test keyboard"])
        finally:
            srv.close()
            if saved == "absent":
                sys.modules.pop("mido", None)
            else:
                sys.modules["mido"] = saved

    def test_the_setup_tab_gets_the_doctor_report_and_what_this_session_plays_through(self):
        srv = Server()
        try:
            status, r = srv.get("/api/doctor")
            self.assertEqual(status, 200)
            names = [x["name"] for x in r["rows"]]
            self.assertEqual(names[:2], ["python", "numpy"])
            port = [x for x in r["rows"] if x["name"] == "browser port"][0]
            self.assertEqual(port["status"], "ok")                                        # the page holds that port itself
            self.assertIn(str(srv.port), port["detail"])
            self.assertEqual(r["output"]["status"], "warn")                               # a list of events is not a speaker
            self.assertIn("--sink audio", r["output"]["hint"])
            self.assertTrue(r["summary"])
            self.assertEqual(srv.get("/api/doctor", token=False)[0], 401)                 # like everything else, it needs the token
        finally:
            srv.close()
        from pytidal.audio import Mixer

        mixer_sink = type("LiveAudioSink", (), {"mixer": Mixer(44100), "handle": lambda self, ev: None})()
        live = Server(sink=mixer_sink)
        try:
            out = live.get("/api/doctor")[1]["output"]
            self.assertEqual((out["status"], out["detail"]), ("ok", "playing through the built-in synth (sounddevice)"))
        finally:
            live.close()

    def test_hush_clears_the_tracks(self):
        self.srv.sched.set("d1", s("bd"))
        st = self.srv.post("/api/transport", {"action": "hush"})[1]
        self.assertEqual(st["tracks"], [])

    def test_the_hush_button_silences_and_a_second_press_brings_everything_back(self):
        sink = Mixer(44100)
        calls = []
        sink.set_volume = lambda v: calls.append(v)
        self.srv.sched.sink = type("S", (), {"mixer": sink, "stop_all": lambda self_: calls.append("stop"),
                                             "hush": lambda self_: None})()
        self.srv.sched.set("d1", s("bd"))
        self.srv.post("/api/volume", {"track": None, "value": 0.6})
        st = self.srv.post("/api/transport", {"action": "quiet"})[1]
        self.assertTrue(st["quiet"])
        self.assertEqual([t["name"] for t in st["tracks"]], ["d1"])                   # nothing is cleared
        self.srv.post("/api/volume", {"track": None, "value": 0.9})                   # moving the knob does not unsilence
        st = self.srv.post("/api/transport", {"action": "quiet"})[1]
        self.assertFalse(st["quiet"])
        self.assertEqual(calls, [0.6, 0.0, "stop", 0.9])


class RunTests(Base):
    def test_running_code_sets_tracks_and_captures_what_it_prints(self):
        status, r = self.srv.post("/api/run", {"code": "print('hello')\nd1(s('bd sn'))\nvalue = 41 + 1\n"})
        self.assertTrue(r["ok"])
        self.assertIn("hello", r["output"])
        self.assertIn("d1", self.srv.sched.patterns)
        self.assertEqual(self.srv.ns["value"], 42)

    def test_the_names_of_a_whole_file_run_are_fresh_each_time(self):
        self.srv.post("/api/run", {"code": 'd1(arrange(("old", 2, s("bd"))))\n', "mode": "all"})
        self.assertIn("old", self.srv.sched.marks)
        self.srv.post("/api/run", {"code": 'd1(arrange(("new", 2, s("bd"))))\n', "mode": "all"})
        self.assertNotIn("old", self.srv.sched.marks)
        self.assertIn("new", self.srv.sched.marks)

    def test_a_block_run_keeps_the_sections(self):
        self.srv.post("/api/run", {"code": 'd1(arrange(("keep", 2, s("bd"))))\n', "mode": "all"})
        self.srv.post("/api/run", {"code": "d2(s('hh'))", "mode": "block", "first_line": 5})
        self.assertIn("keep", self.srv.sched.marks)

    def test_runtime_errors_report_the_line(self):
        code = "a = 1\nb = 2\nc = undefined_thing\n"
        r = self.srv.post("/api/run", {"code": code})[1]
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"]["line"], 3)
        self.assertIn("NameError", r["error"]["message"])

    def test_a_block_reports_lines_of_the_whole_file(self):
        r = self.srv.post("/api/run", {"code": "x = 1\ny = 1 / 0", "mode": "block", "first_line": 10})[1]
        self.assertEqual(r["error"]["line"], 11)

    def test_syntax_errors_report_line_and_column(self):
        r = self.srv.post("/api/run", {"code": "d1(s('bd')\nd2(", "mode": "block", "first_line": 4})[1]
        self.assertFalse(r["ok"])
        self.assertGreaterEqual(r["error"]["line"], 4)
        self.assertIn("SyntaxError", r["error"]["message"])

    def test_sys_exit_in_user_code_does_not_kill_the_server(self):
        r = self.srv.post("/api/run", {"code": "raise SystemExit(3)"})[1]
        self.assertFalse(r["ok"])
        self.assertEqual(self.srv.get("/api/state")[0], 200)

    def test_names_survive_between_runs_like_a_repl(self):
        self.srv.post("/api/run", {"code": "kick = s('bd*4')"})
        self.srv.post("/api/run", {"code": "d1(kick.gain(0.5))"})
        self.assertIn("d1", self.srv.sched.patterns)


class LintAndHelpTests(Base):
    def test_lint_endpoint(self):
        r = self.srv.post("/api/lint", {"code": 'd1(s("bd").fats(2))\n'})[1]
        self.assertTrue(any("fats" in d["message"] for d in r["diagnostics"]))

    def test_lint_knows_what_earlier_runs_defined(self):
        self.srv.post("/api/run", {"code": "my_beat = s('bd*4')"})
        diags = self.srv.post("/api/lint", {"code": "d1(my_beat)\n"})[1]["diagnostics"]
        self.assertEqual([d for d in diags if "not defined" in d["message"]], [])

    def test_names_from_earlier_runs_are_not_reported_as_hiding_the_library(self):
        self.srv.post("/api/run", {"code": "kick = s('bd*4')\nbass = s('hh')"})
        diags = self.srv.post("/api/lint", {"code": "kick = s('bd*4')\nd1(kick)\n"})[1]["diagnostics"]
        self.assertEqual([d for d in diags if "hides" in d["message"]], [])
        diags = self.srv.post("/api/lint", {"code": "s = 3\n"})[1]["diagnostics"]
        self.assertTrue(any("hides" in d["message"] for d in diags))

    def test_symbols_for_completion_and_help(self):
        sym = self.srv.get("/api/symbols")[1]
        methods = {m["name"]: m for m in sym["methods"]}
        self.assertEqual(methods["fast"]["sig"], "(factor)")
        self.assertIn("fade_in", methods)
        self.assertEqual(methods["gain"]["kind"], "control")
        self.assertTrue(methods["gain"]["doc"])
        top = {t["name"]: t for t in sym["top"]}
        self.assertEqual(top["stack"]["kind"], "function")
        self.assertEqual(top["sine"]["kind"], "pattern")
        self.assertIn("d1", top)
        self.assertIn("hush", top)
        for key, expected in (("sounds", "bd"), ("sounds", "gm_violin"), ("scales", "minor"), ("arp", "converge"),
                              ("kits", "808"), ("curves", "equal_power"), ("vowels", "a")):
            self.assertIn(expected, sym[key])

    def test_the_guide_is_the_source_of_the_descriptions(self):
        docs = guide_docs()
        self.assertIn("gain", docs)
        self.assertIn("volume", docs["gain"].lower())
        self.assertIn("fade_in", docs)
        sym = build_symbols(self.srv.ns)
        self.assertTrue(all(m["doc"] for m in sym["methods"] if m["kind"] == "control"))

    def test_registered_samples_appear_in_the_sound_list(self):
        import io
        import wave
        from contextlib import redirect_stdout

        from pytidal import samples

        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "zork"))
        with wave.open(os.path.join(d, "zork", "a.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(44100)
            w.writeframes(b"\0\0" * 64)
        try:
            with redirect_stdout(io.StringIO()):
                samples(d)
            self.assertIn("zork", self.srv.get("/api/symbols")[1]["sounds"])
        finally:
            samples(None)

    def test_the_guide_endpoint(self):
        self.assertIn("pytidal guide", self.srv.get("/api/guide")[1]["text"])


class RollTests(Base):
    def test_notes_between_two_cycles(self):
        self.srv.sched.set("d1", s("bd sn"))
        self.srv.sched.set("d2", __import__("pytidal").note("c3 e3 g3 c4"))
        r = self.srv.get("/api/roll?from=0&to=2")[1]
        self.assertEqual(r["tracks"], ["d1", "d2"])
        drums = [n for n in r["notes"] if n["d"]]
        melody = [n for n in r["notes"] if not n["d"]]
        self.assertEqual(len(drums), 4)
        self.assertEqual(sorted({n["k"] for n in melody}), [48, 52, 55, 60])
        self.assertEqual({n["l"] for n in drums}, {"bd", "sn"})
        self.assertEqual(melody[0]["l"], "c3")
        self.assertEqual({n["t"] for n in drums}, {0})
        self.assertEqual({n["t"] for n in melody}, {1})

    def test_sounds_without_a_pitch_get_a_row_of_their_own(self):
        self.srv.sched.set("d1", s("noise").note(0))
        self.srv.sched.set("d2", __import__("pytidal").note("c3"))
        notes = self.srv.get("/api/roll?from=0&to=1")[1]["notes"]
        noise = [n for n in notes if n["l"] == "noise"][0]
        self.assertTrue(noise["d"])
        self.assertGreaterEqual(noise["k"], 1000)                      # not a pitch: it must not stretch the roll
        self.assertFalse([n for n in notes if n["l"] == "c3"][0]["d"])

    def test_gain_and_timing_are_reported(self):
        self.srv.sched.set("d1", s("bd").gain(0.5))
        n = self.srv.get("/api/roll?from=0&to=1")[1]["notes"][0]
        self.assertEqual((n["a"], n["b"], n["g"]), (0, 1, 0.5))

    def test_a_broken_pattern_does_not_break_the_view(self):
        from pytidal import Pattern

        def boom(span):
            raise RuntimeError("bad pattern")

        self.srv.sched.set("d1", Pattern(boom))
        self.srv.sched.set("d2", s("hh"))
        r = self.srv.get("/api/roll?from=0&to=1")[1]
        self.assertIn("d1", r["errors"])
        self.assertEqual(len(r["notes"]), 1)

    def test_the_window_and_the_number_of_notes_are_capped(self):
        self.srv.sched.set("d1", s("hh*64"))
        r = self.srv.get("/api/roll?from=0&to=100000")[1]
        self.assertLessEqual(len(r["notes"]), 6000)
        self.assertIn("_", r["errors"])
        small = roll_notes({"d1": s("hh*64")}, 0, 4, max_notes=10)
        self.assertEqual(len(small["notes"]), 10)

    def test_an_empty_song_is_an_empty_roll(self):
        self.assertEqual(self.srv.get("/api/roll?from=0&to=8")[1]["notes"], [])


class FileTests(unittest.TestCase):
    def test_open_and_save_the_song_file(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "song.py")
        with open(path, "w", encoding="utf-8") as f:
            f.write("d1(s('bd'))\n")
        srv = Server(path)
        try:
            r = srv.get("/api/file")[1]
            self.assertEqual((r["path"], r["text"]), ("song.py", "d1(s('bd'))\n"))
            self.assertEqual(srv.post("/api/save", {"text": "d1(s('sn'))\n"})[1]["saved"], "song.py")
            self.assertEqual(open(path, encoding="utf-8").read(), "d1(s('sn'))\n")
            self.assertEqual(srv.get("/api/state")[1]["file"], "song.py")
        finally:
            srv.close()

    def test_without_a_file_there_is_nothing_to_save_to(self):
        srv = Server()
        try:
            self.assertEqual(srv.get("/api/file")[1], {"path": None, "text": "", "run_id": None, "ran_text": ""})
            self.assertEqual(srv.post("/api/save", {"text": "x"})[0], 400)
        finally:
            srv.close()

    def test_songs_of_the_folder_can_be_listed_and_opened_and_wait_paused(self):
        d = tempfile.mkdtemp()
        os.mkdir(os.path.join(d, "more"))
        for name, code in (("a.py", "d1(s('bd'))\n"), ("b.py", "d1(s('sn'))\nd2(s('hh'))\n"), ("_hidden.py", ""),
                           (os.path.join("more", "c.py"), "d3(s('cp'))\n")):
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write(code)
        srv = Server(os.path.join(d, "a.py"))
        try:
            listing = srv.get("/api/songs")[1]
            self.assertEqual(listing["files"], ["a.py", "b.py", "more/c.py"])
            self.assertEqual(listing["current"], "a.py")
            opened = srv.post("/api/open", {"name": "b.py"})[1]
            self.assertTrue(opened["ok"])
            self.assertEqual((opened["path"], opened["text"]), ("b.py", "d1(s('sn'))\nd2(s('hh'))\n"))
            self.assertEqual(sorted(srv.sched.patterns), ["d1", "d2"])
            self.assertTrue(srv.get("/api/state")[1]["paused"])                      # loaded, waiting for play
            self.assertEqual(srv.get("/api/file")[1]["path"], "b.py")
            self.assertEqual(srv.post("/api/open", {"name": "more/c.py"})[1]["path"], "c.py")
            self.assertEqual(sorted(srv.sched.patterns), ["d3"])                     # the old song is gone
            for bad in ("../x.py", "nope.py", "a.txt", "/etc/passwd", "more"):
                self.assertEqual(srv.post("/api/open", {"name": bad})[0], 400, bad)
        finally:
            srv.close()

    def test_closing_the_window_pauses_the_song_after_a_moment(self):
        srv = Server()
        try:
            srv.gui.idle_pause = 0.3
            srv.gui._watch_stop.set()
            srv.gui._watch_stop.clear()
            threading.Thread(target=srv.gui._watch_viewers, daemon=True).start()
            time.sleep(0.5)
            self.assertFalse(srv.sched.paused)                              # no window has been open yet: keep playing
            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
            conn.request("GET", "/api/events?t=test-token", headers={"Host": f"127.0.0.1:{srv.port}"})
            response = conn.getresponse()
            response.fp.readline()
            self.assertEqual(srv.gui.viewers, 1)
            time.sleep(0.6)
            self.assertFalse(srv.sched.paused)                              # a window is open
            response.close()
            conn.close()
            end = time.time() + 5
            while not srv.sched.paused and time.time() < end:
                time.sleep(0.05)
            self.assertTrue(srv.sched.paused)                               # closed: paused
            self.assertEqual(srv.gui.viewers, 0)
        finally:
            srv.close()

    def test_a_new_song_is_made_opened_and_never_over_an_old_one(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "a.py"), "w", encoding="utf-8") as f:
            f.write("d1(s('bd'))\n")
        srv = Server(os.path.join(d, "a.py"))
        try:
            made = srv.post("/api/new", {"name": "fresh start"})[1]
            self.assertTrue(made["ok"])
            self.assertEqual(made["path"], "fresh start.py")
            self.assertTrue(os.path.isfile(os.path.join(d, "fresh start.py")))
            self.assertEqual(sorted(srv.sched.patterns), ["d1", "d2"])               # the starter song, ready to play
            self.assertTrue(srv.get("/api/state")[1]["paused"])
            self.assertEqual(srv.get("/api/file")[1]["path"], "fresh start.py")
            self.assertEqual(srv.post("/api/new", {"name": "fresh start"})[0], 400)    # never over an existing song
            self.assertEqual(srv.post("/api/new", {"name": "a"})[0], 400)
            for bad in ("", "../x", "a/b", "x" * 80):
                self.assertEqual(srv.post("/api/new", {"name": bad})[0], 400, bad)
        finally:
            srv.close()

    def test_a_name_saves_as_a_new_file_and_never_over_an_old_one(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "a.py"), "w", encoding="utf-8") as f:
            f.write("old")
        srv = Server(os.path.join(d, "a.py"))
        try:
            self.assertEqual(srv.post("/api/save", {"text": "new", "name": "mine"})[1]["saved"], "mine.py")
            self.assertEqual(open(os.path.join(d, "mine.py"), encoding="utf-8").read(), "new")
            self.assertEqual(open(os.path.join(d, "a.py"), encoding="utf-8").read(), "old")
            self.assertEqual(srv.get("/api/state")[1]["file"], "mine.py")
            for bad in ("a", "mine", "../up", "x/y", ""):
                other = srv.post("/api/save", {"text": "z", "name": bad})
                if bad == "":                                                        # no name: a plain save of the current file
                    self.assertEqual(other[0], 200)
                else:
                    self.assertEqual(other[0], 400, bad)
        finally:
            srv.close()

    def test_the_volume_settings_are_remembered_next_to_the_song(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "song.py")
        with open(path, "w", encoding="utf-8") as f:
            f.write("d1(s('bd'))\n")
        srv = Server(path)
        try:
            srv.post("/api/volume", {"track": None, "value": 0.6})
            srv.post("/api/volume", {"track": "d1", "value": 1.5})
            srv.post("/api/volume", {"track": "d2", "value": 1.0})
            srv.gui.flush_mix()
            with open(os.path.join(d, "song.mix.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"master": 0.6, "tracks": {"d1": 1.5}})      # a fader at 1 is not stored
        finally:
            srv.close()
        again = Server(path)
        try:
            volume = again.get("/api/state")[1]["volume"]
            self.assertEqual((volume["master"], volume["tracks"]), (0.6, {"d1": 1.5}))
        finally:
            again.close()

    def test_back_to_the_defaults_leaves_no_file_and_a_damaged_file_is_ignored(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "song.py")
        with open(path, "w", encoding="utf-8") as f:
            f.write("d1(s('bd'))\n")
        srv = Server(path)
        try:
            srv.post("/api/volume", {"track": None, "value": 0.5})
            srv.gui.flush_mix()
            self.assertTrue(os.path.exists(os.path.join(d, "song.mix.json")))
            srv.post("/api/volume", {"track": None, "value": 1.0})
            srv.gui.flush_mix()
            self.assertFalse(os.path.exists(os.path.join(d, "song.mix.json")))
        finally:
            srv.close()
        with open(os.path.join(d, "song.mix.json"), "w", encoding="utf-8") as f:
            f.write("{ this is not json")
        again = Server(path)
        try:
            self.assertEqual(again.get("/api/state")[1]["volume"]["master"], 1.0)
        finally:
            again.close()

    def test_opening_another_song_brings_its_own_volume_to_the_mixer(self):
        d = tempfile.mkdtemp()
        for name in ("a.py", "b.py"):
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write("d1(s('bd'))\n")
        with open(os.path.join(d, "a.mix.json"), "w", encoding="utf-8") as f:
            json.dump({"master": 0.4, "tracks": {"d1": 0.7}}, f)
        mixer = Mixer(44100)
        sink = type("Sink", (), {"mixer": mixer, "hush": lambda self: None, "stop_all": lambda self: None})()
        srv = Server(os.path.join(d, "a.py"), sink=sink)
        try:
            self.assertEqual((mixer.volume, mixer.track_volume), (0.4, {"d1": 0.7}))       # loaded at the start
            srv.post("/api/open", {"name": "b.py"})
            self.assertEqual((mixer.volume, mixer.track_volume["d1"]), (1.0, 1.0))         # b has none: back to the defaults
            srv.post("/api/open", {"name": "a.py"})
            self.assertEqual((mixer.volume, mixer.track_volume["d1"]), (0.4, 0.7))
        finally:
            srv.close()

    def test_mute_and_solo_are_remembered_with_the_volumes(self):
        d = tempfile.mkdtemp()
        for name in ("a.py", "b.py"):
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write("d1(s('bd'))\nd2(s('hh'))\n")
        path = os.path.join(d, "a.py")
        srv = Server(path)
        try:
            srv.post("/api/mute", {"track": "d1", "on": True})
            srv.post("/api/solo", {"track": "d2", "on": True})
            srv.gui.flush_mix()
            with open(os.path.join(d, "a.mix.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"master": 1.0, "tracks": {}, "muted": ["d1"], "soloed": ["d2"]})
        finally:
            srv.close()
        again = Server(path)
        try:
            self.assertEqual((again.sched.muted, again.sched.soloed), ({"d1"}, {"d2"}))
            again.post("/api/open", {"name": "b.py"})
            self.assertEqual((again.sched.muted, again.sched.soloed), (set(), set()))       # b has its own (none)
            again.post("/api/open", {"name": "a.py"})
            self.assertEqual((again.sched.muted, again.sched.soloed), ({"d1"}, {"d2"}))
            again.post("/api/mute", {"track": "d1", "on": False})
            again.post("/api/solo", {"track": "d2", "on": False})
            again.gui.flush_mix()
            self.assertFalse(os.path.exists(os.path.join(d, "a.mix.json")))                  # all defaults: no file
        finally:
            again.close()

    def test_examples_are_listed_and_read_but_nothing_else_can_be(self):
        srv = Server()
        try:
            names = srv.get("/api/examples")[1]
            self.assertIn("tutorial_song.py", names)
            self.assertIn("d1(", srv.get("/api/example?name=tutorial_song.py")[1]["text"])
            for bad in ("../pytidal/web.py", "..%2Fpytidal%2Fweb.py", "tutorial_song", "x.txt", "nope.py"):
                self.assertIn(srv.get("/api/example?name=" + bad)[0], (400, 404), bad)
        finally:
            srv.close()


class StaticAssetTests(unittest.TestCase):
    """There is no browser here, so guard the page against the commonest slips: a script that looks up an element the
    page does not have fails silently in the browser."""

    def read(self, name):
        from pytidal.web import STATIC

        return (STATIC / name).read_text(encoding="utf-8")

    def test_the_page_has_undo_and_redo_for_the_mixer_and_loops(self):
        script = self.read("app.js")
        for needed in ("stepHistory", "remember(", "faderDone(", "Ctrl</kbd>+<kbd>Z</kbd>"):
            self.assertIn(needed, script)
        for undoable in ("loop of cycles", "stopping the loop", "of ${name}", "tempo ${bpmText"):   # loops, mute, solo, tempo
            self.assertIn(undoable, script)
        self.assertIn('id="btn-tap"', self.read("index.html"))                                   # and tap tempo is on the page
        self.assertIn('$("btn-tap")', script)
        self.assertIn('id="roll-hear"', self.read("index.html"))                                 # hearing notes can be switched off
        self.assertIn("/api/audition", script)
        self.assertIn('id="mini-preview"', self.read("index.html"))                             # the strip under the editor
        self.assertIn("/api/mini", script)
        self.assertIn('id="btn-new"', self.read("index.html"))                                  # start a new song
        self.assertIn('id="btn-rec"', self.read("index.html"))                                  # recording from a keyboard
        for ident in ("btn-rec-opts", "rec-menu", "rec-cycles", "rec-steps", "rec-count"):                   # the options sit in a popover
            self.assertIn(f'id="{ident}"', self.read("index.html"))
        self.assertIn("/api/record", script)
        self.assertIn('data-tab="setup"', self.read("index.html"))                               # the Setup tab
        self.assertIn("/api/doctor", script)

    def test_every_element_the_script_looks_up_exists_in_the_page(self):
        import re

        page = self.read("index.html")
        script = self.read("app.js")
        ids = set(re.findall(r'id="([\w-]+)"', page)) | set(re.findall(r'id="([\w-]+)"', script))   # the page, and what the script builds
        used = set(re.findall(r'\$\("([\w-]+)"\)', script))
        self.assertEqual(sorted(used - ids), [])
        self.assertGreater(len(used), 30)

    def test_the_page_links_its_assets_and_the_token_slot(self):
        page = self.read("index.html")
        self.assertIn('src="/app.js"', page)
        self.assertIn('href="/style.css"', page)
        self.assertEqual(page.count("__TOKEN__"), 1)

    def test_every_tab_has_a_panel(self):
        import re

        page = self.read("index.html")
        tabs = re.findall(r'data-tab="(\w+)"', page)
        for tab in tabs:
            self.assertIn(f'id="panel-{tab}"', page)

    def test_the_script_uses_the_api_routes_the_server_has(self):
        import re

        routes = set(re.findall(r'"(/api/[a-z]+)', self.read("app.js")))
        server = open(os.path.join(os.path.dirname(__file__), "..", "pytidal", "web.py"), encoding="utf-8").read()
        for route in routes:
            self.assertIn(f'"{route}"', server, route)

    def test_shortcuts_documented_in_the_page_exist_in_the_script(self):
        script = self.read("app.js")
        for needle in ('e.key === "Enter"', 'e.key === "."', 'e.key === " "', 'e.key === "/"', '"F1"', '"Tab"'):
            self.assertIn(needle, script)


class EventsAndAudioTests(unittest.TestCase):
    def test_the_event_stream_sends_state_and_audio(self):
        srv = Server()
        try:
            srv.sched.set("d1", s("bd"))
            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
            conn.request("GET", "/api/events?t=test-token", headers={"Host": f"127.0.0.1:{srv.port}"})
            r = conn.getresponse()
            self.assertEqual(r.status, 200)
            self.assertEqual(r.getheader("Content-Type"), "text/event-stream")
            line1, line2 = r.fp.readline(), r.fp.readline()
            self.assertEqual(line1, b"event: tick\n")
            payload = json.loads(line2[len(b"data: "):])
            self.assertEqual(payload["tracks"][0]["name"], "d1")
            self.assertIn("audio", payload)
            conn.close()
        finally:
            srv.close()

    def count_ticks(self, srv, seconds):
        """How many tick events the stream sends in ``seconds`` (read on a thread, because a read waits for data)."""
        import threading
        import time

        conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
        conn.request("GET", "/api/events?t=test-token", headers={"Host": f"127.0.0.1:{srv.port}"})
        r = conn.getresponse()
        count = [0]

        def read():
            try:
                for line in r.fp:
                    if line == b"event: tick\n":
                        count[0] += 1
            except OSError:
                pass

        thread = threading.Thread(target=read, daemon=True)
        thread.start()
        time.sleep(seconds)
        conn.close()
        thread.join(2)
        return count[0]

    def test_a_still_page_gets_a_heartbeat_not_fifteen_messages_a_second(self):
        srv = Server()
        try:
            srv.sched.set("d1", s("bd"))
            srv.sched.pause()
            still = self.count_ticks(srv, 2.6)
            self.assertGreaterEqual(still, 2)                                              # the first one, then a heartbeat a second
            self.assertLessEqual(still, 5)
        finally:
            srv.close()

    def test_a_playing_page_still_gets_every_tick(self):
        srv = Server()
        try:
            srv.sched.set("d1", s("bd"))
            srv.sched.resume()
            self.assertGreaterEqual(self.count_ticks(srv, 1.0), 10)                       # the position moves, so each one differs
        finally:
            srv.close()

    def test_the_stream_needs_the_token(self):
        srv = Server()
        try:
            self.assertEqual(srv.get("/api/events", token=False)[0], 401)
        finally:
            srv.close()

    def test_a_tap_on_the_mixer_feeds_levels_scope_and_spectrum(self):
        class Sink(ListSink):
            def __init__(self):
                super().__init__()
                self.mixer = Mixer(44100, master=1.0)

        sink = Sink()
        srv = Server(sink=sink)
        try:
            self.assertEqual(srv.gui.audio_view()["scope"], [])
            sink.mixer.add(0, {"s": "sine", "note": 69, "gain": 1.0}, 1.0)
            for _ in range(40):
                sink.mixer.process(512)
            view = srv.gui.audio_view()
            self.assertGreater(view["peak"], 0.1)
            self.assertGreater(view["rms"], 0.05)
            self.assertEqual(len(view["scope"]), 128)
            bars = view["spectrum"]
            self.assertTrue(20 <= len(bars) <= 48)
            self.assertTrue(all(0 <= b <= 1 for b in bars))
            self.assertGreater(max(bars), 0.3)
        finally:
            srv.close()
        self.assertEqual(sink.mixer.taps, [])                # stopping removes the tap

    def test_the_view_is_empty_for_a_sink_without_a_mixer(self):
        srv = Server()
        try:
            view = srv.gui.audio_view()
            self.assertEqual((view["peak"], view["rms"]), (0.0, 0.0))
        finally:
            srv.close()


if __name__ == "__main__":
    unittest.main()
