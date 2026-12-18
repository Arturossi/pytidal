"""A browser front end: a code editor, a live piano roll and a player, served from your own computer.

.. code-block:: console

   python -m pytidal song.py --gui --sink audio        # prints a link, opens the browser

The page talks to a small web server that runs inside pytidal (standard library only). It listens on ``127.0.0.1``, so
only programs on this computer can reach it, and every request has to carry a random token that is part of the link
(the editor can run Python, so this matters). It shows what the :class:`~pytidal.scheduler.Scheduler` is doing and sends
your commands to it.

The main routes, all under ``/api`` and all needing the token:

* ``GET /events``: a live stream: position, levels, scope, what is sounding
* ``GET /state``, ``/symbols``: the transport and tracks; names and help for the editor
* ``GET /roll``: the notes between two cycles (``from``, ``to``)
* ``GET /file``, ``/songs``: the song file; the songs of its folder
* ``GET /export_info``, ``/export``: what can be exported; the progress of a job
* ``POST /run``, ``/lint``: run code; check code without running it
* ``POST /transport``: play, pause, stop, seek, toggle, hush, quiet
* ``POST /volume``: the master volume and the track faders
* ``POST /roll_edit``: plan the code change a piano roll edit stands for
* ``POST /open``, ``/save``: open a song of the folder; save the editor's text
* ``POST /export``: start an export
"""
from __future__ import annotations

import ast
import collections
import contextlib
import http.server
import io
import itertools
import json
import os
import re
import secrets
import socketserver
import sys
import threading
import time
import traceback
import urllib.parse
from fractions import Fraction
from pathlib import Path

import numpy as np

from . import __version__

from .controls import as_params, is_control_only
from .mini import mark_location

STATIC = Path(__file__).parent / "webui"
ROOT = Path(__file__).resolve().parent.parent
MAX_BODY = 2_000_000
MAX_NOTES = 6000


# ---- help: names, signatures and descriptions ---------------------------------------------------------------------
def guide_text() -> str:
    """The text of the user guide.

    Returns
    -------
    str
        ``docs/GUIDE.md``, or an empty string if the file is not found.
    """
    for path in (ROOT / "docs" / "GUIDE.md", Path(__file__).parent / "GUIDE.md"):
        if path.is_file():
            return path.read_text(encoding="utf-8")
    return ""


def guide_docs() -> dict:
    """Read the descriptions of controls and methods from the tables of the guide.

    Help in the editor comes from here, so it stays in step with the documentation.

    Returns
    -------
    dict
        ``{name: description}``. A table row that describes one name is its definition; rows that describe several names
        only fill the gaps.
    """
    docs: dict = {}
    shared: list = []                                       # rows that describe several names at once
    for line in guide_text().splitlines():
        if not line.startswith("| `"):
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        if len(cells) < 2:
            continue
        description = " ".join(cells[1:]).replace("\\|", "|")
        names = []
        for span in re.findall(r"`([^`]+)`", cells[0]):
            m = re.match(r"([A-Za-z_][\w]*)", span)
            if m:
                names.append(m.group(1))
        if len(names) == 1:
            docs.setdefault(names[0], description)          # a row about one thing is its definition
        else:
            shared.append((names, description))
    for names, description in shared:                       # rows about several things only fill the gaps
        for name in names:
            docs.setdefault(name, description)
    return docs


# controls the guide only describes together with their main control, in a sentence of their own here
EXTRA_DOCS = {
    "chorusrate": "speed of the chorus wobble in Hz (default 0.8); goes with chorus",
    "chorusdepth": "how far the chorus wobbles, 0..1 (default 0.5); goes with chorus",
    "fadefrom": "gain at the start of each note (what fade_in, fade_out and crossfade_loop write); the note ramps to fadeto",
    "fadeto": "gain at the end of each note, held after it; the note ramps there from fadefrom",
    "flangerdelay": "the flanger's base delay in milliseconds (default 2); goes with flanger",
    "flangerdepth": "how far the flanger sweeps, 0..1 (default 0.8); goes with flanger",
    "flangerfeedback": "the flanger's repeats, 0..0.95 (default 0.4); goes with flanger",
    "fmh": "FM harmonic ratio (default 1); goes with fm",
    "lpattack": "filter envelope attack in seconds (default 0.005); goes with lpenv",
    "lpdecay": "filter envelope decay in seconds (default 0.2); goes with lpenv",
    "lpsustain": "filter envelope sustain level (default 0); goes with lpenv",
    "lprelease": "filter envelope release in seconds (default 0.1); goes with lpenv",
    "lplfodepth": "depth of the cutoff LFO in octaves (default 1); goes with lplfo",
    "pandepth": "how far the auto-pan swings, 0..1 (default 0.5); goes with panlfo",
    "pdecay": "seconds for the pitch envelope to settle (default 0.12); goes with penv",
    "phasercenter": "centre frequency of the phaser sweep in Hz (default 1000); goes with phaser",
    "phaserdepth": "phaser strength, 0..1 (default 0.75); goes with phaser",
    "phasersweep": "width of the phaser sweep in Hz (default 1500); goes with phaser",
    "ringdepth": "how much ring modulation is mixed in, 0..1 (default 1); goes with ring",
    "tremolodepth": "tremolo depth, 0..1 (default 0.5); goes with tremolo",
    "vibratodepth": "vibrato depth in cents (default 30); goes with vibrato",
}


def _doc_for(name: str, docs: dict, fallback: str = "") -> str:
    from .controls import _ALIASES

    if name in docs:
        return docs[name]
    if name in EXTRA_DOCS:
        return EXTRA_DOCS[name]
    if name in _ALIASES and _ALIASES[name] != name:
        target = _doc_for(_ALIASES[name], docs)
        return f"another name for {_ALIASES[name]}" + (f": {target}" if target else "")
    return fallback


def _signature(obj, drop=("self", "_name")) -> str:
    import inspect

    try:
        params = [p for p in inspect.signature(obj).parameters.values() if p.name not in drop]
    except (TypeError, ValueError):
        return ""
    out = []
    for p in params:
        text = p.name
        if p.kind == p.VAR_POSITIONAL:
            text = "*" + text
        elif p.kind == p.VAR_KEYWORD:
            text = "**" + text
        if p.default is not p.empty:
            text += f"={p.default!r}"
        out.append(text)
    return "(" + ", ".join(out) + ")"


def _first_paragraph(obj) -> str:
    import inspect

    doc = inspect.getdoc(obj) or ""
    return doc.split("\n\n")[0].replace("\n", " ").strip()


def build_symbols(ns: dict) -> dict:
    """Everything the editor needs for completion and help.

    Parameters
    ----------
    ns : dict
        The namespace the song code runs in (see :func:`pytidal.repl.build_namespace`).

    Returns
    -------
    dict
        Plain JSON data: ``top`` (the names of the namespace with their signature and description), ``methods`` (the methods
        and controls of a pattern), ``sounds``, ``scales``, ``arp`` modes, ``kits``, ``vowels``, fade ``curves`` and the
        ``controls``.
    """
    from .audio import DRUM_ALIASES, DRUMS, INSTRUMENT_NAMES, WAVES
    from .controls import CONTROL_NAMES, SCALES, _ALIASES
    from .more import FADE_CURVES
    from .pattern import _ARP_MODES, RANDOM_ARP_MODES, Pattern
    from .samples import sample_names
    from .sf2 import GM_NAMES, KITS, PIECES

    docs = guide_docs()
    controls = set(CONTROL_NAMES) | set(_ALIASES)
    methods = []
    for name in sorted(n for n in dir(Pattern) if not n.startswith("_")):
        obj = getattr(Pattern, name)
        if not callable(obj):
            continue
        kind = "control" if name in controls else "method"
        doc = _doc_for(name, docs, _first_paragraph(obj))
        methods.append({"name": name, "kind": kind, "sig": _signature(obj), "doc": doc})
    top = []
    for name, obj in sorted(ns.items()):
        if name.startswith("_") or name == "scheduler":
            continue
        if isinstance(obj, type):
            kind = "class"
        elif callable(obj):
            kind = "function"
        else:
            kind = "pattern"
        doc = _first_paragraph(obj) if kind != "pattern" else ""
        top.append({"name": name, "kind": kind, "sig": _signature(obj) if kind != "pattern" else "",
                    "doc": _doc_for(name, docs, doc or ("a continuous pattern from 0 to 1" if kind == "pattern" else ""))})
    sounds = sorted(set(DRUMS) | set(DRUM_ALIASES) | set(WAVES) | set(INSTRUMENT_NAMES) | set(PIECES)
                    | {f"gm_{n}" for n in GM_NAMES} | {"gm_drums"} | set(sample_names()))
    return {"top": top, "methods": methods, "sounds": sounds, "scales": sorted(SCALES), "arp": sorted([*_ARP_MODES, *RANDOM_ARP_MODES]),
            "kits": sorted(set(KITS)), "vowels": ["a", "e", "i", "o", "u"], "curves": list(FADE_CURVES),
            "controls": sorted(controls)}


# ---- which part of the code is playing ------------------------------------------------------------------------------
def highlight_call_names() -> set:
    """The calls whose string arguments are patterns.

    Those strings are marked with where they sit in the text, so notes can be traced back to the characters that made them.

    Returns
    -------
    set of str
        The call names: controls, mini-notation functions, constructors and the tracks ``d1`` to ``d12``.
    """
    from .controls import CONTROL_NAMES, _ALIASES
    from .lint import MINI_ONLY, NOTE_FUNCTIONS, SOUND_FUNCTIONS

    return (set(CONTROL_NAMES) | set(_ALIASES) | MINI_ONLY | SOUND_FUNCTIONS | NOTE_FUNCTIONS | {"scale"}
            | {"mini", "stack", "cat", "seq", "sequence", "fastcat", "slowcat", "timecat", "randcat", "polymeter",
               "choose_cycles", "chooseCycles"}
            | {f"d{i}" for i in range(1, 13)})


NUMBER_CALLS = {"gain"}          # calls whose plain number argument the piano roll can rewrite (the note's volume)


