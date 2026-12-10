"""pytidal as a desktop app: the browser view in a window of its own.

This is what the packaged ``pytidal.exe`` runs (see ``scripts/build_app.py``), and ``python -m pytidal.app`` runs it from
the sources. It needs the optional package ``pywebview``. Songs live in ``Documents/pytidal`` (set ``PYTIDAL_HOME`` to use
another folder); the examples are copied there the first time, and nothing there is ever overwritten.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path

from . import __version__

#: Where the files that come with the program are: next to the package in the sources, inside the bundle when packaged.
RESOURCES = Path(__file__).resolve().parent.parent
FIRST_SONG = "my song.py"


def home_folder() -> Path:
    """The folder that holds your songs.

    Returns
    -------
    pathlib.Path
        ``PYTIDAL_HOME`` if set, else ``pytidal`` inside your Documents folder.
    """
    given = os.environ.get("PYTIDAL_HOME")
    if given:
        return Path(given)
    documents = Path.home() / "Documents"
    if sys.platform == "win32":                       # Documents may live elsewhere (OneDrive, another drive)
        try:
            import ctypes

            buffer = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buffer) == 0 and buffer.value:
                documents = Path(buffer.value)
        except (OSError, AttributeError):
            pass
    return documents / "pytidal"


def prepare_home(home: Path, examples: Path | None = None) -> Path:
    """Make the song folder ready: create it, copy the examples in and give a new user a first song.

    Parameters
    ----------
    home : pathlib.Path
        The song folder.
    examples : pathlib.Path, optional
        Where the example songs come from (the ones shipped with the program by default).

    Returns
    -------
    pathlib.Path
        The same folder. Files that are already there are left exactly as they are.
    """
    from .web import Gui

    home.mkdir(parents=True, exist_ok=True)
    source = RESOURCES / "examples" if examples is None else examples
    if source.is_dir():
        target = home / "examples"
        target.mkdir(exist_ok=True)
        for song in sorted(source.glob("*.py")):
            if not (target / song.name).exists():
                shutil.copyfile(song, target / song.name)
    if not any(home.glob("*.py")):
        (home / FIRST_SONG).write_text(Gui.NEW_SONG, encoding="utf-8")
    return home


def read_settings(home: Path) -> dict:
    """What the app remembers between runs.

    Parameters
    ----------
    home : pathlib.Path
        The song folder.

    Returns
    -------
    dict
        The stored settings, empty if there are none or the file is damaged.
    """
    try:
        found = json.loads((home / "app.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def choose_song(home: Path, wanted: str | None = None) -> Path:
    """Which song to open at start.

    Parameters
    ----------
    home : pathlib.Path
        The song folder.
    wanted : str, optional
        A file given on the command line or dropped on the program; used if it exists.

    Returns
    -------
    pathlib.Path
        ``wanted``, else the song that was open last time, else the first song in the folder.
    """
    for candidate in (wanted, read_settings(home).get("last")):
        if candidate and Path(candidate).is_file() and Path(candidate).suffix == ".py":
            return Path(candidate).resolve()
    first = home / FIRST_SONG
    return first if first.is_file() else sorted(home.glob("*.py"))[0]


def make_session(song: Path):
    """Start the music engine and the local page for a song, ready and paused.

    Parameters
    ----------
    song : pathlib.Path
        The song file to load.

    Returns
    -------
    tuple
        ``(scheduler, gui, link)``; the link is the address the window shows.
    """
    from .repl import build_namespace, make_sink
    from .scheduler import Scheduler
    from .web import Gui

    try:
        sink = make_sink("audio")
    except SystemExit as err:                          # no sound device: open anyway, so the song can be edited and exported
        print(f"[pytidal] no sound output ({err}); the window works, but it will be silent")
        sink = make_sink("print")
    sched = Scheduler(sink, cps=0.5)
    ns = build_namespace(sched)
    sched.start()
    gui = Gui(sched, ns, str(song), port=8765, idle_pause=None)      # closing the window ends the program instead
    link = gui.start()
    result = gui.run_file()
    if not result["ok"]:
        print(f"[pytidal] {song.name}: {result['error']['message']} (line {result['error']['line']})")
    sched.rewind()
    sched.pause()
    return sched, gui, link


def close_session(sched, gui, home: Path) -> None:
    """Remember the open song, then stop the page, the clock and the sound.

    Parameters
    ----------
    sched : Scheduler
        The scheduler made by :func:`make_session`.
    gui : Gui
        The page made by :func:`make_session`.
    home : pathlib.Path
        The song folder, where the settings are kept.
    """
    try:
        (home / "app.json").write_text(json.dumps({"last": gui.path}), encoding="utf-8")
    except OSError:
        pass
    sched.hush()
    gui.stop()
    sched.stop()
    close = getattr(sched.sink, "close", None)
    if close:
        close()


def _window_data() -> str:
    """Where the window keeps the page's own settings (kept out of Documents, which may be synced to a cloud drive)."""
    return str(Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "pytidal" / "window")


