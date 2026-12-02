"""Real-time scheduler: a cycle clock that queries patterns slightly ahead of time and feeds a sink.

The :class:`Scheduler` owns the tracks (``d1``, ``d2``, ...), the transport (pause, resume, seek, rewind) and the song
structure (named sections, ``goto``, ``loop``). Every ``interval`` seconds it asks each audible track for the events
of the next ``lookahead`` seconds and hands them to a *sink* (anything with ``handle(event)``): the built-in synth,
SuperDirt, MIDI, or a :class:`PrintSink` / :class:`ListSink` for looking and testing.

Examples
--------
Run the scheduler by hand, with a clock you control:

>>> from pytidal import ListSink, Scheduler, s
>>> from pytidal.scheduler import Clock
>>> now = [0.0]
>>> sink = ListSink()
>>> sched = Scheduler(sink, clock=Clock(1.0, now=lambda: now[0]), lookahead=1.0)
>>> sched.set("d1", s("bd sn"))
>>> sched.tick(0.0)
2
>>> [(e.channel, e.value["s"], e.cycle) for e in sink.events]
[('d1', 'bd', 0.0), ('d1', 'sn', 0.5)]
"""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Callable

from .pattern import F, Pattern, Span, reify


class Clock:
    """Maps wall-clock seconds to cycles; changing the tempo never makes time jump.

    Parameters
    ----------
    cps : float, default 0.5
        Cycles per second (``bpm = cps * 240`` for 4/4).
    now : callable, default time.perf_counter
        The source of time in seconds; tests pass a fake.
    """

    def __init__(self, cps: float = 0.5, now: Callable[[], float] = time.perf_counter):
        self.now = now
        self.cps = float(cps)
        self._t0 = now()
        self._c0 = 0.0

    def cycle_at(self, t: float) -> float:
        """The cycle at a moment.

        Parameters
        ----------
        t : float
            A time from the clock's ``now``.

        Returns
        -------
        float
            The position in cycles.
        """
        return self._c0 + (t - self._t0) * self.cps

    def time_at(self, cycle: float) -> float:
        """The moment a cycle happens.

        Parameters
        ----------
        cycle : float
            A position in cycles.

        Returns
        -------
        float
            The time, on the clock's ``now`` scale.
        """
        return self._t0 + (cycle - self._c0) / self.cps

    def set_cps(self, cps: float) -> None:
        """Change the tempo without a jump in the position.

        Parameters
        ----------
        cps : float
            The new cycles per second.
        """
        t = self.now()
        self._c0 = self.cycle_at(t)
        self._t0 = t
        self.cps = float(cps)

    def align(self, cycle: float, cps: float | None = None) -> None:
        """Make the clock read a given cycle right now (used to line up with an outside clock such as Ableton Link).

        Parameters
        ----------
        cycle : float
            The cycle that it should be at this moment.
        cps : float, optional
            A new tempo; the old one stays when omitted.
        """
        self._t0 = self.now()
        self._c0 = float(cycle)
        if cps is not None:
            self.cps = float(cps)


@dataclass
class SchedEvent:
    """One note on its way to a sink.

    Attributes
    ----------
    time : float
        When it should sound, on the clock's time scale (``time.perf_counter`` seconds).
    cycle : float
        The cycle position of its onset in the song.
    duration : float
        Its length in seconds.
    cps : float
        The tempo when it was scheduled.
    value : object
        The event's value, usually a dict of controls.
    channel : str
        The track name (``"d1"``).
    context : tuple
        Where in the song's text the note was written (see :attr:`~pytidal.pattern.Event.context`).
    """
    time: float       # perf_counter seconds when the event should sound
    cycle: float      # cycle position of the onset
    duration: float   # seconds
    cps: float
    value: Any
    channel: str
    context: tuple = ()   # where in the song's text the note was written (see Event.context)


class PrintSink:
    """A sink that prints every event, for looking at what a song plays.

    Parameters
    ----------
    out : callable, default print
        Called with each line of text.
    """
    def __init__(self, out=print):
        self.out = out

    def handle(self, ev: SchedEvent) -> None:
        """Print one event.

        Parameters
        ----------
        ev : SchedEvent
            The event.
        """
        self.out(f"{ev.cycle:9.3f}  {ev.channel:<4} {ev.value}")