class _Locate(ast.NodeTransformer):
    """Wraps the pattern strings of a piece of code in LocStr(text, id), so every note can be traced back to the
    characters that made it. register(line, column, function, text) hands out the ids (columns count characters,
    from 0; function is the name of the call the string is an argument of, such as "note" or "gain")."""

    def __init__(self, source: str, names: set, register):
        self.lines, self.names, self.register = source.split("\n"), names, register

    def visit_Call(self, node):
        self.generic_visit(node)
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
        if name in self.names:
            node.args = [self._wrap(a, name) for a in node.args]
        return node

    def _wrap(self, a, func=None):
        if isinstance(a, ast.Constant) and type(a.value) in (int, float) and func in NUMBER_CALLS and a.lineno == a.end_lineno:
            return self._wrap_number(a, func)
        if not (isinstance(a, ast.Constant) and isinstance(a.value, str)) or a.lineno != a.end_lineno:
            return a
        line = self.lines[a.lineno - 1]
        raw = line.encode("utf-8")
        seg = raw[a.col_offset:a.end_col_offset].decode("utf-8", "ignore")
        m = re.match(r"""([rRuU]?)(\'\'\'|\"\"\"|'|")""", seg)
        if not m or "\\" in seg:
            return a                                                    # escapes would make the offsets differ
        col = len(raw[:a.col_offset].decode("utf-8", "ignore")) + m.end()
        loc = self.register(a.lineno, col, func, a.value)
        call = ast.Call(func=ast.Name(id="__pt_loc", ctx=ast.Load()), args=[a, ast.Constant(loc)], keywords=[])
        return ast.copy_location(call, a)

    def _wrap_number(self, a, func):
        """A plain number such as the 0.8 of ``gain(0.8)``, marked the same way, so the roll can rewrite it."""
        raw = self.lines[a.lineno - 1].encode("utf-8")
        seg = raw[a.col_offset:a.end_col_offset].decode("utf-8", "ignore")
        if not re.fullmatch(r"\d+(\.\d*)?|\.\d+", seg):
            return a                                                    # 1e-3, 0x10, 1_000: not edited as text
        col = len(raw[:a.col_offset].decode("utf-8", "ignore"))
        loc = self.register(a.lineno, col, func, seg, True)
        call = ast.Call(func=ast.Name(id="__pt_loc", ctx=ast.Load()),
                        args=[a, ast.Constant(loc), ast.Constant(seg)], keywords=[])
        return ast.copy_location(call, a)


# ---- exporting from the page ------------------------------------------------------------------------------------
EXPORT_NAME = re.compile(r"[A-Za-z0-9_\- ]{1,60}")
AUDIO_FORMATS = ("wav", "ogg", "flac", "mp3")


def export_formats() -> dict:
    """Which audio formats can be written on this computer.

    Returns
    -------
    dict
        ``{"wav": True, "ogg": bool, "flac": bool, "mp3": bool}``: wav always, the others when the ``soundfile`` package or
        the ``ffmpeg`` program is available.
    """
    import importlib.util
    import shutil

    other = importlib.util.find_spec("soundfile") is not None or shutil.which("ffmpeg") is not None
    return {"wav": True, "ogg": other, "flac": other, "mp3": other}


# ---- the notes of the piano roll ----------------------------------------------------------------------------------
def roll_notes(patterns: dict, begin: float, end: float, max_notes: int = MAX_NOTES, describe=None) -> dict:
    """The notes of the piano roll.

    Parameters
    ----------
    patterns : dict
        ``{track name: pattern}``.
    begin, end : float
        The span of cycles.
    max_notes : int
        Stop after this many notes (a note is added to ``errors["_"]`` saying so).
    describe : callable, optional
        ``describe(context)`` returns a list of dicts saying where in the code each note was written, so the roll can edit it.

    Returns
    -------
    dict
        ``{"tracks": [names], "notes": [...], "errors": {...}}``. Each note is ``{"t": track index, "k": row key, "d": drum
        or unpitched, "a": start, "b": end, "l": label, "s": sound, "g": gain}`` plus ``"x"`` (the places in the code) when
        ``describe`` is given.
    """
    from .midi import drum_key, key_for
    from .pattern import reify
    from .samples import find as find_sample
    from .sf2 import PIECES
    from .viz import NOTE_NAMES

    drum_names = {v: k for k, v in PIECES.items()}
    unpitched: dict = {}                                       # sounds without a pitch get a row of their own
    names = sorted(patterns, key=lambda n: (len(n), n))
    notes, errors = [], {}
    for index, name in enumerate(names):
        try:
            events = reify(patterns[name]).query_arc(Fraction(begin).limit_denominator(1000),
                                                     Fraction(end).limit_denominator(1000))
        except Exception as err:                                  # noqa: BLE001 (a broken pattern must not break the view)
            errors[name] = f"{type(err).__name__}: {err}"
            continue
        for e in events:
            if e.whole is None or not e.has_onset():
                continue
            try:
                params = as_params(e.value)
                if is_control_only(params):                    # a MIDI message (nrpn), not a note
                    continue
                drum = drum_key(params)
                sound = str(params.get("s", ""))
                own = drum is None and (sound.lower() == "noise" or (
                    params.get("note") is None and find_sample(sound, params) is not None))
                key = drum if drum is not None else key_for(params)
            except Exception:                                      # noqa: BLE001
                continue
            if own:
                label = sound.lower()
                key = unpitched.setdefault(label, 1000 + len(unpitched))
            else:
                label = drum_names.get(key, f"k{key}") if drum is not None else f"{NOTE_NAMES[key % 12]}{key // 12 - 1}"
            item = {"t": index, "k": key, "d": drum is not None or own, "a": float(e.whole.begin),
                    "b": float(e.whole.end), "l": label, "s": sound, "g": round(float(params.get("gain", 1.0) or 0), 3)}
            if describe is not None and e.context:
                item["x"] = describe(e.context)
            notes.append(item)
            if len(notes) >= max_notes:
                errors["_"] = f"showing the first {max_notes} notes"
                return {"tracks": names, "notes": notes, "errors": errors}
    return {"tracks": names, "notes": notes, "errors": errors}


def pack_places(data: dict) -> dict:
    """Send each list of code places once: notes refer to it by number.

    The notes of a song share a handful of places (one per string of the code), so writing them out for every note made the
    piano roll's message several times bigger than it needed to be.

    Parameters
    ----------
    data : dict
        A result of :func:`roll_notes`, whose notes may carry ``"x"`` (their places).

    Returns
    -------
    dict
        The same data, with the distinct lists in ``"places"`` and each note's ``"x"`` replaced by ``"p"``, its index there.

    Examples
    --------
    >>> pack_places({"notes": [{"k": 1, "x": [{"i": 3}]}, {"k": 2, "x": [{"i": 3}]}, {"k": 3}]})
    {'notes': [{'k': 1, 'p': 0}, {'k': 2, 'p': 0}, {'k': 3}], 'places': [[{'i': 3}]]}
    """
    index: dict = {}
    places: list = []
    notes = []
    for note in data.get("notes", []):
        if "x" in note:
            note = dict(note)
            key = json.dumps(note.pop("x"), sort_keys=True)
            if key not in index:
                index[key] = len(places)
                places.append(json.loads(key))
            note["p"] = index[key]
        notes.append(note)
    return {**data, "notes": notes, "places": places}


