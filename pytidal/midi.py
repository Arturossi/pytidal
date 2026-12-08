"""MIDI: write a song as a Standard MIDI File, play it live to a MIDI port, and record a keyboard into a pattern.

.. code-block:: python

   write_midi("song.mid", {"d1": pattern, ...}, cycles=16, cps=0.5)    # a file any DAW or synth can open
   notes_to_pattern(recorded, cycles=4, cps=0.5, grid=1/16)              # a played-in phrase as a pattern

From the command line: ``python -m pytidal song.py --midi song.mid --cycles 16`` writes the file, and
``python -m pytidal song.py --sink midi --midi-port "loopMIDI"`` plays live into a hardware or software synth.

Nothing here needs a package. Live output uses the Windows multimedia MIDI API (winmm) on Windows and the optional
``mido`` package (with a backend such as python-rtmidi) elsewhere; reading a keyboard needs ``mido``.

The mapping, which is also the documentation of what a file contains:

* one MIDI track per pattern track (``d1``, ``d2``, ...), plus a tempo track (a cycle is one 4/4 bar: bpm = cps * 240);
* drums (``bd sn hh oh cp rim lt mt ht cr rd cb ph tamb shaker clave``, ``gm_drums``) go on channel 10 with their
  General MIDI percussion key; every other sound gets a channel (and a program change) of its own;
* ``gm_*`` names use their General MIDI program and the ``program`` control overrides it; oscillators get a similar
  synth program (sine 80, saw 81, square 80, tri 73, noise 122);
* ``note``, ``n`` and ``freq`` give the key (rounded to the nearest semitone), velocity is ``velocity * gain`` (gain
  acts as a square, as it does for a soundfont voice), ``pan`` becomes controller 10, and ``legato`` scales the
  note length.

Examples
--------
>>> from pytidal import note
>>> from pytidal.midi import midi_bytes, read_midi
>>> data = midi_bytes({"d1": note("c3 e3")}, cycles=1, cps=0.5)
>>> data[:4]
b'MThd'
>>> sum(1 for _name, events in read_midi(data)[1] for e in events if e[1] == "on")
2
"""
from __future__ import annotations

import heapq
import struct
import sys
import threading
import time
from fractions import Fraction

from .controls import as_params, is_control_only
from .pattern import Event, Pattern, Span, reify

TICKS = 480                      # ticks per quarter note; a cycle is 4 quarters
DRUM_CHANNEL = 9                 # MIDI channel 10 (counting from 0)
SYNTH_PROGRAMS = {"sine": 80, "saw": 81, "square": 80, "tri": 73, "noise": 122}


# ---- turning event values into MIDI facts ----------------------------------------------------------------------
def _sound(params: dict) -> str:
    from .audio import DRUM_ALIASES, WAVES

    name = str(params.get("s", "tri")).lower()
    name = DRUM_ALIASES.get(name, name)
    return WAVES.get(name, name)


def drum_key(params: dict):
    """The General MIDI percussion key a hit plays.

    Parameters
    ----------
    params : dict
        The controls of the note (``s`` names the drum; for ``gm_drums`` the key comes from ``note`` or ``n``).

    Returns
    -------
    int or None
        The key (0 to 127), or ``None`` when the event is not a drum.

    Examples
    --------
    >>> from pytidal.midi import drum_key
    >>> drum_key({"s": "bd"}), drum_key({"s": "sine"})
    (36, None)
    """
    from .audio import DRUM_ALIASES
    from .sf2 import PIECES

    name = str(params.get("s", "")).lower()
    name = DRUM_ALIASES.get(name, name)
    if name == "gm_drums":
        return min(max(int(round(float(params.get("note", params.get("n", 36))))), 0), 127)
    return PIECES.get(name)


def program_for(params: dict) -> int:
    """The General MIDI program (instrument) a note should use.

    Parameters
    ----------
    params : dict
        The controls of the note: ``program`` wins, then a ``gm_*`` name, then the synth equivalent of an oscillator.

    Returns
    -------
    int
        The program number, 0 to 127 (0 when nothing matches).
    """
    from .sf2 import gm_program

    if params.get("program") is not None:
        try:
            return min(max(int(params["program"]), 0), 127)
        except (TypeError, ValueError):
            pass
    name = _sound(params)
    program = gm_program(name)
    if program is not None:
        return program
    return SYNTH_PROGRAMS.get(name, 0)


def key_for(params: dict) -> int:
    """The MIDI key of a note.

    Parameters
    ----------
    params : dict
        The controls of the note (``note``, ``n`` or ``freq``).

    Returns
    -------
    int
        The key, rounded to the nearest semitone and limited to 0 to 127.
    """
    from .audio import _midi_note

    return min(max(int(round(_midi_note(params))), 0), 127)


def velocity_for(params: dict) -> int:
    """The MIDI velocity of a note.

    Parameters
    ----------
    params : dict
        The controls of the note: ``velocity`` (default 0.8) times ``gain`` (default 1).

    Returns
    -------
    int
        The velocity, 1 to 127.

    Examples
    --------
    >>> from pytidal.midi import velocity_for
    >>> velocity_for({}), velocity_for({"velocity": 1, "gain": 0.5})
    (102, 64)
    """
    v = params.get("velocity")
    v = 0.8 if v is None else float(v)
    g = params.get("gain")
    g = 1.0 if g is None else max(float(g), 0.0)
    return min(max(int(round(127 * v * g)), 1), 127)


