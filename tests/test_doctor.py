"""``--doctor``: it must say true things about the machine, and never install or change anything."""
import contextlib
import io
import os
import socket
import sys
import tempfile
import types
import unittest
from unittest import mock

from pytidal import doctor
from pytidal.doctor import MISSING, OK, WARN
from pytidal.repl import main


class ReportTests(unittest.TestCase):
    def test_every_check_gives_a_well_formed_row(self):
        rows = doctor.check_all()
        self.assertEqual(rows[0]["name"], "python")
        self.assertEqual(rows[1]["name"], "numpy")
        for row in rows:
            self.assertEqual(set(row), {"name", "status", "detail", "hint"})
            self.assertIn(row["status"], (OK, WARN, MISSING))
            self.assertTrue(row["detail"])
            if row["status"] != OK:
                self.assertTrue(row["hint"], row["name"])                           # whatever is not fine says what to do

    def test_python_and_numpy_are_there_because_the_tests_run(self):
        self.assertEqual(doctor.check_python()["status"], OK)
        self.assertEqual(doctor.check_numpy()["status"], OK)
        with mock.patch.object(sys, "version_info", (3, 8, 0)):
            self.assertEqual(doctor.check_python()["status"], MISSING)

    def test_the_soundfont_variable_is_checked_without_loading_the_font(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("PYTIDAL_SOUNDFONT", None)
            self.assertEqual(doctor.check_soundfont()["status"], WARN)
            os.environ["PYTIDAL_SOUNDFONT"] = os.path.join(tempfile.gettempdir(), "no-such-font.sf2")
            row = doctor.check_soundfont()
            self.assertEqual(row["status"], MISSING)
            self.assertIn("no-such-font", row["detail"])
            with tempfile.NamedTemporaryFile(suffix=".sf2", delete=False) as f:
                f.write(b"not a real font: only its existence is checked")
            try:
                os.environ["PYTIDAL_SOUNDFONT"] = f.name
                self.assertEqual(doctor.check_soundfont()["status"], OK)
            finally:
                os.unlink(f.name)

    def test_sample_folders_are_checked(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("PYTIDAL_SAMPLES", None)
            self.assertEqual(doctor.check_samples()["status"], OK)                    # optional
            folder = tempfile.mkdtemp()
            os.environ["PYTIDAL_SAMPLES"] = os.pathsep.join([folder, folder + "-gone"])
            row = doctor.check_samples()
            self.assertEqual(row["status"], MISSING)
            self.assertIn("-gone", row["detail"])
            os.environ["PYTIDAL_SAMPLES"] = folder
            self.assertEqual(doctor.check_samples()["status"], OK)

    def test_a_busy_port_is_a_warning_not_a_failure(self):
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen(1)
            row = doctor.check_port(taken.getsockname()[1])
            self.assertEqual(row["status"], WARN)
            self.assertIn("next free", row["detail"])
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            free = probe.getsockname()[1]
        self.assertEqual(doctor.check_port(free)["status"], OK)


class AudioAndExportTests(unittest.TestCase):
    def setUp(self):
        self.saved = sys.modules.get("sounddevice", "absent")

    def tearDown(self):
        if self.saved == "absent":
            sys.modules.pop("sounddevice", None)
        else:
            sys.modules["sounddevice"] = self.saved

    def rows(self, **which):
        with mock.patch("shutil.which", side_effect=lambda name: which.get(name)):
            return {r["name"]: r for r in doctor.check_live_audio()}

    def test_no_sounddevice_package(self):
        sys.modules["sounddevice"] = None                                             # makes the import fail
        rows = self.rows()
        self.assertEqual(rows["live audio: sounddevice"]["status"], WARN)
        self.assertIn("pip install sounddevice", rows["live audio: sounddevice"]["hint"])
        self.assertEqual(rows["live audio: pacat (PulseAudio)"]["status"], WARN)
        self.assertEqual(self.rows(pacat="/usr/bin/pacat")["live audio: pacat (PulseAudio)"]["status"], OK)

    def test_a_working_output_device_is_named_and_makes_pacat_unnecessary(self):
        fake = types.ModuleType("sounddevice")
        fake.query_devices = lambda kind: {"name": "Speakers (Test)"}
        sys.modules["sounddevice"] = fake
        rows = self.rows()
        self.assertEqual(rows["live audio: sounddevice"]["status"], OK)
        self.assertIn("Speakers (Test)", rows["live audio: sounddevice"]["detail"])
        self.assertEqual(rows["live audio: pacat (PulseAudio)"]["status"], OK)         # not needed, so not a warning

    def test_no_output_device_says_what_to_do_in_wsl(self):
        fake = types.ModuleType("sounddevice")

        def none(kind):
            raise RuntimeError("Error querying device -1")

        fake.query_devices = none
        sys.modules["sounddevice"] = fake
        row = self.rows()["live audio: sounddevice"]
        self.assertEqual(row["status"], WARN)
        self.assertIn("WSL", row["hint"])

    def test_other_audio_formats_need_soundfile_or_ffmpeg(self):
        for soundfile, ffmpeg, expected in ((True, None, (OK, OK)), (False, "/usr/bin/ffmpeg", (WARN, OK)),
                                            (False, None, (WARN, WARN))):
            with mock.patch("importlib.util.find_spec", return_value=object() if soundfile else None), \
                    mock.patch("shutil.which", return_value=ffmpeg):
                rows = doctor.check_export()
            self.assertEqual((rows[0]["status"], rows[1]["status"]), expected, (soundfile, ffmpeg))


class SummaryAndCommandTests(unittest.TestCase):
    def rows(self, **status):
        base = {"python": OK, "numpy": OK, "live audio: sounddevice": OK, "live audio: pacat (PulseAudio)": OK,
                "export: soundfile": OK, "export: ffmpeg": OK, "midi: mido": OK}
        base.update({k.replace("__", ": ").replace("_", " "): v for k, v in status.items()})
        return [{"name": n, "status": s, "detail": "", "hint": ""} for n, s in base.items()]

    def test_the_summary_says_what_you_can_do(self):
        lines = doctor.summary(self.rows())
        self.assertIn("yes, through sounddevice", lines[0])
        self.assertIn("ogg, flac and mp3", lines[1])
        self.assertEqual(lines[2], "Record a MIDI keyboard: yes")
        rows = self.rows()
        for r in rows:
            if r["name"] in ("live audio: sounddevice", "live audio: pacat (PulseAudio)", "export: soundfile", "export: ffmpeg",
                             "midi: mido"):
                r["status"] = WARN
        lines = doctor.summary(rows)
        self.assertIn("not yet", lines[0])
        self.assertIn("need soundfile or ffmpeg", lines[1])
        self.assertIn("not yet", lines[2])
        broken = [dict(r, status=MISSING) if r["name"] == "numpy" else r for r in self.rows()]
        self.assertEqual(len(doctor.summary(broken)), 1)                              # nothing else is promised

    def test_the_command_prints_the_report_and_its_exit_code_follows_what_is_missing(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["--doctor"])
        text = out.getvalue()
        self.assertIn("pytidal doctor", text)
        self.assertIn("python", text)
        self.assertIn("Play live", text)
        self.assertEqual(code, 0 if "MISSING" not in text.split("\n\n")[1] else 1)
        fixed = [{"name": "python", "status": OK, "detail": "ok", "hint": ""},
                 {"name": "numpy", "status": MISSING, "detail": "not installed", "hint": "pip install numpy"}]
        with mock.patch.object(doctor, "check_all", return_value=fixed), contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(main(["--doctor"]), 1)
        self.assertIn("-> pip install numpy", shown.getvalue())                       # a hint under what is missing

    def test_the_doctor_changes_nothing(self):
        before = dict(os.environ)
        with contextlib.redirect_stdout(io.StringIO()):
            doctor.main()
        self.assertEqual(dict(os.environ), before)


if __name__ == "__main__":
    unittest.main()