# ---- the server ---------------------------------------------------------------------------------------------------
class Gui:
    """The browser front end for a running scheduler.

    Parameters
    ----------
    sched : Scheduler
        The scheduler to show and to command.
    ns : dict
        The namespace the song code runs in (``build_namespace(sched)``).
    path : str, optional
        The song file the editor opens and saves.
    port : int, default 8765
        The port to listen on; ``0`` picks a free one, and a busy port makes it try the next 20.
    token : str, optional
        The secret that must come with every request; random unless given.
    host : str, default "127.0.0.1"
        The address to listen on.

    Examples
    --------
    .. code-block:: python

       gui = Gui(scheduler, namespace, path="song.py", port=8765)
       print(gui.start())     # the link; gui.stop() closes it
    """

    def __init__(self, sched, ns: dict, path: str | None = None, port: int = 8765, token: str | None = None,
                 host: str = "127.0.0.1", idle_pause: float | None = 5.0):
        self.sched, self.ns = sched, ns
        self.idle_pause = idle_pause                        # seconds after the last browser window closes before pausing
        self.viewers = 0                                    # browser windows connected right now
        self._seen_viewer = False                           # a window has been open at some point
        self._left_at = None                                # when the last window went away
        self._viewer_lock = threading.Lock()
        self._watch_stop = threading.Event()
        self.path = os.fspath(path) if path else None
        self.token = token or secrets.token_urlsafe(12)
        self.host, self.port_wanted = host, port
        self.exec_lock = threading.Lock()
        self._symbols = None
        self._symbols_for = None
        self._httpd = None
        self._thread = None
        self._samples = np.zeros(0, dtype=np.float32)
        self._tap_lock = threading.Lock()
        self._peak = 0.0
        self.started = time.time()
        self.runs = 0                                       # how many times code has been run from the page
        self.startup = (None, "")                           # (run id, text) of the file run when the page opened
        self.volume = 1.0                                   # the volume knob and the faders, as set from the page
        self.track_volume: dict = {}
        self.recorder = None                                # (port, seconds) -> notes; midi.record_notes unless a test sets one
        self._record_lock = threading.Lock()
        self.mix_delay = 0.4                                # seconds after the last change before the settings are written
        self._mix_timer = None
        self._mix_lock = threading.Lock()
        self.quiet = False                                  # the Hush button is down: everything is silent, nothing is lost
        base = Path(self.path).resolve().parent if self.path else Path.cwd()
        self.export_dir = base / "exports"                  # every export goes into a folder of its own in here
        self._jobs: dict = {}
        self._job_counter = itertools.count(1)
        self._job_lock = threading.Lock()
        self._loc_ids = itertools.count(1)
        self.loc_table: dict = {}                           # string id -> (run, line, column of its first character)
        self.loc_info: dict = {}                            # string id -> {"func": the call it is an argument of, "text"}
        self._playing = collections.deque()                 # (start, end, context) of notes sent to the sink
        self._playing_lock = threading.Lock()
        self.highlight_latency = 0.12                       # seconds between a note being sent and being heard

    # ---- lifecycle ----
    @property
    def port(self) -> int:
        """The port the server listens on (the real one once started)."""
        return self._httpd.server_address[1] if self._httpd else self.port_wanted

    @property
    def url(self) -> str:
        """The link to open in the browser, with the secret token."""
        return f"http://{self.host}:{self.port}/?t={self.token}"

    def start(self) -> str:
        """Start the server in a background thread.

        Returns
        -------
        str
            The link to open.

        Raises
        ------
        OSError
            If no port from ``port`` to ``port + 19`` can be opened.
        """
        gui = self

        class Handler(_Handler):
            owner = gui

        class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = os.name != "nt"          # on Windows that would let two servers share one port

            def handle_error(self, request, client_address):      # a browser tab closing is not an error worth printing
                if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
                    return
                super().handle_error(request, client_address)

        last = None
        for port in ([self.port_wanted] if self.port_wanted == 0 else range(self.port_wanted, self.port_wanted + 20)):
            try:
                self._httpd = Server((self.host, port), Handler)
                break
            except OSError as err:
                last = err
        if self._httpd is None:
            raise OSError(f"could not open a port from {self.port_wanted} up: {last}")
        mixer = getattr(self.sched.sink, "mixer", None)
        if mixer is not None:
            mixer.taps.append(self._tap)
        self.sched.listeners.append(self._on_event)
        self.ns["__pt_loc"] = mark_location
        self.load_mix()
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="pytidal-gui", daemon=True)
        self._thread.start()
        self._watch_stop.clear()
        if self.idle_pause is not None:
            threading.Thread(target=self._watch_viewers, name="pytidal-gui-watch", daemon=True).start()
        return self.url

    def viewer_change(self, delta: int) -> None:
        """Note that a browser window connected (``+1``) or went away (``-1``).

        Parameters
        ----------
        delta : int
            ``1`` when a window opens its live connection, ``-1`` when it closes.
        """
        with self._viewer_lock:
            self.viewers = max(self.viewers + delta, 0)
            if delta > 0:
                self._seen_viewer, self._left_at = True, None
            elif self.viewers == 0:
                self._left_at = time.monotonic()

    def _watch_viewers(self) -> None:
        """Pause the song a few seconds after the last browser window has been closed.

        Closing the page does not stop the program, so without this the music would play on with nobody to stop it. Nothing
        happens until a window has been open at least once (a server started with ``--no-browser`` keeps playing).
        """
        while not self._watch_stop.wait(0.25):
            with self._viewer_lock:
                gone = (self.viewers == 0 and self._seen_viewer and self._left_at is not None
                        and time.monotonic() - self._left_at >= self.idle_pause)
                if gone:
                    self._left_at = None
            if gone and not self.sched.paused:
                self.sched.pause()
                print("[pytidal] the browser window was closed: paused (open the link again and press play to carry on)")

    def stop(self) -> None:
        """Stop the server and detach it from the scheduler and the mixer."""
        self._watch_stop.set()
        self.flush_mix()
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        mixer = getattr(self.sched.sink, "mixer", None)
        if mixer is not None and self._tap in mixer.taps:
            mixer.taps.remove(self._tap)
        if self._on_event in self.sched.listeners:
            self.sched.listeners.remove(self._on_event)

    # ---- what the page asks for ----
    def _tap(self, block: np.ndarray) -> None:
        mono = block.mean(axis=1) if block.ndim == 2 else block
        with self._tap_lock:
            self._samples = np.concatenate([self._samples, mono])[-8192:]
            self._peak = max(self._peak * 0.9, float(np.abs(block).max()))

    def _on_event(self, ev) -> None:
        """Called by the scheduler for every note sent: remember where in the text it came from, and until when."""
        if not ev.context:
            return
        with self._playing_lock:
            self._playing.append((ev.time, ev.time + max(ev.duration, 0.12), ev.context))
            if len(self._playing) > 4000:
                self._playing.popleft()

    def active_locations(self) -> list:
        """The characters of the code that are sounding now.

        Returns
        -------
        list of list
            ``[run, line, first column, end column]`` for each piece of text; empty while the song is paused.
        """
        if self.sched.paused:
            with self._playing_lock:
                self._playing.clear()
            return []
        now = time.perf_counter() - self.highlight_latency
        found, seen = [], set()
        with self._playing_lock:
            while self._playing and self._playing[0][1] < now - 2.0:
                self._playing.popleft()
            current = [c for t0, t1, c in self._playing if t0 <= now <= t1]
        for context in current:
            for loc, a, b in context:
                where = self.loc_table.get(loc)
                if where is None:
                    continue
                item = (where[0], where[1], where[2] + a, where[2] + b)
                if item not in seen:
                    seen.add(item)
                    found.append(list(item))
        return found[:300]

    def audio_view(self) -> dict:
        """A picture of the sound for the meters, scope and spectrum.

        Returns
        -------
        dict
            ``{"peak", "rms", "scope": [...], "spectrum": [...]}``: the level, a short stretch of waveform and 48 spectrum bars
            from 0 to 1 (all empty until some sound has been heard).
        """
        with self._tap_lock:
            samples = self._samples.copy()
            peak = self._peak
        if len(samples) < 1024:
            return {"peak": 0.0, "rms": 0.0, "scope": [], "spectrum": []}
        tail = samples[-1024:]
        spec = np.abs(np.fft.rfft(tail * np.hanning(len(tail))))[1:]
        edges = np.unique(np.geomspace(1, len(spec), 49).astype(int))
        bars = [float(spec[a:max(b, a + 1)].max()) for a, b in zip(edges[:-1], edges[1:])]
        bars = [round(min(max((20 * np.log10(max(v, 1e-9) / 64.0) + 60) / 60, 0.0), 1.0), 3) for v in bars]
        scope = tail[::8][:128]
        return {"peak": round(float(peak), 4), "rms": round(float(np.sqrt(np.mean(tail ** 2))), 4),
                "scope": [round(float(v), 4) for v in scope], "spectrum": bars}

    def state(self) -> dict:
        """The transport and the tracks, as the page needs them.

        Returns
        -------
        dict
            ``volume`` (master, track faders, whether a mixer exists), ``pos`` (the cycle), ``cps``, ``paused``, ``quiet``,
            ``length``, ``loop_start``, ``sections``, ``tracks`` (name, muted, soloed, audible), ``version``, ``looping``, ``now``,
            ``file`` and ``where``.
        """
        s = self.sched
        tracks = []
        for name in sorted(s.patterns, key=lambda n: (len(n), n)):
            tracks.append({"name": name, "muted": name in s.muted, "soloed": name in s.soloed,
                           "audible": s.audible(name)})
        secs = [[name, float(a), None if b is None else float(b)] for name, a, b in s._sections()]
        has_mixer = getattr(s.sink, "mixer", None) is not None
        return {"volume": {"master": self.volume, "tracks": dict(self.track_volume), "available": has_mixer},
                "pos": float(s.position()), "cps": s.clock.cps, "paused": s.paused, "quiet": self.quiet, "length": None if not s.length else float(s.length),
                "loop_start": None if not s.loop_start else float(s.loop_start), "sections": secs, "tracks": tracks,
                "version": s.version, "looping": s._loop is not None, "now": time.time(),
                "loop": None if s._loop is None else [float(s._loop[0]), float(s._loop[1])],
                "file": os.path.basename(self.path) if self.path else None, "where": s.where()}

    def symbols(self) -> dict:
        """Names and help for completion in the editor.

        Returns
        -------
        dict
            See :func:`build_symbols`; rebuilt only when you define new names or register samples.
        """
        from .samples import sample_names

        key = (len(self.ns), len(sample_names()))             # rebuilt when you define names or register samples
        if self._symbols is None or self._symbols_for != key:
            self._symbols = build_symbols(self.ns)
            self._symbols_for = key
        return self._symbols

    def lint(self, code: str) -> list:
        """Check code without running it.

        Parameters
        ----------
        code : str
            The text.

        Returns
        -------
        list of dict
            The problems found (see :func:`pytidal.lint.lint`); names the song has already defined count as known.
        """
        from .lint import lint, namespace_names

        return lint(code, namespace_names(), defined=set(self.ns))

    def run(self, code: str, mode: str = "all", first_line: int = 1) -> dict:
        """Run code in the song's namespace.

        Strings that make patterns are wrapped so that every note can be traced back to the characters that made it (the
        lit-up code and the piano roll editing use this).

        Parameters
        ----------
        code : str
            The code to run.
        mode : {'all', 'block'}, default 'all'
            ``"all"`` runs the whole file (the section names are cleared first); ``"block"`` runs part of it.
        first_line : int, default 1
            The line the code starts at in the editor, so errors and positions match the text.

        Returns
        -------
        dict
            ``{"ok": True, "output": text, "run_id": n}``; on an error ``ok`` is false and ``error`` holds ``message``, ``line``,
            ``col`` and ``trace``.
        """
        out = io.StringIO()
        filename = os.path.basename(self.path) if self.path else "<editor>"
        with self.exec_lock:
            if mode == "all":
                self.sched.clear_marks()                    # the file names its sections afresh every time it runs
            self.runs += 1
            run_id = self.runs
            try:
                source = "\n" * max(first_line - 1, 0) + code

                def register(line, col, func, text, num=False):
                    loc = next(self._loc_ids)
                    self.loc_table[loc] = (run_id, line, col)
                    self.loc_info[loc] = {"func": func, "text": text, "num": num}
                    if len(self.loc_table) > 30000:           # forget the oldest strings
                        for old in sorted(self.loc_table)[:10000]:
                            self.loc_table.pop(old, None)
                            self.loc_info.pop(old, None)
                    return loc

                tree = ast.parse(source, filename)
                tree = _Locate(source, highlight_call_names(), register).visit(tree)
                ast.fix_missing_locations(tree)
                compiled = compile(tree, filename, "exec")
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    exec(compiled, self.ns)
                    self._say_stand_ins()
                return {"ok": True, "output": out.getvalue(), "run_id": run_id}
            except SyntaxError as err:
                return {"ok": False, "output": out.getvalue(), "run_id": run_id,
                        "error": {"message": f"SyntaxError: {err.msg}", "line": err.lineno or first_line,
                                  "col": max((err.offset or 1) - 1, 0), "trace": ""}}
            except BaseException as err:                    # noqa: BLE001 (SystemExit from user code too)
                line = None
                for frame in traceback.extract_tb(err.__traceback__):
                    if frame.filename == filename:
                        line = frame.lineno
                text = "".join(traceback.format_exception_only(type(err), err)).strip()
                return {"ok": False, "output": out.getvalue(), "run_id": run_id,
                        "error": {"message": text, "line": line or first_line, "col": 0,
                                  "trace": "".join(traceback.format_exc(limit=-6))}}

    def _say_stand_ins(self) -> None:
        """Print which instruments of the running song need a soundfont, so the editor's console shows it."""
        from fractions import Fraction

        from .audio import INSTRUMENT_NAMES, get_soundfont
        from .pattern import reify

        try:
            if get_soundfont() is not None:
                return
            names = set()
            for pattern in list(self.sched.patterns.values()):
                for event in reify(pattern).query_arc(Fraction(0), Fraction(4)):
                    value = event.value
                    name = str(value.get("s", "")).lower() if isinstance(value, dict) else ""
                    if name.startswith("gm_") and name not in INSTRUMENT_NAMES:
                        names.add(name)
        except Exception:                                   # noqa: BLE001 (a hint must never stop a song)
            return
        if names:
            print(f"[pytidal] no soundfont loaded, so these play as a plain stand-in tone: {', '.join(sorted(names))}")

    def run_file(self) -> dict:
        """Run the song file the way the editor's Run all does.

        Returns
        -------
        dict
            The result of :meth:`run`; the text that ran is remembered so the page can map positions to it.
        """
        if not self.path:
            return {"ok": True, "output": ""}
        text = Path(self.path).read_text(encoding="utf-8")
        result = self.run(text, "all")
        self.startup = (result.get("run_id"), text)
        return result

    def set_volume(self, track, value: float) -> dict:
        """Set the master volume or one track's fader.

        The volume is for monitoring: it is not part of the song and is ignored when exporting.

        Parameters
        ----------
        track : str or None
            The track name, or ``None`` for the master volume.
        value : float
            From 0 to 2; 1 is as the song is written.

        Returns
        -------
        dict
            The new :meth:`state`.
        """
        value = min(max(float(value), 0.0), 2.0)
        mixer = getattr(self.sched.sink, "mixer", None)
        if track is None:
            self.volume = value
            if mixer is not None and not self.quiet:
                mixer.set_volume(value)
        else:
            self.track_volume[str(track)] = value
            if mixer is not None:
                mixer.set_track_volume(str(track), value)
        self._save_mix_soon()
        return self.state()

    # ---- the volume knob and faders are remembered next to the song ----
    def mix_path(self):
        """Where the volume settings of the current song are kept.

        Returns
        -------
        pathlib.Path or None
            ``<song>.mix.json`` next to the song file, or ``None`` when there is no song file.
        """
        return Path(self.path).with_suffix(".mix.json") if self.path else None

    def load_mix(self) -> None:
        """Take the volumes, the faders and the muted and soloed tracks from the song's ``.mix.json``.

        Without the file everything is back to the defaults (nothing muted, every volume 1). A missing, damaged or odd file
        is ignored; volumes are limited to 0 to 2.
        """
        master, tracks, muted, soloed = 1.0, {}, set(), set()
        path = self.mix_path()
        if path is not None and path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                master = min(max(float(data.get("master", 1.0)), 0.0), 2.0)
                tracks = {str(k): min(max(float(v), 0.0), 2.0) for k, v in dict(data.get("tracks") or {}).items()}
                muted = {str(n) for n in list(data.get("muted") or [])}
                soloed = {str(n) for n in list(data.get("soloed") or [])}
            except (OSError, ValueError, TypeError, AttributeError):
                master, tracks, muted, soloed = 1.0, {}, set(), set()
        self.volume, self.track_volume = master, tracks
        self.sched.muted, self.sched.soloed = muted, soloed                 # and which tracks were muted or soloed
        self.sched._silencing_changed()
        mixer = getattr(self.sched.sink, "mixer", None)
        if mixer is not None:
            for name in set(mixer.track_volume) | set(tracks):          # tracks of an earlier song go back to 1
                mixer.set_track_volume(name, tracks.get(name, 1.0))
            if not self.quiet:
                mixer.set_volume(master)

    def _save_mix_soon(self) -> None:
        """Write the settings shortly after the last change (a fader being dragged changes them many times a second)."""
        if self.mix_path() is None:
            return
        with self._mix_lock:
            if self._mix_timer is not None:
                self._mix_timer.cancel()
            self._mix_timer = threading.Timer(self.mix_delay, self.flush_mix)
            self._mix_timer.daemon = True
            self._mix_timer.start()

    def flush_mix(self) -> None:
        """Write the volume, fader, mute and solo settings now (the file is deleted when everything is back to the defaults)."""
        with self._mix_lock:
            if self._mix_timer is not None:
                self._mix_timer.cancel()
                self._mix_timer = None
        path = self.mix_path()
        if path is None:
            return
        tracks = {k: round(v, 3) for k, v in self.track_volume.items() if v != 1.0}
        muted, soloed = sorted(self.sched.muted), sorted(self.sched.soloed)
        try:
            if self.volume == 1.0 and not tracks and not muted and not soloed:
                path.unlink(missing_ok=True)
            else:
                data = {"master": round(self.volume, 3), "tracks": tracks}
                if muted:
                    data["muted"] = muted
                if soloed:
                    data["soloed"] = soloed
                path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass                                                         # an unwritable folder must not stop the music

    SINK_NAMES = {"LiveAudioSink": "the built-in synth (sounddevice)", "PulseSink": "the built-in synth (PulseAudio)",
                  "SuperDirtSink": "SuperDirt", "MidiSink": "a MIDI output"}

    def doctor(self) -> dict:
        """The ``--doctor`` report for the Setup tab, plus what this session is playing through.

        Returns
        -------
        dict
            ``{"rows": [...], "summary": [lines], "output": {"name", "status", "detail", "hint"}}``. The rows are those of
            :func:`pytidal.doctor.check_all` (the port row describes this page instead of testing the port it already holds);
            ``output`` says whether the notes are heard: a session started with ``--sink print`` only prints them.

        Examples
        --------
        >>> from pytidal import ListSink, Scheduler
        >>> from pytidal.repl import build_namespace
        >>> from pytidal.web import Gui
        >>> sched = Scheduler(ListSink())
        >>> report = Gui(sched, build_namespace(sched), port=0).doctor()
        >>> report["output"]["status"], report["rows"][0]["name"]
        ('warn', 'python')
        """
        from .doctor import OK, WARN, check_all, summary

        rows = check_all()
        for row in rows:
            if row["name"] == "browser port":
                row.update(status=OK, detail=f"this page is served on port {self.port}", hint="")
        kind = type(self.sched.sink).__name__
        if kind in self.SINK_NAMES:
            output = {"name": "this session", "status": OK, "detail": f"playing through {self.SINK_NAMES[kind]}", "hint": ""}
        else:
            output = {"name": "this session", "status": WARN,
                      "detail": "the notes are printed, not played" if kind == "PrintSink" else f"notes go to {kind}, not a speaker",
                      "hint": "start pytidal with --sink audio (the default for --gui) to hear them"}
        return {"rows": rows, "summary": summary(rows), "output": output}

    def record(self, body: dict) -> dict:
        """Listen to a MIDI keyboard for a few cycles and write what was played as a line of code.

        Blocks for as long as the take lasts (``cycles`` at the song's tempo); the page shows that it is recording meanwhile.

        Parameters
        ----------
        body : dict
            ``{"cycles": how many cycles to record (1 to 8, default 2), "steps": grid steps per cycle (4 to 32, default 16),
            "port": part of the name of the MIDI input (optional)}``; with ``{"check": true}`` it only checks that a keyboard is
            there and returns ``{"ok": True, "inputs": [names]}``.

        Returns
        -------
        dict
            What :func:`pytidal.midi.notes_to_mini` returns (``code``, ``mini``, ``notes``, ``steps``) plus ``seconds``, how long
            the take was.

        Raises
        ------
        ValueError
            If a recording is already running, ``mido`` is missing or there is no MIDI input.

        Examples
        --------
        >>> from pytidal import ListSink, Scheduler
        >>> from pytidal.repl import build_namespace
        >>> from pytidal.web import Gui
        >>> sched = Scheduler(ListSink(), cps=1.0)
        >>> gui = Gui(sched, build_namespace(sched), port=0)
        >>> gui.recorder = lambda port, seconds: [(0.0, 0.2, 60, 90), (0.5, 0.2, 64, 90)]      # a keyboard that plays two notes
        >>> gui.record({"cycles": 1, "steps": 4})["code"]
        'note("c4 ~ e4 ~")'
        """
        from .midi import input_names, notes_to_mini, record_notes

        if body.get("check"):                                    # only ask whether there is a keyboard (before a count-in)
            if self.recorder is None:
                try:
                    return {"ok": True, "inputs": input_names()}
                except RuntimeError as err:
                    raise ValueError(str(err)) from err
            return {"ok": True, "inputs": ["test keyboard"]}
        cycles = min(max(float(body.get("cycles", 2)), 1.0), 8.0)
        steps = min(max(int(body.get("steps", 16)), 4), 32)
        cps = self.sched.clock.cps
        seconds = cycles / cps
        if not self._record_lock.acquire(blocking=False):
            raise ValueError("a recording is already running")
        try:
            try:
                notes = (self.recorder or record_notes)(port=body.get("port") or None, seconds=seconds)
            except RuntimeError as err:                        # no mido, or no keyboard: say so, it is not a crash
                raise ValueError(str(err)) from err
        finally:
            self._record_lock.release()
        result = notes_to_mini(notes, cycles=cycles, cps=cps, steps=steps)
        result["seconds"] = round(seconds, 2)
        return result

    def preview_mini(self, text: str, cycles: int = 1) -> dict:
        """What a mini-notation string plays, for the strip under the editor while you type it.

        The string is only parsed, never run, so this is safe to call for every pause in typing.

        Parameters
        ----------
        text : str
            The notation, for example ``"bd*2 [~ sn]"`` (at most 400 characters).
        cycles : int, default 1
            How many cycles to show, from 1 to 8 (a pattern with ``<a b>`` needs more than one to show the alternation).

        Returns
        -------
        dict
            ``{"cycles": n, "events": [{"a": start, "b": end, "v": label, "l": lane}, ...], "lanes": count}`` where times are
            in cycles and events that overlap (a chord) get different lanes; or ``{"error": message}`` when the text is not
            valid notation.

        Examples
        --------
        >>> from pytidal import ListSink, Scheduler
        >>> from pytidal.repl import build_namespace
        >>> from pytidal.web import Gui
        >>> sched = Scheduler(ListSink())
        >>> gui = Gui(sched, build_namespace(sched), port=0)
        >>> [(e["a"], e["b"], e["v"]) for e in gui.preview_mini("bd [~ sn]")["events"]]
        [(0.0, 0.5, 'bd'), (0.75, 1.0, 'sn')]
        >>> gui.preview_mini("bd [sn")["error"].startswith("MiniError")
        True
        """
        from .mini import MiniError, mini

        text = str(text)
        if len(text) > 400:
            return {"error": "the string is too long to preview"}
        cycles = min(max(int(cycles), 1), 8)
        try:
            events = mini(text).query_arc(Fraction(0), Fraction(cycles))
        except MiniError as err:
            return {"error": f"MiniError: {err}"}
        except Exception as err:                                      # noqa: BLE001 (a preview must never raise)
            return {"error": f"{type(err).__name__}: {err}"}
        shown, lane_ends = [], []
        for e in sorted((e for e in events if e.whole is not None and e.has_onset()), key=lambda e: (e.whole.begin, e.whole.end)):
            value = e.value
            label = str(value.get("s", value.get("note", ""))) if isinstance(value, dict) else str(value)
            a, b = float(e.whole.begin), float(e.whole.end)
            lane = next((i for i, end in enumerate(lane_ends) if end <= a + 1e-9), len(lane_ends))
            if lane == len(lane_ends):
                lane_ends.append(b)
            else:
                lane_ends[lane] = b
            shown.append({"a": a, "b": b, "v": label[:24], "l": min(lane, 5)})
            if len(shown) >= 300:
                break
        return {"cycles": cycles, "events": shown, "lanes": min(len(lane_ends), 6)}

    AUDITION_SOUND = re.compile(r"[A-Za-z0-9_:.\-]{1,40}")

    def audition(self, body: dict) -> dict:
        """Play one note now, outside the song: to hear a note of the piano roll while you select or move it.

        Parameters
        ----------
        body : dict
            ``{"s": sound name, "note": MIDI key (omit for drums and unpitched sounds), "gain": volume, "duration": seconds}``.
            The sound is a name such as ``"bd"``, ``"sine"`` or ``"gm_piano"``; ``gain`` is limited to 0 to 2 and the duration
            to 0.05 to 2 seconds (0.3 if omitted).

        Returns
        -------
        dict
            ``{"ok": True, "played": {...}}`` with the controls that were sent to the sink.

        Raises
        ------
        ValueError
            If the sound name is missing or has odd characters, or the key is not 0 to 127.

        Examples
        --------
        >>> from pytidal import ListSink, Scheduler
        >>> from pytidal.repl import build_namespace
        >>> from pytidal.web import Gui
        >>> sink = ListSink()
        >>> sched = Scheduler(sink)
        >>> gui = Gui(sched, build_namespace(sched), port=0)
        >>> gui.audition({"s": "sine", "note": 60, "gain": 0.8})["played"]
        {'s': 'sine', 'gain': 0.8, 'note': 60}
        >>> (sink.events[0].channel, sink.events[0].value["note"])
        ('audition', 60)
        """
        sound = str(body.get("s") or "")
        if not self.AUDITION_SOUND.fullmatch(sound):
            raise ValueError("give the name of a sound to play")
        params = {"s": sound, "gain": min(max(float(body.get("gain", 1.0)), 0.0), 2.0)}
        if body.get("note") is not None:
            key = int(body["note"])
            if not 0 <= key <= 127:
                raise ValueError("a note is a MIDI key from 0 to 127")
            params["note"] = key
        duration = min(max(float(body.get("duration", 0.3)), 0.05), 2.0)
        from .scheduler import SchedEvent

        s = self.sched
        s.sink.handle(SchedEvent(time.perf_counter() + 0.02, 0.0, duration, s.clock.cps, params, "audition"))
        return {"ok": True, "played": params}

    def levels(self) -> dict:
        """How loud each track is now (see :meth:`pytidal.audio.Mixer.levels`).

        Returns
        -------
        dict
            ``{track: loudness}``; empty when the sink has no mixer.
        """
        mixer = getattr(self.sched.sink, "mixer", None)
        return mixer.levels() if mixer is not None else {}

    # ---- the piano roll, and editing the code from it ----
    def describe_context(self, context) -> list:
        """Say where in the code a note came from.

        Parameters
        ----------
        context : tuple
            An event's ``context`` (see :attr:`~pytidal.pattern.Event.context`).

        Returns
        -------
        list of dict
            For each place: ``i`` (string id), ``f`` (the call it is an argument of), ``a`` and ``b`` (the atom inside the string),
            ``t`` (its text), and ``r``, ``l``, ``c`` (the run, line and column where the string begins). An entry with ``i``
            0 means the rhythm is not written as text.
        """
        out = []
        for loc, a, b in context[:8]:
            if loc == 0:                                    # the rhythm is not written as text (see UNTRACED)
                out.append({"i": 0, "f": "", "a": 0, "b": 0, "t": "", "r": 0, "l": 0, "c": 0})
                continue
            info, where = self.loc_info.get(loc), self.loc_table.get(loc)
            if info is None or where is None:
                continue
            item = {"i": loc, "f": info["func"], "a": a, "b": b, "t": info["text"][a:b],
                    "r": where[0], "l": where[1], "c": where[2]}
            if info.get("num"):
                item["n"] = 1                               # a plain number (the 0.8 of gain(0.8)): never a rhythm
            out.append(item)
        return out

    def roll(self, begin: float, end: float) -> dict:
        """The notes between two cycles, with where each came from in the code.

        Parameters
        ----------
        begin, end : float
            The span in cycles (at most 256 cycles are returned).

        Returns
        -------
        dict
            See :func:`roll_notes`.
        """
        with self.sched._lock:
            patterns = dict(self.sched.patterns)
        return roll_notes(patterns, begin, min(end, begin + 256), describe=self.describe_context)

    def _string_events(self, track: str, loc: int, span=(0, 32)) -> list:
        """[(atom offset, start, end)] of the notes of a track that its structure string `loc` makes."""
        from .pattern import reify

        out = []
        for e in reify(self.sched.patterns[track]).query_arc(Fraction(span[0]), Fraction(span[1])):
            if e.whole is not None and e.has_onset() and e.context and e.context[0][0] == loc:
                out.append((e.context[0][1], float(e.whole.begin), float(e.whole.end)))
        return out

    def plan_edit(self, body: dict) -> dict:
        """Work out what to change in the code for an edit made on the piano roll.

        Nothing is run or changed here: the page applies the edits to the editor and runs the block again.

        Parameters
        ----------
        body : dict
            ``{"track": name, "note": a note of the roll (with its "x"), "actions": [...]}``; with ``"notes": [...]`` instead of
            ``"note"`` the same pitch, gain or delete actions apply to several notes. An action is
            ``{"action": "pitch", "delta": semitones}``, ``{"action": "delete"}``, ``{"action": "move", "steps": n}``,
            ``{"action": "gain", "value": volume}`` or ``{"action": "gain", "delta": change}`` (rewrite the number of the note's
            ``gain(...)``; ``delta`` adds to the note's own gain, which the note carries as ``"g"``) or
            ``{"action": "insert", "time": cycle, "key": row, "label": drum name, "drum": bool}``.

        Returns
        -------
        dict
            ``{"ok": True, "edits": [{"run", "line", "col", "old", "new", "func"}], "message": text}``: each edit replaces the
            text of one string of the code (``old``) by a new one.

        Raises
        ------
        EditError
            If the edit cannot be made safely (the rhythm is not plain text, the steps cannot be told apart, the step is taken, ...);
            the message says what to do by hand.
        """
        from .rolledit import (EditError, flat_tokens, format_gain, infer_grid, replace_range, shift_atom, shift_degree,
                               swap_tokens, token_index)

        track = str(body.get("track", ""))
        if track not in self.sched.patterns:
            raise EditError(f"there is no track {track!r} any more")
        notes = [n for n in (body.get("notes") or [body.get("note") or {}])]
        actions = body.get("actions") or []
        if not actions:
            raise EditError("no edit was asked for")
        multi = len(notes) > 1
        if multi and any(a.get("action") not in ("pitch", "delete", "gain") for a in actions):
            raise EditError("several notes can be moved up or down, given a volume or deleted together; moving steps and "
                            "adding notes work on one note at a time")
        here: dict = {}                                  # the places of the note being edited: entries, untraced

        def use(note):
            raw = note.get("x") or []
            here["untraced"] = bool(raw) and (raw[0].get("i") == 0 or bool(raw[0].get("n")))   # the rhythm is not text
            here["entries"] = [e for e in raw if e.get("i") in self.loc_info]
            return note

        original = {loc: self.loc_info[loc]["text"]
                    for n in notes for loc in {e["i"] for e in (n.get("x") or []) if e.get("i") in self.loc_info}}
        working = dict(original)
        notes_done = []

        def entry(*funcs):
            return next((e for e in here["entries"] if e["f"] in funcs and not e.get("n")), None)

        def structure():
            entries, untraced = here["entries"], here["untraced"]
            if untraced:
                raise EditError("the rhythm of this note is not written as text in the code (it comes from a variable or a "
                                "signal), so it cannot be changed here")
            if not entries:
                raise EditError("this note is not written in the code the page ran (a signal, a loaded file or an old run), "
                                "so it cannot be edited here")
            return next(e for e in entries if not e.get("n"))

        def grid_of(loc):
            tokens = flat_tokens(original.get(loc) or self.loc_info[loc]["text"])
            if tokens is None:
                raise EditError("this note comes from a sequence with brackets, * / < > or similar: moving steps there is "
                                "left to the code. (Pitch and delete still work.)")
            grid = infer_grid(self._string_events(track, loc), tokens)
            if grid is None:
                raise EditError("the steps of this pattern cannot be told apart on the roll (it is changed by every, rev, "
                                "off or the like, or the same text is used in several places); edit the sequence in the code")
            return tokens, grid

        def position(note):
            """Where in the code the first action of this note lands: notes are edited from the start of a string to
            its end (each edit moves what comes after it), and two notes that are the same characters count once."""
            use(note)
            kind = actions[0].get("action")
            try:
                if kind == "pitch":
                    e = entry("note") or entry("n")
                elif kind == "gain":
                    e = next((x for x in reversed(here["entries"]) if x["f"] == "gain"), None)
                else:
                    e = structure()
            except EditError:
                e = None
            return (e["i"], e["a"]) if e else None

        if multi:
            seen, ordered, failing = set(), [], []
            for n in notes:
                key = position(n)
                if key is None:
                    failing.append(n)                    # it will raise the right message when it is processed
                elif key not in seen:
                    seen.add(key)
                    ordered.append((key, n))
            notes = failing[:1] or [n for _, n in sorted(ordered, key=lambda kn: kn[0])]
        pairs = [(n, a) for n in notes for a in actions]
        try:
            for note, act in pairs:
                use(note)
                entries = here["entries"]
                kind = act.get("action")
                if kind == "pitch":
                    delta = int(act.get("delta", 0))
                    if delta == 0:
                        continue
                    e = entry("note") or entry("n")
                    if e is None:
                        raise EditError("this note's pitch is not written with note(...) or n(...) in the code, so it cannot "
                                        "be changed here")
                    text = working[e["i"]]
                    atom = original[e["i"]][e["a"]:e["b"]]
                    if e["f"] == "note":
                        new = shift_atom(atom, delta)
                    else:
                        scale = entry("scale")
                        if scale is None:
                            raise EditError("n(...) numbers are scale degrees: put .scale(\"C:minor\") after it, or change "
                                            "the number in the code")
                        new = shift_degree(atom, delta, float(note["k"]), scale["t"])
                    start = e["a"] + (len(working[e["i"]]) - len(original[e["i"]]))      # earlier edits of this string shift it
                    working[e["i"]] = replace_range(text, start, start + len(atom), new)
                    notes_done.append(f"{atom} to {new}")
                elif kind == "delete":
                    e = structure()
                    atom = original[e["i"]][e["a"]:e["b"]]
                    start = e["a"] + (len(working[e["i"]]) - len(original[e["i"]]))
                    working[e["i"]] = replace_range(working[e["i"]], start, start + len(atom), "~")
                    notes_done.append(f"{atom} deleted")
                elif kind == "move":
                    steps = int(act.get("steps", 0))
                    if steps == 0:
                        continue
                    e = structure()
                    tokens, grid = grid_of(e["i"])
                    i = token_index(tokens, e["a"])
                    j = (i + steps) % len(tokens)
                    working[e["i"]] = swap_tokens(working[e["i"]], i, j)
                    notes_done.append(f"moved {tokens[i][2]} by {steps} step{'s' if abs(steps) != 1 else ''}")
                elif kind == "gain":
                    e = next((x for x in reversed(entries) if x["f"] == "gain"), None)     # the last gain wins in the note
                    if e is None:
                        raise EditError("this note's volume is not written with gain(...) in the code: add .gain(1) to "
                                        "the pattern first, then drag its top edge")
                    atom = original[e["i"]][e["a"]:e["b"]]
                    try:
                        float(atom)
                    except ValueError:
                        raise EditError(f"{atom!r} is not a plain number, so the volume cannot be changed here") from None
                    if "delta" in act:                                             # several notes: each moves by the same amount
                        new = format_gain(float(note.get("g", 1.0)) + float(act["delta"]))
                    else:
                        new = format_gain(float(act.get("value", 1.0)))
                    start = e["a"] + (len(working[e["i"]]) - len(original[e["i"]]))
                    working[e["i"]] = replace_range(working[e["i"]], start, start + len(atom), new)
                    notes_done.append(f"volume {atom} to {new}")
                elif kind == "insert":
                    notes_done.append(self._plan_insert(track, act, original, working, grid_of_events=self._string_events))
                else:
                    raise EditError(f"unknown edit {kind!r}")
        except (KeyError, TypeError, IndexError) as err:
            raise EditError(f"this note cannot be edited ({type(err).__name__}: {err})") from err
        edits = []
        for loc, new in working.items():
            if new != self.loc_info[loc]["text"]:
                run_id, line, col = self.loc_table[loc]
                edits.append({"run": run_id, "line": line, "col": col, "old": self.loc_info[loc]["text"], "new": new,
                              "func": self.loc_info[loc]["func"]})
        message = f"{len(notes_done)} notes changed" if multi and notes_done else ", ".join(notes_done)
        return {"ok": True, "edits": edits, "message": message or "nothing to change"}

    def _plan_insert(self, track: str, act: dict, original: dict, working: dict, grid_of_events) -> str:
        """Put a note into a rest of the plain sequence this track is written with."""
        from .pattern import reify
        from .rolledit import EditError, degree_for_key, flat_tokens, infer_grid, key_name, replace_range, step_at

        drum = bool(act.get("drum"))
        found: dict = {}
        for e in reify(self.sched.patterns[track]).query_arc(Fraction(0), Fraction(32)):
            if e.whole is not None and e.has_onset() and e.context:
                found.setdefault(e.context[0][0], e)
        choice = None
        for loc in sorted(found):
            info = self.loc_info.get(loc)
            if info is None or info.get("num"):
                continue
            tokens = flat_tokens(info["text"])
            if tokens is None:
                continue
            grid = infer_grid(grid_of_events(track, loc), tokens)
            if grid is None:
                continue
            if (drum and info["func"] == "s") or (not drum and info["func"] in ("note", "n")):
                choice = (loc, info, tokens, grid, found[loc])
                break
        if choice is None:
            raise EditError("this track has no plain sequence like \"c3 e3 ~ g3\" to put the note into: write the note in "
                            "the code, or add a rest (~) where it should go")
        loc, info, tokens, grid, sample = choice
        j = step_at(grid, float(act["time"]))
        start, end, token = tokens[j]
        if token != "~":
            raise EditError("that step already has a note: delete it first, or pick an empty step")
        key = int(act["key"])
        if info["func"] == "note":
            new = key_name(key)
        elif info["func"] == "n":
            scale = next((c for c in self.describe_context(sample.context) if c["f"] == "scale"), None)
            new = degree_for_key(float(key), scale["t"]) if scale else str(key)
        else:
            new = str(act.get("label") or "")
            if not re.fullmatch(r"[A-Za-z0-9_]+", new):
                raise EditError("pick a row with a drum or a sound name to put the note in")
        original.setdefault(loc, info["text"])
        working.setdefault(loc, info["text"])
        working[loc] = replace_range(working[loc], start, end, new)
        return f"added {new}"

    # ---- export ----
    def export_info(self) -> dict:
        """What the export form needs to know.

        Returns
        -------
        dict
            The tracks, the song ``length``, the ``sections``, the stretch being looped (``loop``, ``[start, end]`` or ``None``),
            the available ``formats``, the output ``folder``, ``cps``, a suggested ``name`` and whether an export is ``busy``.
        """
        s = self.sched
        return {"loop": None if s._loop is None else [float(s._loop[0]), float(s._loop[1])],
                "tracks": sorted(s.patterns, key=lambda n: (len(n), n)), "length": None if not s.length else float(s.length),
                "sections": [[n, float(a), None if b is None else float(b)] for n, a, b in s._sections()],
                "formats": export_formats(), "folder": str(self.export_dir), "cps": s.clock.cps,
                "name": Path(self.path).stem if self.path else "song",
                "busy": any(j["state"] == "running" for j in self._jobs.values())}

    def start_export(self, options: dict) -> str:
        """Check an export request and start rendering in the background.

        Parameters
        ----------
        options : dict
            ``name``, ``tracks``, ``length`` (``{"kind": "song" | "section" | "loop" | "cycles", ...}``; ``loop`` is the
            stretch set on the timeline), ``mix``, ``mix_format``,
            ``stems``, ``stems_format``, ``midi``, ``roll`` (``"png"`` or ``"txt"``), ``waveform``, ``spectrogram``, ``loop``,
            ``check_loop``, ``loop_tags``, ``float``, ``quality`` and ``samplerate``; see :func:`pytidal.export.export_song`.

        Returns
        -------
        str
            The id of the job; poll :meth:`export_status` with it.

        Raises
        ------
        ValueError
            If the request is not valid (bad name, unknown track or format, nothing chosen, unknown length).
        RuntimeError
            If an export is already running.
        """
        from .export import section_span

        s = self.sched
        name = str(options.get("name") or "song").strip()
        if not EXPORT_NAME.fullmatch(name):
            raise ValueError("the name may use letters, digits, spaces, - and _ (up to 60 characters)")
        with s._lock:
            available = dict(s.patterns)
        wanted = options.get("tracks")
        wanted = list(available) if wanted is None else [str(t) for t in wanted]
        unknown = [t for t in wanted if t not in available]
        if unknown:
            raise ValueError(f"no such track: {', '.join(unknown)}")
        if not wanted:
            raise ValueError("choose at least one track")
        patterns = {t: available[t] for t in sorted(wanted, key=lambda n: (len(n), n))}
        length = options.get("length") or {"kind": "song"}
        kind = length.get("kind", "song")
        begin, cycles, label = Fraction(0), None, None
        if kind == "song":
            if not s.length:
                raise ValueError("the length of the song is unknown (build it with arrange(...)); give a number of cycles")
            cycles = s.length
        elif kind == "section":
            label = str(length.get("section", ""))
            begin, cycles = section_span(s._sections(), label, None, list(s.marks))
        elif kind == "loop":
            if s._loop is None:
                raise ValueError("there is no looped stretch: Shift+drag on the timeline to choose one")
            begin, cycles, label = s._loop[0], s._loop[1] - s._loop[0], "the loop"
        elif kind == "cycles":
            cycles = Fraction(float(length.get("cycles", 0))).limit_denominator(1000)
            if not 0 < cycles <= 1024:
                raise ValueError("the number of cycles must be more than 0 and at most 1024")
        else:
            raise ValueError(f"unknown length {kind!r}")
        fmt = str(options.get("mix_format", "wav"))
        stems_fmt = str(options.get("stems_format", "wav"))
        for f in (fmt, stems_fmt):
            if f not in AUDIO_FORMATS:
                raise ValueError(f"unknown format {f!r}; use wav, ogg, flac or mp3")
        roll = options.get("roll") or None
        if roll not in (None, "png", "txt"):
            raise ValueError("the piano roll is png or txt")
        base = self.export_dir / name
        kw = dict(cycles=cycles, begin=begin, section_label=label or None, loop=bool(options.get("loop")),
                  check_loop=bool(options.get("check_loop")), loop_tags=options.get("loop_tags", True) is not False,
                  float32=bool(options.get("float")), quality=float(options.get("quality", 6)),
                  samplerate=int(options.get("samplerate", 44100)), stems_format=stems_fmt)
        if options.get("mix"):
            kw["mix"] = str(base / f"{name}.{fmt}")
        if options.get("stems"):
            kw["stems"] = str(base / "stems")
        if options.get("midi"):
            kw["midi"] = str(base / f"{name}.mid")
        if roll:
            kw["roll"] = str(base / f"{name}_roll.{roll}")
        if options.get("waveform"):
            kw["waveform"] = str(base / f"{name}_waveform.png")
        if options.get("spectrogram"):
            kw["spectrogram"] = str(base / f"{name}_spectrogram.png")
        if not any(kw.get(k) for k in ("mix", "stems", "midi", "roll", "waveform", "spectrogram")):
            raise ValueError("nothing to export: choose at least one output")
        if kw["check_loop"] and not kw["loop"]:
            raise ValueError("checking the loop seam needs loop to be on")
        with self._job_lock:
            if any(j["state"] == "running" for j in self._jobs.values()):
                raise RuntimeError("an export is already running: wait for it to finish")
            job_id = str(next(self._job_counter))
            job = {"id": job_id, "state": "running", "progress": 0.0, "text": "starting", "log": [], "files": [],
                   "folder": str(base), "error": None, "started": time.time(), "name": name}
            self._jobs[job_id] = job
        threading.Thread(target=self._run_export, args=(job, patterns, s.clock.cps, kw, base), daemon=True,
                         name=f"pytidal-export-{job_id}").start()
        return job_id

    def _run_export(self, job: dict, patterns: dict, cps: float, kw: dict, base: Path) -> None:
        from .export import ExportError, export_song

        def progress(fraction, text):
            job["progress"], job["text"] = round(fraction, 3), text

        try:
            base.mkdir(parents=True, exist_ok=True)
            files = export_song(patterns, cps, log=lambda line: job["log"].append(line), progress=progress, **kw)
            job["files"] = [{"path": os.path.relpath(f, base).replace(os.sep, "/"), "size": os.path.getsize(f)} for f in files]
            job["state"], job["progress"], job["text"] = "done", 1.0, "finished"
        except ExportError as err:
            job["state"], job["error"] = "error", str(err)
        except Exception as err:                        # noqa: BLE001 (the page should hear about it, not the thread die)
            job["state"], job["error"] = "error", f"{type(err).__name__}: {err}"
        job["finished"] = time.time()

    def export_status(self, job_id: str) -> dict:
        """How an export is going.

        Parameters
        ----------
        job_id : str
            The id from :meth:`start_export`.

        Returns
        -------
        dict
            ``id``, ``state`` (``running``, ``done`` or ``error``), ``progress`` (0 to 1), ``text``, ``log``, ``files`` (path and size),
            ``folder``, ``error``, ``name`` and the start and finish times.

        Raises
        ------
        KeyError
            If there is no such job.
        """
        job = self._jobs.get(str(job_id))
        if job is None:
            raise KeyError(f"no such export: {job_id}")
        return dict(job, log=list(job["log"]), files=list(job["files"]))

    def export_file(self, job_id: str, relative: str) -> Path:
        """The path of a file an export wrote.

        Parameters
        ----------
        job_id : str
            The id of the job.
        relative : str
            The file's path relative to the export folder, as listed by :meth:`export_status`.

        Returns
        -------
        pathlib.Path
            The file on disk. Only files the job listed can be fetched.

        Raises
        ------
        FileNotFoundError
            If the job or the file is unknown.
        """
        job = self._jobs.get(str(job_id))
        if job is None or relative not in {f["path"] for f in job["files"]}:
            raise FileNotFoundError(relative)
        return Path(job["folder"]) / relative

    def transport(self, action: str, cycle=None, end=None) -> dict:
        """Control the player.

        Parameters
        ----------
        action : {'play', 'pause', 'toggle', 'stop', 'seek', 'loop', 'unloop', 'hush', 'quiet'}
            ``play`` and ``pause`` as they say, ``toggle`` switches between them, ``stop`` goes back to the start and holds,
            ``seek`` jumps to ``cycle``, ``loop`` repeats the stretch from ``cycle`` to ``end`` and ``unloop`` stops repeating,
            ``hush`` removes every track, and ``quiet`` is the Hush button: it silences everything at once and a second call
            brings the sound back (nothing is removed).
        cycle : float, optional
            The cycle for ``seek``, or where the loop starts.
        end : float, optional
            Where the loop ends, for ``loop``.

        Returns
        -------
        dict
            The new :meth:`state`.

        Raises
        ------
        ValueError
            If the action is unknown.
        """
        s = self.sched
        if action == "play":
            if s.paused:
                s.resume()
            s.start()
        elif action == "pause":
            s.pause()
        elif action == "toggle":
            s.resume() if s.paused else s.pause()
            s.start()
        elif action == "stop":
            s.rewind()
        elif action == "seek":
            s.seek(Fraction(float(cycle)).limit_denominator(1000))
        elif action == "quiet":                            # the page's Hush button: silence now, bring it all back with a second press
            self.quiet = not self.quiet
            mixer = getattr(s.sink, "mixer", None)
            if self.quiet:
                stop = getattr(s.sink, "stop_all", None)
                if mixer is not None:
                    mixer.set_volume(0.0)
                if stop:
                    stop()                                 # tails and echoes too; the song itself keeps running, unheard
            elif mixer is not None:
                mixer.set_volume(self.volume)
        elif action == "loop":                               # repeat a stretch of the song (dragged on the timeline)
            begin = Fraction(float(cycle)).limit_denominator(64)
            s.loop_region(begin, Fraction(float(end)).limit_denominator(64), "now")
            if s.paused:
                s.seek(begin)                                 # a held song waits at the start of the loop
        elif action == "unloop":
            s.unloop()
        elif action == "hush":
            s.hush()
            stop = getattr(s.sink, "stop_all", None)          # a hush from the page is quiet at once, tails and all
            if stop:
                stop()
        else:
            raise ValueError(f"unknown transport action {action!r}")
        return self.state()

    def examples(self) -> list:
        """The example songs that come with pytidal.

        Returns
        -------
        list of str
            The file names in the ``examples`` folder.
        """
        folder = ROOT / "examples"
        return sorted(p.name for p in folder.glob("*.py")) if folder.is_dir() else []

    def example(self, name: str) -> str:
        """The text of an example song.

        Parameters
        ----------
        name : str
            The file name, as listed by :meth:`examples`.

        Returns
        -------
        str
            The song.

        Raises
        ------
        ValueError
            If the name is not an example's file name.
        FileNotFoundError
            If there is no such example.
        """
        if not re.fullmatch(r"[A-Za-z0-9_\-]+\.py", name):
            raise ValueError("not an example name")
        path = ROOT / "examples" / name
        if not path.is_file():
            raise FileNotFoundError(name)
        return path.read_text(encoding="utf-8")

    # ---- song files ----
    def song_dir(self) -> Path:
        """The folder of the song file (or the working folder when there is none).

        Returns
        -------
        pathlib.Path
            The folder that songs are listed from, opened from and saved to.
        """
        return Path(self.path).resolve().parent if self.path else Path.cwd().resolve()

    def list_songs(self) -> dict:
        """The song files the page can open.

        Returns
        -------
        dict
            ``{"folder": path, "files": [...], "current": name or None}``: the ``.py`` files of the song's folder and the
            folders directly below it (names starting with ``_`` and folders such as ``tests`` are left out).
        """
        base, files = self.song_dir(), []
        skip = {"__pycache__", "tests", "venv", "env", "node_modules", "exports"}
        for pattern in ("*.py", "*/*.py"):
            for p in sorted(base.glob(pattern)):
                if p.parent != base and (p.parent.name in skip or p.parent.name.startswith(".")):
                    continue
                if p.name.startswith("_"):
                    continue
                files.append(p.relative_to(base).as_posix())
        current = None
        if self.path:
            try:
                current = Path(self.path).resolve().relative_to(base).as_posix()
            except ValueError:
                current = None
        return {"folder": str(base), "files": files[:300], "current": current}

    def open_song(self, name: str) -> dict:
        """Load a song file from the song's folder.

        The old song is silenced and removed, the new one is run, and it waits, paused, at the start.

        Parameters
        ----------
        name : str
            The file, relative to the song's folder (``"ballad.py"``, ``"examples/song.py"``).

        Returns
        -------
        dict
            ``ok``, ``path`` (the file name), ``text``, ``run_id``, ``ran_text``, ``output`` and ``error``.

        Raises
        ------
        ValueError
            If it is not a ``.py`` file inside the song's folder.
        """
        base = self.song_dir()
        path = (base / str(name)).resolve()
        if path.suffix != ".py" or not path.is_file() or base not in path.parents:
            raise ValueError("only .py files in the song's folder (or below it) can be opened")
        text = path.read_text(encoding="utf-8")
        with self.exec_lock:
            self.sched.hush()
            stop = getattr(self.sched.sink, "stop_all", None)
            if stop:
                stop()
        self.flush_mix()                                                  # the old song keeps its own settings
        self.path = str(path)
        self.load_mix()
        result = self.run_file()
        self.sched.rewind()
        self.sched.pause()
        return {"ok": result.get("ok", False), "path": path.name, "text": text, "run_id": self.startup[0],
                "ran_text": self.startup[1], "output": result.get("output", ""), "error": result.get("error")}

    #: What a new song starts with.
    NEW_SONG = (
        "# A new song. Press play (Space), then change something and run the block (Ctrl+Enter).\n"
        "setcps(120 / 60 / 4)   # 120 bpm: one cycle is one bar\n"
        "\n"
        "d1(s(\"bd ~ sn ~\"))\n"
        "d2(note(\"c3 e3 g3 e3\").s(\"saw\").lpf(900).gain(.3))\n"
    )

    def new_song(self, name: str) -> dict:
        """Start a new song: make the file, open it and let it wait, paused, at the start.

        Parameters
        ----------
        name : str
            The file name (letters, digits, spaces, ``-`` and ``_``; ``.py`` is added). It never overwrites a song.

        Returns
        -------
        dict
            The same as :meth:`open_song`, for the new file.

        Raises
        ------
        ValueError
            If the name is not valid or the file already exists.
        """
        name = str(name or "").strip()
        if not re.fullmatch(r"[\w\- ]{1,60}(\.py)?", name):
            raise ValueError("give the song a name: letters, digits, spaces, - and _")
        target = self.song_dir() / (name if name.endswith(".py") else name + ".py")
        if target.exists():
            raise ValueError(f"{target.name} already exists: open it from the Open list, or pick another name")
        target.write_text(self.NEW_SONG, encoding="utf-8")
        return self.open_song(target.name)

    def save(self, text: str, name: str = "") -> str:
        """Write the editor's text to a file.

        Parameters
        ----------
        text : str
            The text.
        name : str, optional
            With a name (or when there is no file yet) a new file ``name.py`` is made next to the songs and becomes the current
            file; it never overwrites an existing file. Without one the current file is saved.

        Returns
        -------
        str
            The name of the file written.

        Raises
        ------
        ValueError
            If a name is needed and is not valid, or the file already exists.
        """
        if name or not self.path:                            # a name means "save as": a new file, never over an old one
            name = str(name or "").strip()
            if not re.fullmatch(r"[\w\- ]{1,60}(\.py)?", name):
                raise ValueError("give the file a name: letters, digits, spaces, - and _")
            target = self.song_dir() / (name if name.endswith(".py") else name + ".py")
            if target.exists():
                raise ValueError(f"{target.name} already exists: open it from the Open list, or pick another name")
            target.write_text(text, encoding="utf-8")
            self.path = str(target)
            return target.name
        Path(self.path).write_text(text, encoding="utf-8")
        return os.path.basename(self.path)