def pan_for(params: dict) -> int:
    """The MIDI pan value (controller 10) of a note.

    Parameters
    ----------
    params : dict
        The controls of the note; ``pan`` runs from 0 (left) to 1 (right).

    Returns
    -------
    int
        0 to 127, with 64 for the centre when there is no ``pan``.
    """
    pan = params.get("pan")
    return 64 if pan is None else min(max(int(round(float(pan) * 127)), 0), 127)


def nrpn_of(params: dict):
    """The NRPN message an event carries.

    Parameters
    ----------
    params : dict
        The controls of the event (``nrpnn`` and ``nrpv``, as ``nrpn("10:64")`` makes them).

    Returns
    -------
    tuple of int or None
        ``(number, value)``, each limited to 0 to 16383, or ``None`` when the event has no NRPN message. A missing ``nrpv``
        counts as 0.

    Examples
    --------
    >>> from pytidal.midi import nrpn_of
    >>> nrpn_of({"nrpnn": 10, "nrpv": 64}), nrpn_of({"nrpnn": 99999, "nrpv": -3}), nrpn_of({"s": "bd"})
    ((10, 64), (16383, 0), None)
    """
    if params.get("nrpnn") is None:
        return None
    clamp = lambda v: min(max(int(float(v)), 0), 16383)
    return clamp(params["nrpnn"]), clamp(params.get("nrpv") or 0)


def nrpn_messages(channel: int, number: int, value: int) -> list:
    """The four control changes that make an NRPN message.

    Parameters
    ----------
    channel : int
        The MIDI channel, 0 to 15.
    number, value : int
        The parameter number and its value, each 0 to 16383 (14 bits).

    Returns
    -------
    list of bytes
        Controller 99 (number, high 7 bits), 98 (number, low 7 bits), 6 (value, high) and 38 (value, low), in the order a
        synthesizer expects them.

    Examples
    --------
    >>> from pytidal.midi import nrpn_messages
    >>> [tuple(m) for m in nrpn_messages(0, 130, 1000)]
    [(176, 99, 1), (176, 98, 2), (176, 6, 7), (176, 38, 104)]
    """
    cc = 0xB0 | channel
    return [bytes([cc, 99, number >> 7]), bytes([cc, 98, number & 127]), bytes([cc, 6, value >> 7]), bytes([cc, 38, value & 127])]


class _Channels:
    """Hands out MIDI channels: drums share channel 10; each (track, program) gets the next free melodic channel."""

    def __init__(self):
        self.assigned: dict = {}
        self.order = [c for c in range(16) if c != DRUM_CHANNEL]

    def for_track(self, track) -> int:
        """The channel a track's control messages go to: the one its notes use, or one of its own if it has played none yet."""
        for (name, _program), channel in self.assigned.items():
            if name == track:
                return channel
        return self.get(track, "nrpn")

    def get(self, track, program) -> int:
        key = (track, program)
        if key not in self.assigned:
            self.assigned[key] = self.order[len(self.assigned) % len(self.order)]
        return self.assigned[key]


# ---- Standard MIDI File ----------------------------------------------------------------------------------------
def _varlen(n: int) -> bytes:
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    return bytes(reversed(out))


def _meta(delta: int, kind: int, data: bytes) -> bytes:
    return _varlen(delta) + bytes([0xFF, kind]) + _varlen(len(data)) + data


def _track_chunk(events: list) -> bytes:
    """events: [(tick, order, bytes)] -> an MTrk chunk (note-offs sort before note-ons on the same tick)."""
    body, last = b"", 0
    for tick, _, data in sorted(events, key=lambda e: (e[0], e[1])):
        body += _varlen(tick - last) + data
        last = tick
    body += _meta(0, 0x2F, b"")
    return b"MTrk" + struct.pack(">I", len(body)) + body


def midi_bytes(tracks: dict, cycles: float, cps: float = 0.5, begin=0, ticks: int = TICKS) -> bytes:
    """Make a Standard MIDI File (format 1) in memory.

    Parameters
    ----------
    tracks : dict
        ``{track name: pattern}``; each becomes a MIDI track.
    cycles : float
        How many cycles to write.
    cps : float, default 0.5
        The tempo in cycles per second (``bpm = cps * 240``).
    begin : number, default 0
        The first cycle to write.
    ticks : int, default 480
        Ticks per quarter note.

    Returns
    -------
    bytes
        The file.

    Raises
    ------
    ValueError
        If there are no tracks or the tempo cannot be written to a MIDI file.
    """
    if not tracks:
        raise ValueError("there is nothing to write: no tracks")
    per_cycle = 4 * ticks
    bpm = cps * 240.0
    tempo = int(round(60_000_000 / bpm))
    if not 1 <= tempo <= 0xFFFFFF:
        raise ValueError(f"the tempo ({bpm:.2f} bpm) cannot be written to a MIDI file")
    tempo_events = [(0, 0, bytes([0xFF, 0x51, 3]) + tempo.to_bytes(3, "big")),
                    (0, 1, bytes([0xFF, 0x58, 4, 4, 2, 24, 8]))]                      # 4/4
    chunks = [_track_chunk(tempo_events)]
    channels = _Channels()
    for name, pattern in tracks.items():
        events = [(0, 0, bytes([0xFF, 0x03, len(name.encode())]) + name.encode())]
        started = set()
        for e in reify(pattern).query_arc(begin, begin + cycles):
            if e.whole is None or not e.has_onset():
                continue
            params = as_params(e.value)
            nrpn = nrpn_of(params)
            if is_control_only(params):                              # an NRPN message and no note
                start = int(round(float(e.whole.begin - begin) * per_cycle))
                for data in nrpn_messages(channels.for_track(name), *nrpn):
                    events.append((start, 0, data))
                continue
            drum = drum_key(params)
            program = None if drum is not None else program_for(params)
            channel = DRUM_CHANNEL if drum is not None else channels.get(name, program)
            key = drum if drum is not None else key_for(params)
            start = int(round(float(e.whole.begin - begin) * per_cycle))
            length = float(e.whole.end - e.whole.begin) * float(params.get("legato") or 1.0)
            stop = max(start + 1, start + int(round(length * per_cycle)))
            if (channel, program) not in started:
                started.add((channel, program))
                if program is not None:
                    events.append((max(start - 1, 0), 0, bytes([0xC0 | channel, program])))
            events.append((max(start - 1, 0), 0, bytes([0xB0 | channel, 10, pan_for(params)])))
            if nrpn is not None:
                for data in nrpn_messages(channel, *nrpn):
                    events.append((max(start - 1, 0), 0, data))
            events.append((start, 2, bytes([0x90 | channel, key, velocity_for(params)])))
            events.append((stop, 1, bytes([0x80 | channel, key, 0])))
        chunks.append(_track_chunk(events))
    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(chunks), ticks)
    return header + b"".join(chunks)


