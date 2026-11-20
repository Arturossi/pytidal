"""Exporting: the shared export_song function, and the page's export jobs."""
import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from fractions import Fraction as Fr
from unittest import mock


from pytidal import ListSink, Scheduler, arrange, note, s
from pytidal.export import ExportError, export_song, section_span
from pytidal.repl import build_namespace
from pytidal.viz import read_png
from pytidal.web import Gui, export_formats

import importlib.util

HAVE_SF = importlib.util.find_spec("soundfile") is not None

TRACKS = {"d1": s("bd sn").gain(0.8), "d2": note("c3 e3 g3 c4").s("sine").release(0.05).gain(0.5)}


def tmp():
    return tempfile.mkdtemp()


def wav_frames(path):
    import wave

    with wave.open(path, "rb") as w:
        return w.getnframes(), w.getframerate(), w.getsampwidth()


class SectionTests(unittest.TestCase):
    SECTIONS = [("a", Fr(0), Fr(2)), ("b", Fr(2), Fr(6)), ("tail", Fr(6), None)]

    def test_a_named_section_gives_its_start_and_length(self):
        self.assertEqual(section_span(self.SECTIONS, "b", None), (2, 4))

    def test_no_section_gives_the_asked_length(self):
        self.assertEqual(section_span(self.SECTIONS, None, 8), (0, 8))

    def test_errors_say_what_is_wrong(self):
        with self.assertRaisesRegex(ExportError, "no section called 'zzz'.*a, b"):
            section_span(self.SECTIONS, "zzz", None, ["a", "b"])
        with self.assertRaisesRegex(ExportError, "length of that section is unknown"):
            section_span(self.SECTIONS, "tail", None)
        with self.assertRaisesRegex(ExportError, "none"):
            section_span([], "x", None)