def _log_to_file(home: Path) -> None:
    """A windowed program has no console: keep what would have been printed in ``pytidal.log``."""
    if sys.stdout is None or sys.stderr is None or getattr(sys, "frozen", False):
        log = open(home / "pytidal.log", "w", encoding="utf-8", buffering=1)      # noqa: SIM115 (open as long as we run)
        sys.stdout = sys.stderr = log


def _watch_unsaved(window, closed: threading.Event) -> None:
    """Ask before closing, but only while the editor has changes that are not saved."""
    while not closed.wait(0.5):
        try:
            window.confirm_close = bool(window.evaluate_js("window.pytidalUnsaved ? window.pytidalUnsaved() : false"))
        except Exception:                                  # noqa: BLE001 (the window is loading or going away)
            pass


def _extras() -> dict:
    """Whether the optional parts of a build work: writing Ogg files and listening to MIDI."""
    found = {}
    try:
        import soundfile

        found["ogg"] = "OGG" in soundfile.available_formats()
    except Exception as err:                               # noqa: BLE001
        found["ogg"] = repr(err)
    try:
        from .midi import input_names

        found["midi"] = input_names()
    except RuntimeError as err:                            # "no MIDI input devices" means the MIDI parts are there
        found["midi"] = str(err)
    return found


def _smoke_test(window, sched, report: str) -> None:
    """For checking a build: wait for the page, press play briefly, write what was seen to ``report`` and close."""
    found = {"loaded": False}
    try:
        for _ in range(60):
            if window.evaluate_js("!!(window.PYTIDAL_DEBUG && PYTIDAL_DEBUG.S.st && document.getElementById('filename').textContent)"):
                break
            time.sleep(0.5)
        found["loaded"] = True
        found["file"] = window.evaluate_js("document.getElementById('filename').textContent")
        found["code_chars"] = window.evaluate_js("document.querySelector('textarea').value.length")
        mixer = getattr(sched.sink, "mixer", None)
        if mixer is not None:
            mixer.master = 0.0                             # check that it plays without making a noise
        window.evaluate_js("document.getElementById('btn-play').click()")
        for _ in range(40):                                # a slow machine may take a while to start
            time.sleep(0.5)
            if sched.position() >= 1:
                break
        found["page_has_state"] = window.evaluate_js("!!PYTIDAL_DEBUG.S.st")
        found["position"] = float(sched.position())
        found["playing"] = not sched.paused
        found["sink"] = type(sched.sink).__name__
        found["version"] = window.evaluate_js("document.querySelector('.brand small').textContent")
        found["connection"] = window.evaluate_js("document.getElementById('conn').className")
        found.update(_extras())
    except Exception as err:                               # noqa: BLE001
        found["error"] = repr(err)
    Path(report).write_text(json.dumps(found), encoding="utf-8")
    window.confirm_close = False
    window.destroy()


def main(argv: list | None = None) -> int:
    """Run the desktop app until its window is closed.

    Parameters
    ----------
    argv : list of str, optional
        An optional song file to open; ``--smoke REPORT`` checks a build and closes by itself.

    Returns
    -------
    int
        The exit code.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    report = None
    if "--smoke" in args:
        at = args.index("--smoke")
        report = str(Path(args[at + 1]).resolve())
        del args[at:at + 2]
    wanted = str(Path(args[0]).resolve()) if args else None

    home = home_folder()
    home.mkdir(parents=True, exist_ok=True)
    _log_to_file(home)
    try:
        import webview
    except ImportError:
        print("pytidal: the app window needs pywebview (pip install pywebview); or use: python -m pytidal --gui")
        return 1
    prepare_home(home)
    song = choose_song(home, wanted)
    os.chdir(song.parent)                              # relative paths in a song (samples, soundfonts) start from it
    sched, gui, link = make_session(song)
    closed = threading.Event()
    try:
        window = webview.create_window(f"pytidal {__version__}", link, width=1400, height=900, min_size=(900, 600))
        window.events.closed += closed.set

        def after_start():
            if report:
                _smoke_test(window, sched, report)
            else:
                _watch_unsaved(window, closed)

        webview.start(after_start, private_mode=False, storage_path=_window_data(), localization={"global.quitConfirmation":
                                                 "The code has changes that are not saved. Close anyway?"})
    finally:
        closed.set()
        close_session(sched, gui, home)
    return 0


if __name__ == "__main__":
    sys.exit(main())