def write_midi(path, tracks: dict, cycles: float, cps: float = 0.5, begin=0) -> int:
    """Write the tracks to a ``.mid`` file.

    Parameters
    ----------
    path : str or path-like
        The file to write.
    tracks : dict
        ``{track name: pattern}``.
    cycles : float
        How many cycles to write.
    cps : float, default 0.5
        The tempo in cycles per second.
    begin : number, default 0
        The first cycle to write.

    Returns
    -------
    int
        The number of notes written.

    Raises
    ------
    ValueError
        If there are no tracks or the tempo cannot be written.
    """
    data = midi_bytes(tracks, cycles, cps, begin)
    with open(path, "wb") as fh:
        fh.write(data)
    return sum(1 for _ in _iter_notes(data))


def _iter_notes(data: bytes):
    """The note-on events of a MIDI file we wrote (used to report how many notes it holds)."""
    for _track, events in read_midi(data)[1]:
        for ev in events:
            if ev[1] == "on":
                yield ev


def read_midi(data: bytes):
    """Read a Standard MIDI File.

    A small reader, enough to check what :func:`write_midi` wrote and to read simple files back in.

    Parameters
    ----------
    data : bytes
        The contents of the file.

    Returns
    -------
    tuple
        ``(header, tracks)`` where ``tracks`` is ``[(track name, [(tick, kind, channel, a, b), ...]), ...]`` and ``kind`` is
        ``"on"``, ``"off"``, ``"program"``, ``"cc"`` or ``"tempo"``.

    Raises
    ------
    ValueError
        If the data is not a MIDI file or is damaged.
    """
    if data[:4] != b"MThd":
        raise ValueError("not a MIDI file")
    try:
        return _read_midi(data)
    except (IndexError, struct.error, KeyError) as err:
        raise ValueError(f"damaged MIDI file ({err})") from err


def _read_midi(data: bytes):
    fmt, count, division = struct.unpack(">HHH", data[8:14])
    pos, tracks = 14, []
    for _ in range(count):
        if data[pos:pos + 4] != b"MTrk":
            raise ValueError("damaged MIDI file")
        size = struct.unpack(">I", data[pos + 4:pos + 8])[0]
        body, pos = data[pos + 8:pos + 8 + size], pos + 8 + size
        i, tick, status, name, events = 0, 0, 0, "", []
        while i < len(body):
            delta = 0
            while True:
                byte = body[i]
                i += 1
                delta = (delta << 7) | (byte & 0x7F)
                if not byte & 0x80:
                    break
            tick += delta
            if body[i] == 0xFF:
                kind, length = body[i + 1], body[i + 2]
                payload = body[i + 3:i + 3 + length]
                i += 3 + length
                if kind == 0x03:
                    name = payload.decode(errors="replace")
                elif kind == 0x51:
                    events.append((tick, "tempo", 0, int.from_bytes(payload, "big"), 0))
                continue
            if body[i] & 0x80:
                status = body[i]
                i += 1
            kind, channel = status & 0xF0, status & 0x0F
            if kind in (0xC0, 0xD0):
                events.append((tick, "program" if kind == 0xC0 else "pressure", channel, body[i], 0))
                i += 1
            else:
                a, b = body[i], body[i + 1]
                i += 2
                label = {0x90: "on" if b else "off", 0x80: "off", 0xB0: "cc", 0xE0: "bend", 0xA0: "aftertouch"}[kind]
                events.append((tick, label, channel, a, b))
        tracks.append((name, events))
    return (fmt, count, division), tracks