class ExportSongTests(unittest.TestCase):
    def test_the_mix_is_written_with_the_right_length(self):
        d = tmp()
        lines = []
        files = export_song(TRACKS, 1.0, mix=os.path.join(d, "mix.wav"), cycles=2, samplerate=22050, log=lines.append)
        self.assertEqual(files, [os.path.join(d, "mix.wav")])
        frames, rate, width = wav_frames(files[0])
        self.assertEqual((rate, width), (22050, 2))
        self.assertGreaterEqual(frames, 2 * 22050)
        self.assertTrue(any("rendering 2 cycles at 1.0000 cps" in line for line in lines))
        self.assertTrue(any(line.startswith("[pytidal] wrote") for line in lines))

    def test_a_loop_has_exactly_the_length_and_loop_points(self):
        d = tmp()
        files = export_song(TRACKS, 1.0, mix=os.path.join(d, "loop.wav"), cycles=2, loop=True, samplerate=22050)
        self.assertEqual(wav_frames(files[0])[0], 2 * 22050)
        self.assertIn(b"smpl", open(files[0], "rb").read())                  # the loop chunk follows the audio
        bare = export_song(TRACKS, 1.0, mix=os.path.join(d, "bare.wav"), cycles=2, loop=True, loop_tags=False,
                           samplerate=22050)
        self.assertNotIn(b"smpl", open(bare[0], "rb").read())

    def test_float_makes_a_32_bit_wav(self):
        d = tmp()
        files = export_song(TRACKS, 1.0, mix=os.path.join(d, "f.wav"), cycles=1, float32=True, samplerate=22050)
        self.assertEqual(wav_frames_or_format(files[0]), "float32")

    def test_stems_get_one_file_per_track_with_peaks(self):
        d = tmp()
        lines = []
        files = export_song(TRACKS, 1.0, stems=os.path.join(d, "stems"), cycles=1, samplerate=22050, log=lines.append)
        self.assertEqual(sorted(os.path.basename(f) for f in files), ["d1.wav", "d2.wav"])
        self.assertEqual(len([line for line in lines if "peak" in line]), 2)

    def test_midi_and_pictures(self):
        d = tmp()
        out = export_song(TRACKS, 1.0, midi=os.path.join(d, "x.mid"), roll=os.path.join(d, "r.png"),
                          waveform=os.path.join(d, "w.png"), spectrogram=os.path.join(d, "s.png"), cycles=2,
                          samplerate=22050)
        self.assertEqual([os.path.basename(f) for f in out], ["x.mid", "r.png", "w.png", "s.png"])
        for png in out[1:]:
            self.assertEqual(read_png(png).shape[2], 3)
        self.assertEqual(open(out[0], "rb").read(4), b"MThd")

    def test_a_text_piano_roll(self):
        d = tmp()
        out = export_song(TRACKS, 1.0, roll=os.path.join(d, "r.txt"), cycles=1)
        self.assertIn("c3", open(out[0], encoding="utf-8").read())

    def test_a_section_and_everything_together(self):
        d = tmp()
        song = {"d1": arrange(("a", 2, s("bd")), ("b", 2, s("sn")))}
        begin, cycles = section_span([("a", Fr(0), Fr(2)), ("b", Fr(2), Fr(4))], "b", None)
        files = export_song(song, 1.0, mix=os.path.join(d, "b.wav"), midi=os.path.join(d, "b.mid"), cycles=cycles,
                            begin=begin, section_label="b", loop=True, check_loop=True, samplerate=22050)
        self.assertEqual(sorted(os.path.splitext(f)[1] for f in files), [".mid", ".wav"])
        wav = [f for f in files if f.endswith(".wav")][0]
        self.assertEqual(wav_frames(wav)[0], 2 * 22050)

    def test_seam_checks_are_reported(self):
        d = tmp()
        lines = []
        export_song(TRACKS, 1.0, mix=os.path.join(d, "m.wav"), stems=os.path.join(d, "st"), cycles=2, loop=True,
                    check_loop=True, samplerate=22050, log=lines.append)
        seam = [line for line in lines if ": seam" in line]
        self.assertEqual(len(seam), 3)                                   # the mix and the two stems
        self.assertTrue(all(line.startswith("[pytidal]") for line in seam))

    @unittest.skipUnless(HAVE_SF, "needs soundfile")
    def test_ogg_and_flac(self):
        d = tmp()
        out = export_song(TRACKS, 1.0, mix=os.path.join(d, "m.ogg"), stems=os.path.join(d, "st"), stems_format="flac",
                          cycles=1, samplerate=22050)
        self.assertTrue(all(os.path.getsize(f) > 100 for f in out))
        self.assertEqual(open(out[0], "rb").read(4), b"OggS")

    def test_progress_ends_at_one_and_never_goes_back(self):
        d = tmp()
        seen = []
        export_song(TRACKS, 1.0, mix=os.path.join(d, "m.wav"), stems=os.path.join(d, "st"), midi=os.path.join(d, "x.mid"),
                    cycles=1, samplerate=22050, progress=lambda f, text: seen.append((f, text)), log=lambda _: None)
        fractions = [f for f, _ in seen]
        self.assertEqual(fractions, sorted(fractions))
        self.assertAlmostEqual(fractions[-1], 1.0)

    def test_files_go_into_folders_that_do_not_exist_yet(self):
        d = os.path.join(tmp(), "a", "b")
        out = export_song(TRACKS, 1.0, mix=os.path.join(d, "m.wav"), cycles=1, samplerate=22050)
        self.assertTrue(os.path.isfile(out[0]))

    def test_mistakes_are_explained(self):
        d = tmp()
        mix = os.path.join(d, "m.wav")
        for kwargs, text in (({"patterns": {}}, "no tracks"), ({"mix": None}, "at least one output"),
                             ({"samplerate": 100}, "sample rate"), ({"check_loop": True}, "needs loop"),
                             ({"stems_format": "aac", "stems": d}, "unknown stem format"),
                             ({"cycles": 0}, "more than 0")):
            args = {"patterns": TRACKS, "mix": mix, "cycles": 1, "samplerate": 22050}
            args.update(kwargs)
            patterns = args.pop("patterns")
            with self.assertRaisesRegex(ExportError, text):
                export_song(patterns, 1.0, log=lambda _: None, **args)

    @unittest.skipIf(HAVE_SF, "soundfile is installed")
    def test_a_format_that_needs_soundfile_says_so(self):                # pragma: no cover
        with self.assertRaises(ExportError):
            export_song(TRACKS, 1.0, mix=os.path.join(tmp(), "m.ogg"), cycles=1, samplerate=22050)

    def test_the_formats_that_can_be_written_are_reported(self):
        f = export_formats()
        self.assertTrue(f["wav"])
        self.assertEqual(set(f), {"wav", "ogg", "flac", "mp3"})