class _Handler(http.server.BaseHTTPRequestHandler):
    owner: Gui
    server_version = "pytidal"
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):                       # keep the terminal for the music
        pass

    # ---- plumbing ----
    def _allowed_host(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        port = self.owner.port
        return host in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}")

    def _token_ok(self, query: dict) -> bool:
        given = self.headers.get("X-Pytidal-Token") or (query.get("t") or [""])[0]
        return secrets.compare_digest(given, self.owner.token)

    def _send(self, status: int, body: bytes, content_type: str, extra=None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, status: int = 200) -> None:
        self._send(status, json.dumps(data).encode("utf-8"), "application/json; charset=utf-8")

    def _fail(self, status: int, message: str) -> None:
        self._json({"ok": False, "error": {"message": message}}, status)

    def _guard(self, query: dict, need_token: bool = True) -> bool:
        if not self._allowed_host():
            self._fail(403, "bad host")
            return False
        if need_token and not self._token_ok(query):
            self._fail(401, "missing or wrong token: open the link pytidal printed")
            return False
        return True

    # ---- GET ----
    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(url.query)
        route = url.path
        try:
            if route in ("/", "/index.html"):
                if not self._guard(query):
                    return
                page = (STATIC / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", self.owner.token).replace("__VERSION__", __version__)
                return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
            if route in ("/app.js", "/style.css", "/icon.png"):
                if not self._guard(query, need_token=False):
                    return
                kind = {".js": "application/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                        ".png": "image/png"}[route[route.rindex("."):]]
                return self._send(200, (STATIC / route[1:]).read_bytes(), kind)
            if not route.startswith("/api/"):
                return self._fail(404, "not found")
            if not self._guard(query):
                return
            g = self.owner
            if route == "/api/state":
                return self._json(g.state())
            if route == "/api/symbols":
                return self._json(g.symbols())
            if route == "/api/roll":
                begin = float((query.get("from") or ["0"])[0])
                end = float((query.get("to") or ["16"])[0])
                end = min(end, begin + 256)
                return self._json(pack_places(g.roll(begin, end)))
            if route == "/api/file":
                text = Path(g.path).read_text(encoding="utf-8") if g.path and os.path.isfile(g.path) else ""
                run_id, ran = g.startup
                return self._json({"path": os.path.basename(g.path) if g.path else None, "text": text,
                                   "run_id": run_id, "ran_text": ran})
            if route == "/api/songs":
                return self._json(g.list_songs())
            if route == "/api/doctor":
                return self._json(g.doctor())
            if route == "/api/export_info":
                return self._json(g.export_info())
            if route == "/api/export":
                return self._json(g.export_status((query.get("id") or [""])[0]))
            if route == "/api/download":
                path = g.export_file((query.get("job") or [""])[0], (query.get("file") or [""])[0])
                data = path.read_bytes()
                return self._send(200, data, "application/octet-stream",
                                  {"Content-Disposition": f'attachment; filename="{path.name}"'})
            if route == "/api/examples":
                return self._json(g.examples())
            if route == "/api/example":
                return self._json({"text": g.example((query.get("name") or [""])[0])})
            if route == "/api/guide":
                return self._json({"text": guide_text()})
            if route == "/api/events":
                return self._events()
            return self._fail(404, "not found")
        except (BrokenPipeError, ConnectionResetError):
            return
        except FileNotFoundError as err:
            return self._fail(404, f"not found: {err}")
        except (ValueError, KeyError) as err:
            return self._fail(400, f"{type(err).__name__}: {err}")
        except Exception as err:                        # noqa: BLE001
            return self._fail(500, f"{type(err).__name__}: {err}")

    def _events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        g = self.owner
        last, last_sent = None, 0.0
        g.viewer_change(1)
        try:
            while True:
                payload = g.state()
                payload["audio"] = g.audio_view()
                payload["active"] = g.active_locations()
                payload["levels"] = g.levels()
                now = time.monotonic()
                key = json.dumps({k: v for k, v in payload.items() if k != "now"}, sort_keys=True)
                if key != last or now - last_sent >= 1.0:           # nothing changed: only a heartbeat, once a second
                    self.wfile.write(b"event: tick\ndata: " + json.dumps(payload).encode("utf-8") + b"\n\n")
                    self.wfile.flush()
                    last, last_sent = key, now
                time.sleep(0.066)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            return
        finally:
            g.viewer_change(-1)

    # ---- POST ----
    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(url.query)
        try:
            if not self._guard(query):
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                remaining = min(length, 20_000_000)         # read what was sent, so the client can hear our answer
                while remaining > 0:
                    chunk = self.rfile.read(min(remaining, 65536))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                self.close_connection = True
                return self._fail(413, "too large")
            body = json.loads(self.rfile.read(length) or b"{}")
            g = self.owner
            route = url.path
            if route == "/api/lint":
                return self._json({"diagnostics": g.lint(str(body.get("code", "")))})
            if route == "/api/run":
                return self._json(g.run(str(body.get("code", "")), str(body.get("mode", "all")),
                                        int(body.get("first_line", 1))))
            if route == "/api/transport":
                return self._json(g.transport(str(body.get("action", "")), body.get("cycle"), body.get("end")))
            if route == "/api/mute":
                (g.sched.mute if body.get("on", True) else g.sched.unmute)(str(body["track"]))
                g._save_mix_soon()
                return self._json(g.state())
            if route == "/api/solo":
                if body.get("on", True):
                    g.sched.solo(str(body["track"]))
                else:
                    g.sched.unsolo()
                g._save_mix_soon()
                return self._json(g.state())
            if route == "/api/export":
                try:
                    return self._json({"job": g.start_export(body)})
                except RuntimeError as err:
                    return self._fail(409, str(err))
            if route == "/api/roll_edit":
                return self._json(g.plan_edit(body))
            if route == "/api/volume":
                return self._json(g.set_volume(body.get("track"), body["value"]))
            if route == "/api/audition":
                return self._json(g.audition(body))
            if route == "/api/record":
                return self._json(g.record(body))
            if route == "/api/mini":
                return self._json(g.preview_mini(body.get("text", ""), body.get("cycles", 1)))
            if route == "/api/cps":
                cps = float(body["cps"])
                if not 0.01 <= cps <= 10:
                    return self._fail(400, "the tempo must be between 0.01 and 10 cycles per second")
                g.sched.set_cps(cps)
                return self._json(g.state())
            if route == "/api/goto":
                target, _label = g.sched._resolve(body["where"])
                g.sched.seek(target)
                return self._json(g.state())
            if route == "/api/save":
                return self._json({"ok": True, "saved": g.save(str(body.get("text", "")), body.get("name", ""))})
            if route == "/api/new":
                return self._json(g.new_song(str(body.get("name", ""))))
            if route == "/api/open":
                return self._json(g.open_song(str(body.get("name", ""))))
            return self._fail(404, "not found")
        except (BrokenPipeError, ConnectionResetError):
            return
        except (KeyError, ValueError, TypeError) as err:
            if type(err).__name__ in ("EditError", "ValueError"):  # a reason for the user, not a crash: no class name
                return self._fail(400, str(err))
            return self._fail(400, f"{type(err).__name__}: {err}")
        except Exception as err:                        # noqa: BLE001
            return self._fail(500, f"{type(err).__name__}: {err}")