# ---- live output ---------------------------------------------------------------------------------------------
class _WinMM:
    """The Windows multimedia MIDI output, through ctypes."""

    def __init__(self, port: str | None):
        import ctypes
        import ctypes.wintypes as wt

        self.winmm = ctypes.windll.winmm
        self.ctypes = ctypes
        names = self.list()
        if not names:
            raise RuntimeError("no MIDI output devices found")
        index = 0
        if port:
            matches = [i for i, n in enumerate(names) if port.lower() in n.lower()]
            if not matches:
                raise RuntimeError(f"no MIDI output called {port!r}; available: {', '.join(names)}")
            index = matches[0]
        self.name = names[index]
        self.handle = wt.HANDLE()
        if self.winmm.midiOutOpen(ctypes.byref(self.handle), index, 0, 0, 0):
            raise RuntimeError(f"could not open the MIDI output {self.name!r}")

    @staticmethod
    def list() -> list:
        import ctypes

        class Caps(ctypes.Structure):
            _fields_ = [("mid", ctypes.c_ushort), ("pid", ctypes.c_ushort), ("version", ctypes.c_uint),
                        ("name", ctypes.c_wchar * 32), ("technology", ctypes.c_ushort), ("voices", ctypes.c_ushort),
                        ("notes", ctypes.c_ushort), ("channels", ctypes.c_ushort), ("support", ctypes.c_uint)]

        winmm = ctypes.windll.winmm
        out = []
        for i in range(winmm.midiOutGetNumDevs()):
            caps = Caps()
            winmm.midiOutGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps))
            out.append(caps.name)
        return out

    def write(self, data: bytes) -> None:
        msg = data[0] | (data[1] << 8 if len(data) > 1 else 0) | (data[2] << 16 if len(data) > 2 else 0)
        self.winmm.midiOutShortMsg(self.handle, msg)

    def close(self) -> None:
        self.winmm.midiOutClose(self.handle)


class _Mido:
    """Any platform, through the optional `mido` package."""

    def __init__(self, port: str | None):
        try:
            import mido
        except ImportError as err:
            raise RuntimeError("live MIDI output needs the mido package (pip install mido python-rtmidi); "
                               "on Windows it works without") from err
        self.mido = mido
        try:
            names = mido.get_output_names()
        except Exception as err:                   # e.g. Linux without the ALSA sequencer
            raise RuntimeError(f"the MIDI system could not be opened ({err})") from err
        if not names:
            raise RuntimeError("no MIDI output devices found")
        if port:
            matches = [n for n in names if port.lower() in n.lower()]
            if not matches:
                raise RuntimeError(f"no MIDI output called {port!r}; available: {', '.join(names)}")
            self.name = matches[0]
        else:
            self.name = names[0]
        self.port = mido.open_output(self.name)

    def write(self, data: bytes) -> None:
        self.port.send(self.mido.Message.from_bytes(list(data)))

    def close(self) -> None:
        self.port.close()


def output_names() -> list:
    """The MIDI outputs this computer offers.

    Returns
    -------
    list of str
        Their names (empty when none can be reached or ``mido`` is not installed on a system without winmm).
    """
    try:
        if sys.platform == "win32":
            return _WinMM.list()
        import mido

        return list(mido.get_output_names())
    except Exception:                                # noqa: BLE001
        return []