def wav_frames_or_format(path):
    """The sample format of a wav: 'int16', 'float32', ..."""
    import struct

    data = open(path, "rb").read(64)
    tag = struct.unpack("<H", data[20:22])[0]
    bits = struct.unpack("<H", data[34:36])[0]
    return "float32" if tag == 3 and bits == 32 else f"int{bits}"


# ---------------------------------------------------------------------------------------------------- the page
class Server:
    def __init__(self, path=None):
        self.sched = Scheduler(ListSink(), cps=1.0)
        self.ns = build_namespace(self.sched)
        self.gui = Gui(self.sched, self.ns, path, port=0, token="t")
        self.gui.start()
        self.dir = tmp()
        self.gui.export_dir = __import__("pathlib").Path(self.dir)

    def call(self, method, path, body=None, token=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.gui.port, timeout=10)
        h = {"Host": f"127.0.0.1:{self.gui.port}"}
        if token:
            h["X-Pytidal-Token"] = "t"
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        conn.request(method, path, data, h)
        r = conn.getresponse()
        raw = r.read()
        conn.close()
        try:
            return r.status, json.loads(raw)
        except ValueError:
            return r.status, raw

    def finish(self, job, timeout=60):
        end = time.time() + timeout
        while time.time() < end:
            st = self.call("GET", f"/api/export?id={job}")[1]
            if st["state"] != "running":
                return st
            time.sleep(0.05)
        raise AssertionError("the export did not finish")

    def close(self):
        self.gui.stop()
        self.sched.stop()


