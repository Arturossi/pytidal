"""The desktop app's own logic (the window itself is checked on a build with ``pytidal.exe --smoke``)."""
import builtins
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pytidal import app


class AppFolderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.examples = self.tmp / "shipped"
        self.examples.mkdir()
        (self.examples / "one.py").write_text("d1(s('bd'))\n", encoding="utf-8")
        self.home = self.tmp / "home"

    def test_a_new_folder_gets_the_examples_and_a_first_song(self):
        app.prepare_home(self.home, self.examples)
        self.assertTrue((self.home / "examples" / "one.py").is_file())
        self.assertTrue((self.home / app.FIRST_SONG).is_file())

    def test_nothing_of_yours_is_ever_overwritten(self):
        app.prepare_home(self.home, self.examples)
        (self.home / "examples" / "one.py").write_text("# mine\n", encoding="utf-8")
        (self.home / app.FIRST_SONG).write_text("# also mine\n", encoding="utf-8")
        app.prepare_home(self.home, self.examples)
        self.assertEqual((self.home / "examples" / "one.py").read_text(encoding="utf-8"), "# mine\n")
        self.assertEqual((self.home / app.FIRST_SONG).read_text(encoding="utf-8"), "# also mine\n")

    def test_the_song_asked_for_wins_then_the_last_one_then_the_first(self):
        app.prepare_home(self.home, self.examples)
        first = self.home / app.FIRST_SONG
        last, asked = self.home / "last.py", self.home / "asked.py"
        for song in (last, asked):
            song.write_text("", encoding="utf-8")
        self.assertEqual(app.choose_song(self.home), first)
        (self.home / "app.json").write_text(json.dumps({"last": str(last)}), encoding="utf-8")
        self.assertEqual(app.choose_song(self.home), last.resolve())
        self.assertEqual(app.choose_song(self.home, str(asked)), asked.resolve())
        last.unlink()
        self.assertEqual(app.choose_song(self.home, str(self.home / "gone.py")), first)

    def test_damaged_settings_are_ignored_and_the_folder_can_be_chosen(self):
        self.home.mkdir()
        (self.home / "app.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(app.read_settings(self.home), {})
        with mock.patch.dict("os.environ", {"PYTIDAL_HOME": str(self.home)}):
            self.assertEqual(app.home_folder(), self.home)


class BrokenSoundTests(unittest.TestCase):
    def test_a_portaudio_that_cannot_start_is_reported_like_a_missing_one(self):
        """On Linux without a sound server, importing sounddevice itself raises PortAudio's own error."""
        from pytidal import audio, doctor

        real = builtins.__import__

        def broken(name, *args, **kwargs):
            if name == "sounddevice":
                raise type("PortAudioError", (Exception,), {})("cannot connect to server")
            return real(name, *args, **kwargs)

        with mock.patch("builtins.__import__", broken):
            with self.assertRaisesRegex(RuntimeError, "could not start"):
                audio.LiveAudioSink()
            self.assertIn("could not start", str(doctor.check_live_audio()))


class BrokenMidiTests(unittest.TestCase):
    def test_a_midi_system_that_cannot_be_opened_is_a_plain_error(self):
        from pytidal import midi

        def refuse():
            raise SystemError("error creating ALSA sequencer client object")

        with mock.patch.dict("sys.modules", {"mido": mock.Mock(get_input_names=refuse)}):
            with self.assertRaisesRegex(RuntimeError, "could not be opened"):
                midi.input_names()


class VersionAndIconTests(unittest.TestCase):
    def test_the_version_is_shown_by_the_command_line_and_the_page(self):
        import contextlib
        import io

        import pytidal
        from pytidal import repl, web

        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            repl.main(["--version"])
        self.assertEqual(out.getvalue().strip(), f"pytidal {pytidal.__version__}")
        self.assertIn("__VERSION__", (web.STATIC / "index.html").read_text(encoding="utf-8"))
        self.assertRegex(pytidal.__version__, r"^\d+\.\d+\.\d+$")

    def test_the_icon_files_exist_and_the_page_serves_its_icon(self):
        from pytidal import web

        root = Path(web.__file__).resolve().parent.parent
        self.assertEqual((web.STATIC / "icon.png").read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual((root / "assets" / "icon.ico").read_bytes()[:4], b"\x00\x00\x01\x00")
        self.assertTrue((root / "assets" / "icon.icns").read_bytes().startswith(b"icns"))
        self.assertIn('href="/icon.png"', (web.STATIC / "index.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