class MidiSink:
    """A scheduler sink that plays notes on a MIDI output at the right moment.

    Parameters
    ----------
    port : str, optional
        Part of the name of the device (the first one is used when omitted).
    output : object, optional
        Anything with ``write(bytes)`` and ``close()``; tests pass a fake. Overrides ``port``.
    now : callable, default time.perf_counter
        The clock; tests pass a fake.
    clock : bool, default False
        Also send MIDI clock (24 pulses per beat, 96 per cycle) with Start, Continue, Stop and Song Position, so gear that
        follows MIDI clock keeps the song's tempo. The scheduler feeds it pulses on the song's own grid.
    """

    lookahead = 0.1
    #: Pulses per cycle: a cycle is 4 beats and MIDI clock is 24 pulses per beat.
    CLOCK_PER_CYCLE = 96

    def __init__(self, port: str | None = None, output=None, now=time.perf_counter, clock: bool = False):
        self.out = output or (_WinMM(port) if sys.platform == "win32" else _Mido(port))
        self.now = now
        self.clock = bool(clock)             # send MIDI clock (24 pulses per beat) with start, stop and song position
        self._running = False                # whether a Start / Continue has been sent and not yet a Stop
        self.channels = _Channels()
        self.programs: dict = {}
        self._queue: list = []
        self._seq = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._run, name="pytidal-midi", daemon=True)
        self._thread.start()

    def handle(self, ev) -> None:
        """Queue the MIDI messages for one scheduled event.

        Parameters
        ----------
        ev : SchedEvent
            The event; program, pan, note on and note off messages are queued for the right times.
        """
        params = as_params(ev.value)
        nrpn = nrpn_of(params)
        if is_control_only(params):                                  # an NRPN message and no note: just the message
            with self._lock:
                for data in nrpn_messages(self.channels.for_track(ev.channel), *nrpn):
                    self._push(ev.time, data)
            self._wake.set()
            return
        drum = drum_key(params)
        if drum is not None:
            channel, key, program = DRUM_CHANNEL, drum, None
        else:
            program = program_for(params)
            channel, key = self.channels.get(ev.channel, program), key_for(params)
        velocity = velocity_for(params)
        length = max(ev.duration * float(params.get("legato") or 1.0), 0.02)
        with self._lock:
            if program is not None and self.programs.get(channel) != program:
                self.programs[channel] = program
                self._push(ev.time - 0.002, bytes([0xC0 | channel, program]))
            if nrpn is not None:                                     # with a note: the message goes out just before it
                for data in nrpn_messages(channel, *nrpn):
                    self._push(ev.time - 0.0015, data)
            self._push(ev.time - 0.001, bytes([0xB0 | channel, 10, pan_for(params)]))
            self._push(ev.time, bytes([0x90 | channel, key, velocity]))
            self._push(ev.time + length, bytes([0x80 | channel, key, 0]))
        self._wake.set()

    def _push(self, when: float, data: bytes) -> None:
        self._seq += 1
        heapq.heappush(self._queue, (when, self._seq, data))

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                due = self._queue[0][0] if self._queue else None
            if due is None or due > self.now():
                self._wake.wait(0.002 if due is not None and due - self.now() < 0.002 else 0.01)
                self._wake.clear()
                if due is None or due > self.now():
                    continue
            with self._lock:
                when, _, data = heapq.heappop(self._queue)
            try:
                self.out.write(data)
            except Exception:                        # noqa: BLE001 (a vanished device must not kill the clock)
                pass

    def clock_pulse(self, when: float, pulse: int) -> None:
        """Queue one MIDI clock pulse, starting or continuing the receiver first if it is stopped.

        Parameters
        ----------
        when : float
            The time of the pulse on this sink's clock.
        pulse : int
            Which pulse of the song it is, counted from the start (96 to a cycle). Pulse 0 sends *Start*; any other
            first pulse sends *Song Position* and *Continue*, so a receiver follows a song resumed or jumped into.
        """
        with self._lock:
            if not self._running:
                if pulse == 0:
                    self._push(when, bytes([0xFA]))
                else:
                    self._push(when - 0.0005, self._spp(pulse))
                    self._push(when, bytes([0xFB]))
                self._running = True
            self._push(when, bytes([0xF8]))
        self._wake.set()

    def song_position(self, when: float, pulse: int) -> None:
        """Queue a *Song Position Pointer* for a jump to this pulse (a receiver counts in sixteenth notes: 6 pulses).

        Parameters
        ----------
        when : float
            The time to send it, on this sink's clock.
        pulse : int
            The pulse of the song that the music jumps to; nothing is sent while the receiver is stopped.
        """
        with self._lock:
            if self._running:
                self._push(when, self._spp(pulse))
        self._wake.set()

    @staticmethod
    def _spp(pulse: int) -> bytes:
        sixteenths = min(max(int(pulse) // 6, 0), 16383)
        return bytes([0xF2, sixteenths & 127, sixteenths >> 7])

    def transport_stop(self) -> None:
        """Send *Stop* now (when the song was started) and forget the clock pulses still queued."""
        with self._lock:
            self._queue[:] = [q for q in self._queue if q[2][0] not in (0xF8, 0xF2, 0xFA, 0xFB)]
            was, self._running = self._running, False
        if was:
            try:
                self.out.write(bytes([0xFC]))
            except Exception:                                        # noqa: BLE001 (the device may be gone)
                pass

    def hush(self) -> None:
        """Silence everything: drop what is queued (the clock keeps running) and release every sounding note."""
        with self._lock:
            self._queue[:] = [q for q in self._queue if q[2][0] in (0xF8, 0xF2, 0xFA, 0xFB)]
        for channel in range(16):
            try:
                self.out.write(bytes([0xB0 | channel, 123, 0]))      # all notes off
            except Exception:                                        # noqa: BLE001 (the device may be gone)
                break

    stop_all = hush                                                       # for MIDI that is all notes off

    def close(self) -> None:
        """Silence everything, stop the playing thread and close the port."""
        self.transport_stop()
        self.hush()
        self._stop.set()
        self._wake.set()
        self._thread.join(timeout=1)
        try:
            self.out.close()
        except Exception:                                            # noqa: BLE001
            pass


# ---- recording a keyboard ---------------------------------------------------------------------------------------
def _pattern_from_placed(placed: list, cycles=None) -> Pattern:
    """A pattern of [(begin, end, value)] given in cycles; repeated every `cycles` cycles when that is given."""

    def query(span: Span):
        out = []
        k = int(span.begin // cycles) if cycles else 0
        while True:
            shift = k * cycles if cycles else 0
            for begin, end, value in placed:
                whole = Span(begin + shift, end + shift)
                lo, hi = max(whole.begin, span.begin), min(whole.end, span.end)
                if lo < hi or (span.begin == span.end and whole.begin <= span.begin < whole.end):
                    out.append(Event(whole, Span(lo, hi) if lo < hi else Span(span.begin, span.end), dict(value)))
            k += 1
            if not cycles or k * cycles >= span.end and not (span.begin == span.end and k * cycles <= span.begin):
                return out

    return Pattern(query)


def notes_to_pattern(notes, cycles: float, cps: float = 0.5, grid=None) -> Pattern:
    """Turn played notes into a pattern that repeats.

    Parameters
    ----------
    notes : iterable of tuple
        ``(start seconds, length seconds, key, velocity 0..127)``, with times counted from the start of the take.
    cycles : float
        The pattern repeats every ``cycles`` cycles; notes that start beyond it are ignored.
    cps : float, default 0.5
        The tempo, to turn seconds into cycles.
    grid : float, optional
        Round starts and ends to this fraction of a cycle (``1/16`` snaps to sixteenth notes of a bar).

    Returns
    -------
    Pattern
        The notes as ``{"note": key, "velocity": v}`` events.

    Examples
    --------
    >>> from pytidal.midi import notes_to_pattern
    >>> p = notes_to_pattern([(0.0, 0.5, 60, 100), (1.0, 0.5, 64, 100)], cycles=1, cps=0.5)
    >>> [e.value["note"] for e in p.first_cycle()]
    [60, 64]
    """
    cycles = Fraction(cycles).limit_denominator(1000)
    placed = []
    for start, length, key, velocity in notes:
        begin = Fraction(start * cps).limit_denominator(10000)
        end = Fraction((start + length) * cps).limit_denominator(10000)
        if grid:
            g = Fraction(grid).limit_denominator(1000)
            begin, end = round(begin / g) * g, max(round(end / g) * g, round(begin / g) * g + g)
        if begin >= cycles or begin < 0:
            continue
        placed.append((begin, end, {"note": int(key), "velocity": round(velocity / 127, 3)}))
    return _pattern_from_placed(placed, cycles)


def notes_to_mini(notes, cycles: float = 1, cps: float = 0.5, steps: int = 16) -> dict:
    """Write played notes as a line of code: ``note("c3 e3@2 ~ [c3,e3,g3]").slow(2)``.

    The notes are snapped to a grid of ``steps`` steps per cycle. A note lasts until it ends or the next one starts, a gap is a
    rest (``~``), several notes that start together are a chord (``[c3,e3,g3]``), and a step that lasts longer than one is
    written with a weight (``c3@3``), so the rhythm and the lengths of what was played are kept.

    Parameters
    ----------
    notes : iterable of tuple
        ``(start seconds, length seconds, key, velocity)`` as :func:`record_notes` gives them, with times counted from the start
        of the take.
    cycles : float, default 1
        How many cycles the take is to fill; notes that start after that are left out.
    cps : float, default 0.5
        The tempo, to turn seconds into cycles.
    steps : int, default 16
        The grid: steps per cycle (16 is sixteenth notes of a 4/4 bar).

    Returns
    -------
    dict
        ``{"code": 'note("...")' (with ``.slow(n)`` when there are several cycles), "mini": the string, "notes": how many notes
        were written, "steps": the number of steps}``. ``notes`` is 0 and the string is ``"~"`` when nothing was played.

    Examples
    --------
    >>> from pytidal.midi import notes_to_mini
    >>> played = [(0.0, 0.2, 48, 90), (0.5, 0.2, 52, 90), (1.0, 0.5, 55, 90), (1.0, 0.5, 60, 90)]
    >>> notes_to_mini(played, cycles=2, cps=1.0, steps=8)["code"]
    'note("c3@2 ~@2 e3@2 ~@2 [g3,c4]@4 ~@4").slow(2)'
    """
    from .rolledit import key_name

    steps = max(int(steps), 1)
    cycles = float(cycles)
    total = max(int(round(cycles * steps)), 1)
    onsets: dict = {}                                   # step -> {key: end step}
    for start, length, key, _velocity in notes:
        a = int(round(float(start) * cps * steps))
        b = int(round((float(start) + float(length)) * cps * steps))
        if 0 <= a < total:
            onsets.setdefault(a, {})[int(key)] = max(b, a + 1)
    order = sorted(onsets)
    tokens, pos = [], 0
    for index, a in enumerate(order):
        nxt = order[index + 1] if index + 1 < len(order) else total
        if a > pos:                                     # a rest before this note
            tokens.append("~" if a - pos == 1 else f"~@{a - pos}")
        length = max(1, min(max(onsets[a].values()), nxt) - a)
        keys = sorted(onsets[a])
        name = key_name(keys[0]) if len(keys) == 1 else "[" + ",".join(key_name(k) for k in keys) + "]"
        tokens.append(name if length == 1 else f"{name}@{length}")
        pos = a + length
    if pos < total or not tokens:                       # silence to the end of the take
        gap = total - pos
        tokens.append("~" if gap == 1 else f"~@{gap}")
    text = " ".join(tokens)
    slow = f".slow({cycles:g})" if cycles != 1 else ""
    return {"code": f'note("{text}"){slow}', "mini": text, "notes": sum(len(v) for v in onsets.values()), "steps": total}


# ---- reading a MIDI file as patterns -----------------------------------------------------------------------------
class MidiSong:
    """A MIDI file read into patterns.

    Parameters
    ----------
    tracks : dict
        ``{name: pattern}``.
    cps : float
        The file's tempo in cycles per second.
    length : Fraction
        The length in cycles (whole bars).

    Notes
    -----
    ``song["lead"]`` is ``song.tracks["lead"]``; the song can be iterated for the track names and has a length.
    """

    def __init__(self, tracks: dict, cps: float, length: Fraction):
        self.tracks, self.cps, self.length = tracks, cps, length

    def __getitem__(self, name):
        return self.tracks[name]

    def __iter__(self):
        return iter(self.tracks)

    def __len__(self):
        return len(self.tracks)

    def __repr__(self):
        return f"MidiSong({', '.join(self.tracks)}; {float(self.length):g} cycles at {self.cps:.4f} cps)"


def load_midi(source, loop: bool = True, grid=None) -> MidiSong:
    """Read a Standard MIDI File into patterns.

    Every (track, channel) pair becomes one pattern: pitched notes carry ``note``, ``velocity`` and a ``gm_*`` sound from
    the file's program changes; channel 10 becomes drum names (``bd``, ``sn``, ``hh``, ...) or ``gm_drums`` with the key.
    Times become exact cycles (a cycle is a 4/4 bar), so the patterns line up with the original.

    Parameters
    ----------
    source : str, path-like or bytes
        The file, or its contents.
    loop : bool, default True
        Repeat each pattern after the file's length (rounded up to whole bars).
    grid : float, optional
        Snap the timing to this fraction of a cycle, for example ``1/16``.

    Returns
    -------
    MidiSong
        The tracks, tempo and length.

    Raises
    ------
    ValueError
        If the file counts time in SMPTE frames (not supported), is damaged, or has no notes.

    Examples
    --------
    .. code-block:: python

       song = load_midi("song.mid")
       setcps(song.cps)
       d1(song["lead"].rev())
    """
    from .sf2 import GM_NAMES, PIECES

    data = source if isinstance(source, (bytes, bytearray)) else open(source, "rb").read()
    (fmt, _count, division), parsed = read_midi(bytes(data))
    if division & 0x8000:
        raise ValueError("this MIDI file counts time in SMPTE frames, which is not supported")
    per_cycle = Fraction(4 * division)
    tempo = next((e[3] for _n, events in parsed for e in events if e[1] == "tempo"), 500000)
    cps = (60_000_000 / tempo) / 240.0
    drum_names = {v: k for k, v in PIECES.items()}
    snap = Fraction(grid).limit_denominator(1000) if grid else None
    groups: dict = {}
    for index, (name, events) in enumerate(parsed):
        programs, open_notes = {}, {}
        for tick, kind, channel, a, b in events:
            if kind == "program":
                programs[channel] = (tick, a)
            elif kind == "on":
                open_notes.setdefault((channel, a), []).append((tick, b, programs.get(channel, (0, 0))[1]))
            elif kind == "off" and open_notes.get((channel, a)):
                start, velocity, program = open_notes[(channel, a)].pop(0)
                begin, end = Fraction(start) / per_cycle, Fraction(max(tick, start + 1)) / per_cycle
                if snap:
                    begin, end = round(begin / snap) * snap, max(round(end / snap) * snap, round(begin / snap) * snap + snap)
                if channel == DRUM_CHANNEL:
                    value = ({"s": drum_names[a]} if a in drum_names else {"s": "gm_drums", "note": a})
                else:
                    value = {"s": f"gm_{GM_NAMES[program]}", "note": a}
                value["velocity"] = round(velocity / 127, 3)
                key = (name or f"track{index}", channel)
                groups.setdefault(key, []).append((begin, end, value))
    if not groups:
        raise ValueError("the MIDI file has no notes")
    length = max(end for placed in groups.values() for _b, end, _v in placed)
    bars = Fraction(max(1, -(-length.numerator // length.denominator)))
    channels_per_name: dict = {}
    for (name, channel) in groups:
        channels_per_name.setdefault(name, []).append(channel)
    tracks = {}
    for (name, channel), placed in groups.items():
        label = name if len(channels_per_name[name]) == 1 else f"{name}_ch{channel + 1}"
        while label in tracks:
            label += "_"
        tracks[label] = _pattern_from_placed(sorted(placed, key=lambda p: p[0]), bars if loop else None)
    return MidiSong(tracks, cps, bars)


def input_names() -> list:
    """The MIDI inputs (keyboards) this computer offers.

    Returns
    -------
    list of str
        Their names, at least one.

    Raises
    ------
    RuntimeError
        If ``mido`` is not installed or no MIDI input is found; the message says which.
    """
    try:
        import mido
    except ImportError as err:
        raise RuntimeError("reading a MIDI keyboard needs the mido package (pip install mido python-rtmidi)") from err
    try:
        names = list(mido.get_input_names())
    except Exception as err:                       # e.g. Linux without the ALSA sequencer: rtmidi raises its own errors
        raise RuntimeError(f"the MIDI system could not be opened ({err})") from err
    if not names:
        raise RuntimeError("no MIDI input devices found")
    return names


#: The latest value (0..127) of each MIDI controller that has moved, keyed by ``(channel, number)``.
_CC: dict = {}


def set_cc(number: int, value: int, channel: int | None = None) -> None:
    """Set the value that :func:`cc` reads, as if a knob had been turned.

    Parameters
    ----------
    number : int
        The controller number, 0 to 127.
    value : int
        The value, 0 to 127.
    channel : int, optional
        The MIDI channel, 0 to 15. Without one the value counts for every channel.
    """
    _CC[(channel, int(number))] = min(max(int(value), 0), 127)


def cc(number: int, channel: int | None = None) -> Pattern:
    """A MIDI knob or slider as a continuous pattern from 0 to 1.

    Parameters
    ----------
    number : int
        The controller number (``74`` is usually a filter cutoff knob, ``1`` the mod wheel).
    channel : int, optional
        Only listen to this MIDI channel, 0 to 15; by default the newest value from any channel counts.

    Returns
    -------
    Pattern
        A signal: each time the music asks, it is the controller's latest value divided by 127 (0 until the controller
        has moved). Scale it with ``.range(lo, hi)``. Values come from :class:`MidiControlIn` (``--midi-in``) or
        :func:`set_cc`.

    Examples
    --------
    >>> from pytidal import cc
    >>> from pytidal.midi import set_cc
    >>> set_cc(74, 127)
    >>> [e.value for e in cc(74).segment(1).first_cycle()]
    [1.0]
    >>> [e.value for e in cc(74).range(200, 2200).segment(1).first_cycle()]
    [2200.0]
    >>> set_cc(74, 0)
    """
    from .pattern import signal

    key = (channel, int(number))

    def read(_t):
        return _CC.get(key, 0) / 127

    return signal(read)


class MidiControlIn:
    """Listen to a MIDI device in the background and remember the position of its knobs for :func:`cc`.

    Parameters
    ----------
    port : str, optional
        Part of the name of the input device (the first one is used when omitted).
    opener : callable, optional
        ``opener(name)`` returns an object with ``iter_pending()`` and ``close()``; tests pass a fake. By default the device
        is opened with ``mido``.
    interval : float, default 0.005
        How often, in seconds, the device is checked.

    Raises
    ------
    RuntimeError
        If ``mido`` is not installed or no MIDI input is found.
    """

    def __init__(self, port: str | None = None, opener=None, interval: float = 0.005):
        if opener is None:
            names = input_names()
            import mido

            name = next((n for n in names if port and port.lower() in n.lower()), names[0])
            opener = mido.open_input
        else:
            name = port or "fake"
        self.name = name
        self._input = opener(name)
        self._interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="pytidal-midi-in", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            for msg in self._input.iter_pending():
                if msg.type == "control_change":
                    # the newest value counts for "any channel" and is also kept for its own channel
                    set_cc(msg.control, msg.value)
                    set_cc(msg.control, msg.value, getattr(msg, "channel", None))
            time.sleep(self._interval)

    def close(self) -> None:
        """Stop listening and close the device."""
        self._stop.set()
        self._thread.join(timeout=1)
        try:
            self._input.close()
        except Exception:                                            # noqa: BLE001
            pass


class MidiClockIn:
    """Follow the tempo and the Start / Stop buttons of other MIDI gear.

    Parameters
    ----------
    scheduler : Scheduler
        The song to steer: its tempo is set from the incoming clock, Start rewinds and plays, Stop pauses, Continue
        resumes.
    port : str, optional
        Part of the name of the input device (the first one is used when omitted).
    opener : callable, optional
        ``opener(name)`` returns an object with ``iter_pending()`` and ``close()``; tests pass a fake.
    now : callable, default time.perf_counter
        The clock used to time the pulses; tests pass a fake.
    interval : float, default 0.002
        How often, in seconds, the device is checked.
    smooth : int, default 24
        How many pulses (one beat) the tempo is averaged over.

    Raises
    ------
    RuntimeError
        If ``mido`` is not installed or no MIDI input is found.

    Notes
    -----
    Only the tempo and the transport follow the other gear; the beat is not phase-locked, so start the other device (or press
    its Start) on the song's first beat.
    """

    PULSES_PER_CYCLE = 96

    def __init__(self, scheduler, port: str | None = None, opener=None, now=time.perf_counter, interval: float = 0.002,
                 smooth: int = 24):
        if opener is None:
            names = input_names()
            import mido

            name = next((n for n in names if port and port.lower() in n.lower()), names[0])
            opener = mido.open_input
        else:
            name = port or "fake"
        self.name, self.scheduler, self.now = name, scheduler, now
        self._times: list = []
        self._smooth = max(int(smooth), 2)
        self._input = opener(name)
        self._interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="pytidal-midi-clock-in", daemon=True)
        self._thread.start()

    def handle(self, kind: str) -> None:
        """React to one real-time message.

        Parameters
        ----------
        kind : {'clock', 'start', 'stop', 'continue'}
            Which message arrived: a clock pulse (tempo), or a transport button.
        """
        if kind == "clock":
            self._times.append(self.now())
            del self._times[:-self._smooth - 1]
            if len(self._times) > self._smooth:
                span = self._times[-1] - self._times[0]
                if span > 0:
                    self.scheduler.set_cps((len(self._times) - 1) / span / self.PULSES_PER_CYCLE)
        elif kind == "start":
            self._times.clear()
            self.scheduler.rewind()
            self.scheduler.resume()
        elif kind == "continue":
            self._times.clear()
            self.scheduler.resume()
        elif kind == "stop":
            self.scheduler.pause()

    def _run(self) -> None:
        kinds = {"clock": "clock", "start": "start", "stop": "stop", "continue": "continue"}
        while not self._stop.is_set():
            for msg in self._input.iter_pending():
                kind = kinds.get(getattr(msg, "type", ""))
                if kind:
                    self.handle(kind)
            time.sleep(self._interval)

    def close(self) -> None:
        """Stop listening and close the device."""
        self._stop.set()
        self._thread.join(timeout=1)
        try:
            self._input.close()
        except Exception:                                            # noqa: BLE001
            pass


def record_notes(port: str | None = None, seconds: float = 8.0) -> list:
    """Listen to a MIDI keyboard and return what was played.

    Parameters
    ----------
    port : str, optional
        Part of the name of the input device (the first one is used when omitted).
    seconds : float, default 8
        How long to listen.

    Returns
    -------
    list of tuple
        ``(start, length, key, velocity)`` for each note, in seconds from the start; feed it to :func:`notes_to_pattern`.

    Raises
    ------
    RuntimeError
        If ``mido`` is not installed or no MIDI input is found.

    Notes
    -----
    A key still held when the time is up ends with the take, so the end of a phrase is not lost.
    """
    names = input_names()
    import mido

    name = next((n for n in names if port and port.lower() in n.lower()), names[0])
    down, notes, t0 = {}, [], time.perf_counter()
    with mido.open_input(name) as inp:
        while time.perf_counter() - t0 < seconds:
            for msg in inp.iter_pending():
                now = time.perf_counter() - t0
                if msg.type == "note_on" and msg.velocity:
                    down[msg.note] = (now, msg.velocity)
                elif msg.type in ("note_off", "note_on") and msg.note in down:
                    start, vel = down.pop(msg.note)
                    notes.append((start, max(now - start, 0.02), msg.note, vel))
            time.sleep(0.002)
    for key, (start, vel) in down.items():                  # a key still held when the time ran out ends with the take
        notes.append((start, max(seconds - start, 0.02), key, vel))
    notes.sort()
    return notes