class PageExportTests(unittest.TestCase):
    def setUp(self):
        self.srv = Server()
        self.srv.sched.set("d1", arrange(("a", 2, s("bd sn")), ("b", 2, s("hh*4"))))
        self.srv.sched.set("d2", note("c3 e3").s("sine").release(0.05))

    def tearDown(self):
        self.srv.close()

    def start(self, **options):
        body = {"name": "demo", "mix": True, "samplerate": 22050, "length": {"kind": "cycles", "cycles": 2}}
        body.update(options)
        return self.srv.call("POST", "/api/export", body)

    def test_the_form_gets_what_it_needs(self):
        info = self.srv.call("GET", "/api/export_info")[1]
        self.assertEqual(info["tracks"], ["d1", "d2"])
        self.assertEqual(info["length"], 4)
        self.assertEqual([x[0] for x in info["sections"]], ["a", "b"])
        self.assertTrue(info["formats"]["wav"])
        self.assertEqual(info["folder"], self.srv.dir)
        self.assertEqual(info["name"], "song")
        self.assertFalse(info["busy"])

    def test_an_export_runs_reports_progress_and_lists_its_files(self):
        status, r = self.start(stems=True, midi=True, roll="png", waveform=True, spectrogram=True, loop=True,
                               check_loop=True)
        self.assertEqual(status, 200)
        st = self.srv.finish(r["job"])
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["progress"], 1.0)
        names = sorted(f["path"] for f in st["files"])
        self.assertEqual(names, ["demo.mid", "demo.wav", "demo_roll.png", "demo_spectrogram.png", "demo_waveform.png",
                                 "stems/d1.wav", "stems/d2.wav"])
        self.assertTrue(all(f["size"] > 0 for f in st["files"]))
        self.assertTrue(any("seam" in line for line in st["log"]))
        self.assertTrue(os.path.isfile(os.path.join(self.srv.dir, "demo", "demo.wav")))

    def test_the_length_can_be_the_song_a_section_or_a_number_of_cycles(self):
        for length, frames in (({"kind": "song"}, 4 * 22050), ({"kind": "section", "section": "b"}, 2 * 22050),
                               ({"kind": "cycles", "cycles": 3}, 3 * 22050)):
            st = self.srv.finish(self.start(length=length, loop=True)[1]["job"])
            self.assertEqual(st["state"], "done", st)
            self.assertEqual(wav_frames(os.path.join(self.srv.dir, "demo", "demo.wav"))[0], frames, length)

    def test_the_looped_stretch_can_be_exported(self):
        self.assertIsNone(self.srv.call("GET", "/api/export_info")[1]["loop"])
        status, refused = self.start(length={"kind": "loop"})
        self.assertEqual(status, 400)                                                  # nothing is looped yet
        self.assertIn("Shift+drag", refused["error"]["message"])
        self.srv.sched.loop_region(1, 3.5, "now")
        self.assertEqual(self.srv.call("GET", "/api/export_info")[1]["loop"], [1.0, 3.5])
        st = self.srv.finish(self.start(length={"kind": "loop"}, midi=True, loop=True)[1]["job"])      # loop: no extra tail
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(wav_frames(os.path.join(self.srv.dir, "demo", "demo.wav"))[0], int(2.5 * 22050))   # just that stretch
        self.assertTrue(any("the loop" in line for line in st["log"]))

    def test_only_the_chosen_tracks_are_written(self):
        st = self.srv.finish(self.start(stems=True, tracks=["d2"])[1]["job"])
        self.assertEqual(sorted(f["path"] for f in st["files"]), ["demo.wav", "stems/d2.wav"])

    def test_finished_files_can_be_downloaded_and_nothing_else(self):
        job = self.start()[1]["job"]
        self.srv.finish(job)
        status, data = self.srv.call("GET", f"/api/download?job={job}&file=demo.wav")
        self.assertEqual(status, 200)
        self.assertEqual(data[:4], b"RIFF")
        self.assertEqual(len(data), os.path.getsize(os.path.join(self.srv.dir, "demo", "demo.wav")))
        for bad in ("../demo/demo.wav", "..%2F..%2Fsecret", "missing.wav", ""):
            self.assertEqual(self.srv.call("GET", f"/api/download?job={job}&file={bad}")[0], 404, bad)
        self.assertEqual(self.srv.call("GET", "/api/download?job=99&file=demo.wav")[0], 404)
        self.assertEqual(self.srv.call("GET", f"/api/download?job={job}&file=demo.wav", token=False)[0], 401)

    def test_bad_requests_are_refused_with_a_reason(self):
        for body, text in (({"name": "../evil"}, "name"), ({"name": "a/b"}, "name"), ({"tracks": ["d9"]}, "no such track"),
                           ({"tracks": []}, "at least one track"), ({"mix": False}, "at least one output"),
                           ({"length": {"kind": "section", "section": "zzz"}}, "no section"),
                           ({"length": {"kind": "cycles", "cycles": 0}}, "cycles"),
                           ({"length": {"kind": "weird"}}, "unknown length"), ({"mix_format": "aac"}, "unknown format"),
                           ({"roll": "gif"}, "piano roll"), ({"check_loop": True}, "needs loop")):
            status, r = self.start(**body)
            self.assertEqual(status, 400, body)
            if text:
                self.assertIn(text, r["error"]["message"], body)
        self.assertEqual(self.srv.call("GET", "/api/export?id=nope")[0], 400)

    def test_a_missing_name_becomes_song(self):
        st = self.srv.finish(self.start(name="")[1]["job"])
        self.assertEqual(st["state"], "done", st)
        self.assertTrue(os.path.isfile(os.path.join(self.srv.dir, "song", "song.wav")))

    def test_an_export_that_fails_reports_the_error_instead_of_dying(self):
        if HAVE_SF:
            self.skipTest("needs a missing format")
        st = self.srv.finish(self.start(mix_format="ogg")[1]["job"])       # pragma: no cover
        self.assertEqual(st["state"], "error")

    def test_a_pattern_that_breaks_while_rendering_is_reported(self):
        from pytidal import Pattern

        def boom(span):
            raise RuntimeError("bad pattern")

        self.srv.sched.set("d3", Pattern(boom))
        st = self.srv.finish(self.start()[1]["job"])
        self.assertEqual(st["state"], "error")
        self.assertIn("bad pattern", st["error"])

    def test_only_one_export_runs_at_a_time(self):
        gate = threading.Event()

        def slow(patterns, cps, **kw):
            gate.wait(10)
            return []

        with mock.patch("pytidal.export.export_song", slow):
            first = self.start()
            self.assertEqual(first[0], 200)
            self.assertTrue(self.srv.call("GET", "/api/export_info")[1]["busy"])
            second = self.start()
            self.assertEqual(second[0], 409)
            gate.set()
            self.srv.finish(first[1]["job"])
        self.assertEqual(self.start()[0], 200)                             # free again

    def test_a_song_without_a_known_length_needs_a_number_of_cycles(self):
        self.srv.sched.set("d1", s("bd"))
        self.srv.sched.clear_marks()
        status, r = self.start(length={"kind": "song"})
        self.assertEqual(status, 400)
        self.assertIn("length of the song is unknown", r["error"]["message"])

    def test_the_export_folder_is_next_to_the_song_file(self):
        d = tmp()
        path = os.path.join(d, "song.py")
        open(path, "w").write("d1(s('bd'))\n")
        gui = Gui(self.srv.sched, self.srv.ns, path, port=0, token="x")
        self.assertEqual(str(gui.export_dir), os.path.join(os.path.realpath(d), "exports"))
        self.assertEqual(gui.export_info()["name"], "song")