class ListSink:
    """A sink that collects the events in a list (handy in tests).

    Attributes
    ----------
    events : list of SchedEvent
        Everything received so far.
    """

    def __init__(self):
        self.events: list[SchedEvent] = []

    def handle(self, ev: SchedEvent) -> None:
        """Remember one event.

        Parameters
        ----------
        ev : SchedEvent
            The event.
        """
        self.events.append(ev)


class Scheduler:
    """Plays patterns in real time: tracks, transport and song structure.

    Parameters
    ----------
    sink : object
        Where events go: something with ``handle(event)``. If it has ``hush()``, ``stop_all()`` or ``set_silenced(names)``
        they are used to silence sound at once; a ``lookahead`` attribute sets the default look-ahead.
    cps : float, default 0.5
        The tempo in cycles per second.
    lookahead : float, optional
        How many seconds ahead events are sent (the sink's ``lookahead`` or 0.1).
    interval : float, default 0.02
        Seconds between ticks of the background thread.
    clock : Clock, optional
        A clock to use instead of a new one (tests pass a fake).
    on_error : callable, optional
        ``on_error(track name, exception)``, called when a pattern or the sink fails; by default the error is printed.
        A failing pattern never stops the clock.

    Attributes
    ----------
    patterns : dict
        ``{track name: Pattern}``.
    muted, soloed : set of str
        The muted and soloed tracks.
    marks : dict
        ``{section name: first cycle}`` from :func:`~pytidal.pattern.arrange`.
    length : Fraction or None
        The song loops after this many cycles.
    loop_start : Fraction or None
        ... back to this cycle (``None`` means the start).
    paused : bool
        Whether the song is held.
    version : int
        Bumped whenever a pattern changes (a viewer redraws on it).
    listeners : list of callable
        Functions called with every :class:`SchedEvent` as it is sent.

    See Also
    --------
    pytidal.repl.build_namespace : the names (``d1``, ``hush``, ``mute``, ...) a song file uses are methods of this class.
    """
    def __init__(self, sink, cps: float = 0.5, lookahead: float | None = None, interval: float = 0.02,
                 clock: Clock | None = None, on_error: Callable | None = None):
        self.sink = sink
        self.clock = clock or Clock(cps)
        # sinks that synthesise audio ask for more look-ahead through a `lookahead` attribute
        self.lookahead = lookahead if lookahead is not None else getattr(sink, "lookahead", 0.1)
        self.interval = interval
        self.on_error = on_error or (lambda name, exc: print(f"[{name}] error: {exc!r}"))
        self.patterns: dict[str, Pattern] = {}
        self.muted: set[str] = set()
        self.soloed: set[str] = set()
        # song structure: named sections (from arrange) and the playhead
        self.marks: dict[str, Fraction] = {}      # section name -> first cycle
        self.length: Fraction | None = None       # the song loops after this many cycles
        self.loop_start: Fraction | None = None   # ...back to this cycle (None: back to the start)
        self._offset = Fraction(0)                # pattern time = clock cycle + _offset (changes at every jump)
        # (clock cycle from which an offset applies, offset): jumps are planned a look-ahead early, so
        # "where are we now?" has to use the offset that was in force at this very moment
        self._offsets: list = [(Fraction(-10**9), Fraction(0))]
        self._tick_lock = threading.Lock()        # a pause waits for the tick that is running, so nothing leaks out after it
        self.listeners: list = []                 # functions called with every SchedEvent as it is sent (a GUI's highlights)
        self.link = None                          # a LinkSync, when the song follows an Ableton Link session
        self.paused = False                       # transport: the song is held at _paused_at
        self._paused_at = Fraction(0)
        self.version = 0                          # bumped whenever a pattern changes (a GUI redraws on it)
        self._jump: tuple | None = None           # (target pattern time, "bar"/"now"/"section", label)
        self._loop: tuple | None = None           # (first cycle, end cycle) of the section being repeated
        self._lock = threading.Lock()
        self._last = F(self.clock.cycle_at(self.clock.now()))
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # ---- control --------------------------------------------------------------------
    def set(self, name: str, pattern) -> None:
        """Set what a track plays.

        Parameters
        ----------
        name : str
            The track name, for example ``"d1"``.
        pattern : Pattern or str
            The pattern (a string is read as mini-notation). It takes effect on the next tick, so a change is heard at once.
            A pattern made by ``arrange`` also registers its sections and length.
        """
        pat = reify(pattern)
        with self._lock:
            self.patterns[name] = pat
            self.version += 1
        marks = getattr(pattern, "marks", None)          # sections named in arrange(...)
        if marks:
            self.add_marks(marks, getattr(pattern, "length", None))
        self.loop_start = getattr(pattern, "loop_start", None)   # arrange(..., loop_from=...): where the song repeats from

    def clear(self, name: str) -> None:
        """Remove a track.

        Parameters
        ----------
        name : str
            The track name; nothing happens if there is no such track.
        """
        with self._lock:
            self.patterns.pop(name, None)
            self.version += 1

    def hush(self) -> None:
        """Remove every track and silence the sink."""
        with self._lock:
            self.patterns.clear()
            self.version += 1
        hush = getattr(self.sink, "hush", None)
        if hush:
            hush()

    def set_cps(self, cps: float) -> None:
        """Change the tempo.

        Parameters
        ----------
        cps : float
            The new cycles per second; the position does not jump.
        """
        self.clock.set_cps(cps)

    # ---- mute / solo -------------------------------------------------------------------
    @staticmethod
    def _names(names) -> list[str]:
        """d1, "d1" and 1 all mean track d1."""
        out = []
        for n in names:
            if isinstance(n, (list, tuple, set)):
                out += Scheduler._names(n)
            elif isinstance(n, int):
                out.append(f"d{n}")
            else:
                out.append(str(n))
        return out

    def audible(self, name: str) -> bool:
        """Whether a track sounds.

        Parameters
        ----------
        name : str
            The track name.

        Returns
        -------
        bool
            ``True`` when the track is not muted and, if anything is soloed, is one of the soloed tracks.
        """
        return name not in self.muted and (not self.soloed or name in self.soloed)

    def _silencing_changed(self) -> None:
        """Tell the sink straight away, so notes already queued or ringing on those tracks stop too."""
        with self._lock:
            silent = {n for n in set(self.patterns) | self.muted | self.soloed if not self.audible(n)}
        hook = getattr(self.sink, "set_silenced", None)
        if hook:
            hook(silent)

    def mute(self, *names) -> None:
        """Silence tracks.

        Muting stops the track's notes and its sidechain ducking, as if it were not in the file.

        Parameters
        ----------
        *names : str or int
            Track names: ``mute("d3")``, ``mute("d3", "d4")`` or ``mute(3)``.
        """
        self.muted |= set(self._names(names))
        self._silencing_changed()

    def unmute(self, *names) -> None:
        """Bring tracks back.

        Parameters
        ----------
        *names : str or int
            The tracks to unmute; with no names, everything is unmuted.
        """
        if names:
            self.muted -= set(self._names(names))
        else:
            self.muted.clear()
        self._silencing_changed()

    def solo(self, *names) -> None:
        """Play only some tracks.

        Parameters
        ----------
        *names : str or int
            The tracks to hear (``solo("d1")``, ``solo("d1", "d2")``); this replaces any earlier solo.
        """
        self.soloed = set(self._names(names))
        self._silencing_changed()

    def unsolo(self) -> None:
        """Cancel the solo: every track that is not muted sounds again."""
        self.soloed.clear()
        self._silencing_changed()

    def tracks(self) -> str:
        """A short table of the tracks and whether each sounds.

        Returns
        -------
        str
            One line per track: ``playing``, ``muted``, ``solo`` or ``silent (another track is soloed)``.
        """
        names = sorted(set(self.patterns) | self.muted | self.soloed, key=lambda k: (len(k), k))
        if not names:
            return "(no tracks)"
        rows = []
        for n in names:
            state = "muted" if n in self.muted else ("solo" if n in self.soloed else
                                                     ("silent (another track is soloed)" if self.soloed else "playing"))
            rows.append(f"{n:<5} {state}{'' if n in self.patterns else '  (no pattern yet)'}")
        return "\n".join(rows)

    # ---- song structure: sections, goto, loop -------------------------------------------------
    def add_marks(self, marks: dict, length=None) -> None:
        """Remember named sections and the song length.

        Parameters
        ----------
        marks : dict
            ``{section name: first cycle}``.
        length : number, optional
            The song length in cycles; the longest length seen is kept.
        """
        for name, start in (marks or {}).items():
            self.marks[name] = F(start)
        if length:
            self.length = max(self.length or Fraction(0), F(length))

    def clear_marks(self) -> None:
        """Forget the sections, the length and any loop.

        Done before a song file is run again, so renamed sections do not pile up.
        """
        self.marks.clear()
        self.length = None
        self.loop_start = None
        self._loop = None

    def _sections(self) -> list:
        """[(name, start, end)] in song order; end is None when the song length is unknown."""
        ordered = sorted(self.marks.items(), key=lambda kv: kv[1])
        return [(name, start, ordered[i + 1][1] if i + 1 < len(ordered) else self.length)
                for i, (name, start) in enumerate(ordered)]

    def _song_pos(self, p: Fraction) -> tuple:
        """(first cycle of the current pass through the song, position inside it)."""
        if self.length and self.loop_start and p >= self.length:
            body = self.length - self.loop_start
            base = self.length - self.loop_start + ((p - self.length) // body) * body
            return base, p - base
        if self.length and not self.loop_start:
            base = (p // self.length) * self.length
            return base, p - base
        return Fraction(0), p

    def _song_positions(self, p: Fraction) -> list:
        """Like _song_pos, but at the exact seam between two passes it also offers "the very end of the
        previous pass", so a loop whose end is the end of the song is still seen as inside its section."""
        base, pos = self._song_pos(p)
        found = [(base, pos)]
        if self.length and not self.loop_start and pos == 0 and base > 0:
            found.append((base - self.length, self.length))
        elif self.length and self.loop_start and pos == self.loop_start and base > 0:
            found.append((base - (self.length - self.loop_start), self.length))
        return found

    def _section_at(self, pos: Fraction):
        found = None
        for sec in self._sections():
            if sec[1] <= pos:
                found = sec
        if found is not None and found[2] is not None and pos >= found[2]:
            return None
        return found

    # ---- transport: pause, resume, seek, rewind ---------------------------------------------------
    def pause(self) -> None:
        """Hold the song where it is.

        Nothing new is played, and everything already sounding or queued, reverb and echo tails included, is silenced (the sink's
        ``stop_all``, else its ``hush``).
        """
        with self._tick_lock:
            if self.paused:
                return
            self._paused_at = self.position()
            self.paused = True
            self._jump = None
            stop = getattr(self.sink, "stop_all", None) or getattr(self.sink, "hush", None)
            if stop:
                stop()                                # silence now: queued notes, notes being made, reverb and echo tails
            halt = getattr(self.sink, "transport_stop", None)
            if halt:
                halt()                                # a MIDI sink with clock on tells the other gear to stop too

    def resume(self, wall_cycle=None) -> None:
        """Carry on from the cycle where :meth:`pause` held the song.

        Parameters
        ----------
        wall_cycle : number, optional
            The clock cycle at which the song carries on (a moment a little ahead, for example the next bar of an Ableton
            Link session). By default it carries on at once, except that with Link the song waits for the next bar.
        """
        with self._tick_lock:
            if not self.paused:
                return
            if wall_cycle is None and self.link is not None:
                self.link.resume_at_next_bar()          # with Link, a restart waits for the next bar of the shared grid
                return
            now = self.clock.now()
            wall = F(self.clock.cycle_at(now))
            at = wall if wall_cycle is None else F(wall_cycle)
            self._offset = self._paused_at - at
            self._offsets.append((at, self._offset))
            self._last = max(at, wall)
            self.paused = False

    def seek(self, cycle) -> None:
        """Move the song to a cycle at once.

        A held song stays held, at the new place. Moving out of a looped section ends the loop.

        Parameters
        ----------
        cycle : number
            The cycle to go to.

        Raises
        ------
        ValueError
            If the cycle is negative.
        """
        cycle = F(cycle)
        if cycle < 0:
            raise ValueError("a cycle number cannot be negative")
        if self.paused:
            self._paused_at = cycle
            return
        if self._loop and not (self._loop[0] <= cycle < self._loop[1]):
            self._loop = None                     # moving out of a looped section ends the loop
        self._jump = (cycle, "now", f"cycle {float(cycle):g}")

    def rewind(self) -> None:
        """Stop: hold the song at its very beginning."""
        self.pause()
        self._paused_at = Fraction(0)

    def position(self, now: float | None = None) -> Fraction:
        """Where the music is, in cycles of the song (jumps included).

        Parameters
        ----------
        now : float, optional
            A time from the clock; the current time by default.

        Returns
        -------
        fractions.Fraction
            The position, or the place where the song is held when paused.
        """
        if self.paused:
            return self._paused_at
        now = self.clock.now() if now is None else now
        wall = F(self.clock.cycle_at(now))
        offset = self._offsets[0][1]
        for start, off in self._offsets:
            if start <= wall:
                offset = off
            else:
                break
        return wall + offset

    def where(self) -> str:
        """Say where the song is.

        Returns
        -------
        str
            One line: the cycle, the section and bar, and any queued jump or loop.
        """
        p = self.position()
        base, pos = self._song_pos(p)
        text = f"cycle {float(p):.2f}"
        sec = self._section_at(pos)
        if sec:
            name, start, end = sec
            text += f"  section '{name}' bar {int(pos - start) + 1}" + (f" of {int(end - start)}" if end is not None else "")
        if self._jump:
            text += f"  | jump to {self._jump[2]} queued (at the next {self._jump[1]})"
        if self._loop:
            text += "  | looping this section"
        return text

    def sections(self) -> str:
        """List the named sections.

        Returns
        -------
        str
            A table of the sections with an arrow at the current one, or a hint on how to name them.
        """
        secs = self._sections()
        if not secs:
            return "(no named sections: build the song with arrange((\"verse\", 8, pattern), ...))"
        pos = self._song_pos(self.position())[1]
        here = self._section_at(pos)
        rows = []
        for name, start, end in secs:
            size = f"  {float(end - start):g} bars" if end is not None else ""
            rows.append(f"{'>' if here and here[0] == name else ' '} {name:<14} from cycle {float(start):g}{size}")
        return "\n".join(rows)

    def _resolve(self, where) -> tuple:
        """What goto() means by `where`: (pattern time, label)."""
        if isinstance(where, str):
            key = where.strip()
            if key in self.marks:
                return self.marks[key], key
            secs = self._sections()
            if key in ("start", "begin"):
                return Fraction(0), "the start"
            if key in ("next", "prev", "again"):
                if not secs:
                    raise ValueError("there are no named sections to move between")
                pos = self._song_pos(self.position())[1]
                idx = max([i for i, sec in enumerate(secs) if sec[1] <= pos] or [0])
                idx = {"again": idx, "next": (idx + 1) % len(secs), "prev": (idx - 1) % len(secs)}[key]
                return secs[idx][1], secs[idx][0]
            known = ", ".join(self.marks) or "none yet: name them in arrange((\"verse\", 8, pattern), ...)"
            raise ValueError(f"no section called {key!r}; sections: {known}")
        cycle = F(where)
        if cycle < 0:
            raise ValueError("a cycle number cannot be negative")
        return cycle, f"cycle {float(cycle):g}"

    def goto(self, where, when: str = "bar") -> None:
        """Move the music to a section or cycle without stopping the clock.

        Parameters
        ----------
        where : str or number
            A section name (``"chorus"``), ``"start"``, ``"next"``, ``"prev"``, ``"again"`` (restart this section) or a cycle
            number.
        when : {'bar', 'section', 'now'}, default 'bar'
            ``"bar"`` jumps at the next cycle boundary, ``"section"`` when the current section ends, ``"now"`` as soon as
            possible (the notes already queued still sound).

        Raises
        ------
        ValueError
            If ``when`` is not one of the three words, the section is unknown, or the cycle is negative.
        """
        if when not in ("bar", "now", "section"):
            raise ValueError("when must be 'bar', 'section' or 'now'")
        target, label = self._resolve(where)
        if self._loop and not (self._loop[0] <= target < self._loop[1]):
            self._loop = None                         # jumping out of a looped section ends the loop
        self._jump = (target, when, label)

    def loop(self, name: str | None = None, when: str = "bar") -> None:
        """Repeat a section until :meth:`unloop`.

        Parameters
        ----------
        name : str, optional
            The section to repeat; by default the section the song is in.
        when : {'bar', 'section', 'now'}, default 'bar'
            When to jump into the section if the song is not already in it (see :meth:`goto`).

        Raises
        ------
        ValueError
            If the section is unknown, the song is not inside a named section, or the song length is not known.
        """
        secs = self._sections()
        pos = self._song_pos(self.position())[1]
        if name is None:
            sec = self._section_at(pos)
            if sec is None:
                raise ValueError("not inside a named section: say which one, loop('chorus')")
        else:
            matches = [s for s in secs if s[0] == name]
            if not matches:
                raise ValueError(f"no section called {name!r}; sections: {', '.join(self.marks) or 'none'}")
            sec = matches[0]
        label, start, end = sec
        if end is None:
            raise ValueError("looping needs the song length: build the song with arrange(...)")
        self._loop = (start, end)
        if not (start <= pos < end):
            self.goto(label, when)

    def loop_region(self, start, end, when: str = "bar") -> None:
        """Repeat any stretch of the song, named or not, until :meth:`unloop`.

        Parameters
        ----------
        start, end : number
            The first cycle and the cycle where the stretch ends (it is repeated from ``end`` back to ``start``).
        when : {'bar', 'section', 'now'}, default 'bar'
            When to jump into the stretch if the song is not already inside it (see :meth:`goto`).

        Raises
        ------
        ValueError
            If ``start`` is negative or ``end`` is not after ``start``.

        Examples
        --------
        >>> from pytidal import ListSink, Scheduler
        >>> sched = Scheduler(ListSink())
        >>> sched.loop_region(4, 8)
        >>> sched.loop_range()
        (Fraction(4, 1), Fraction(8, 1))
        """
        start, end = F(start), F(end)
        if start < 0 or end <= start:
            raise ValueError("a loop needs a start of 0 or more and an end after it")
        self._loop = (start, end)
        pos = self._song_pos(self.position())[1]
        if not (start <= pos < end):
            self.goto(start, when)

    def loop_range(self):
        """The stretch that is being repeated.

        Returns
        -------
        tuple or None
            ``(first cycle, end cycle)`` as fractions, or ``None`` when nothing is looped.
        """
        return self._loop

    def unloop(self) -> None:
        """Stop repeating a section."""
        self._loop = None

    def _section_boundary(self, p: Fraction) -> Fraction:
        """The first section boundary at or after pattern time p (the end of the current section)."""
        base, pos = self._song_pos(p)
        points = sorted(set(self.marks.values()) | ({self.length} if self.length else set()))
        for point in points:
            if point >= pos:
                return base + point
        return Fraction(math.ceil(p))

    def _plan(self, cur: Fraction, end: Fraction):
        """The next playhead jump inside [cur, end) as (clock cycle, new pattern time), or None."""
        p = cur + self._offset
        if self._jump is not None:
            target, when, _ = self._jump
            if when == "now":
                boundary = p
            elif when == "section":
                boundary = self._section_boundary(p)
            else:
                boundary = Fraction(math.ceil(p))
            at = boundary - self._offset
            if at < end:
                self._jump = None
                return at, target
            return None
        if self._loop is not None:
            start, stop = self._loop
            for base, pos in self._song_positions(p):
                if start <= pos <= stop:
                    at = base + stop - self._offset
                    if at < end:
                        return at, start
                    break
        return None

    # ---- ticking ----------------------------------------------------------------------
    def tick(self, now: float | None = None) -> int:
        """Send everything that is due.

        Asks every audible track for the events from the last tick up to ``now + lookahead`` and passes their onsets to the sink,
        splitting the window wherever the song jumps.

        Parameters
        ----------
        now : float, optional
            A time from the clock; the current time by default.

        Returns
        -------
        int
            The number of events sent.
        """
        with self._tick_lock:
            return self._tick(now)

    def _tick(self, now: float | None = None) -> int:
        now = self.clock.now() if now is None else now
        if self.paused:
            return 0
        end = F(self.clock.cycle_at(now + self.lookahead))
        if end <= self._last:
            return 0
        # cut the window wherever the playhead jumps, so notes before a jump come from the old position
        # and notes after it from the new one, exactly, whatever the window size
        segments, cur = [], self._last
        for _ in range(64):
            plan = self._plan(cur, end)
            if plan is None:
                break
            at, target = plan
            if at > cur:
                segments.append((cur, at, self._offset))
            self._offset = target - at
            self._offsets.append((at, self._offset))
            cur = at
        if cur < end:
            segments.append((cur, end, self._offset))
        self._last = end
        wall_now = F(self.clock.cycle_at(now))
        while len(self._offsets) > 1 and self._offsets[1][0] <= wall_now:
            self._offsets.pop(0)                  # jumps that are already behind us
        with self._lock:
            items = list(self.patterns.items())
        sent = 0
        if getattr(self.sink, "clock", False):
            self._send_clock(segments)
        for a, b, offset in segments:
            span = Span(a + offset, b + offset)
            for name, pat in items:
                if not self.audible(name):
                    continue
                try:
                    events = pat.query(span)
                except Exception as exc:  # a broken pattern must not kill the clock
                    self.on_error(name, exc)
                    continue
                events = [e for e in events if e.whole is not None and e.has_onset()]
                for e in sorted(events, key=lambda e: e.whole.begin):
                    onset = float(e.whole.begin)                       # where it is in the song
                    wall = float(e.whole.begin - offset)               # where it falls on the clock
                    dur = float(e.whole.end - e.whole.begin) / self.clock.cps
                    try:
                        sched_event = SchedEvent(self.clock.time_at(wall), onset, dur, self.clock.cps, e.value, name,
                                                 e.context)
                        self.sink.handle(sched_event)
                        sent += 1
                    except Exception as exc:
                        self.on_error(name, exc)
                        continue
                    for listener in self.listeners:
                        try:
                            listener(sched_event)
                        except Exception:                      # noqa: BLE001 (a viewer must never stop the music)
                            pass
        return sent

    def _send_clock(self, segments) -> None:
        """Hand a sink that sends MIDI clock the pulses that fall in these stretches (96 to a cycle, on the song's own grid).

        Pulses are counted in song cycles, so they stay in step across tempo changes and jumps; the first pulse after a
        jump also sends the new song position.
        """
        per = getattr(self.sink, "CLOCK_PER_CYCLE", 96)
        for index, (a, b, offset) in enumerate(segments):
            lo, hi = a + offset, b + offset
            k = -((-lo * per) // 1)                        # the first pulse at or after lo
            if k >= hi * per:
                continue
            if index and hasattr(self.sink, "song_position"):
                self.sink.song_position(self.clock.time_at(float(k / per - offset)), int(k))
            while k < hi * per:
                self.sink.clock_pulse(self.clock.time_at(float(k / per - offset)), int(k))
                k += 1

    def start(self) -> None:
        """Start the background thread that calls :meth:`tick` every ``interval`` seconds."""
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._last = F(self.clock.cycle_at(self.clock.now()))

        def run():
            while not self._stop.is_set():
                self.tick()
                time.sleep(self.interval)

        self._thread = threading.Thread(target=run, name="pytidal-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the background thread."""
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)