class CommandLineParityTests(unittest.TestCase):
    def test_the_command_line_uses_the_same_function(self):
        import contextlib
        import io

        from pytidal.repl import main

        d = tmp()
        song = os.path.join(d, "song.py")
        open(song, "w").write('d1(arrange(("a", 2, s("bd")), ("b", 2, s("sn"))))\nd2(note("c3 e3").s("sine"))\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main([song, "--cycles", "2", "--render", os.path.join(d, "m.wav"), "--stems", os.path.join(d, "st"),
                         "--midi", os.path.join(d, "m.mid"), "--piano-roll", os.path.join(d, "r.png"),
                         "--waveform", os.path.join(d, "w.png"), "--spectrogram", os.path.join(d, "s.png"),
                         "--loop", "--check-loop", "--samplerate", "22050", "--section", "b"])
        self.assertEqual(code, 0)
        for name in ("m.wav", "m.mid", "r.png", "w.png", "s.png", "st/d1.wav", "st/d2.wav"):
            self.assertTrue(os.path.isfile(os.path.join(d, *name.split("/"))), name)
        text = out.getvalue()
        self.assertIn("section 'b'", text)
        self.assertIn("seam", text)
        self.assertEqual(wav_frames(os.path.join(d, "m.wav"))[0], 4 * 22050)             # 2 cycles at 0.5 cps

    def test_any_range_of_cycles_can_be_rendered(self):
        import contextlib
        import io

        from pytidal.repl import main

        d = tmp()
        song = os.path.join(d, "song.py")
        open(song, "w").write('d1(arrange(("a", 2, s("bd")), ("b", 2, s("sn"))))\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main([song, "--from", "1", "--to", "3.5", "--render", os.path.join(d, "r.wav"), "--loop",
                         "--samplerate", "22050"])
        self.assertEqual(code, 0)
        self.assertEqual(wav_frames(os.path.join(d, "r.wav"))[0], 5 * 22050)             # 2.5 cycles at 0.5 cps
        self.assertIn("cycles 1 to 3.5", out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            code = main([song, "--from", "2", "--render", os.path.join(d, "s.wav"), "--cycles", "1", "--loop",
                         "--samplerate", "22050"])                                        # a start and the usual length
        self.assertEqual(wav_frames(os.path.join(d, "s.wav"))[0], 2 * 22050)
        for argv in (["--from", "3", "--to", "3"], ["--from", "5", "--to", "2"], ["--from", "-1", "--to", "2"],
                     ["--section", "a", "--from", "0", "--to", "1"]):
            with self.assertRaises(SystemExit) as cm:
                main([song, "--render", os.path.join(d, "x.wav")] + argv)
            self.assertIn("pytidal:", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
