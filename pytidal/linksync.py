"""Ableton Link: play in time with other Link programs (Ableton Live, Traktor, Max, other pytidal sessions, ...).

Link shares a tempo and a beat grid between programs on the same network, without a leader. This module joins that session:
the song's tempo follows the shared tempo (and a tempo you set here is shared back), the song starts on the next bar of the
shared grid, and the clock is nudged smoothly so the beats stay together. One cycle is one bar of 4 beats, so
``bpm = cps x 240`` as everywhere else in pytidal.

It needs the optional package ``LinkPython-extern`` (``pip install LinkPython-extern``), which wraps Ableton's Link library.
"""
from __future__ import annotations

import math
import threading
import time

#: Beats in a cycle, and so the Link "quantum": the song starts on a bar of the shared grid.
BEATS_PER_CYCLE = 4


class LinkSession:
    """The part of Ableton Link that pytidal uses (a thin wrapper, so tests can swap in a fake).

    Parameters
    ----------
    bpm : float
        The tempo to offer when this program starts the session; if others are already playing, theirs wins.

    Raises
    ------
    RuntimeError
        If the ``LinkPython-extern`` package is not installed.
    """

    def __init__(self, bpm: float):
        try:
            import link
        except ImportError as err:
            raise RuntimeError("Ableton Link needs the LinkPython-extern package (pip install LinkPython-extern)") from err
        self._link = link.Link(float(bpm))
        self._link.enabled = True

    def read(self) -> tuple:
        """Where the shared grid is now.

        Returns
        -------
        tuple of float
            ``(beat, bpm)``: the position on the shared beat grid, counted in beats, and the shared tempo.
        """
        state = self._link.captureAppSessionState()
        micros = self._link.clock().micros()
        return state.beatAtTime(micros, BEATS_PER_CYCLE), state.tempo()

    def set_tempo(self, bpm: float) -> None:
        """Change the shared tempo for everybody in the session.

        Parameters
        ----------
        bpm : float
            The new tempo in beats per minute.
        """
        state = self._link.captureAppSessionState()
        state.setTempo(float(bpm), self._link.clock().micros())
        self._link.commitAppSessionState(state)

    def peers(self) -> int:
        """How many other programs are in the session.

        Returns
        -------
        int
            The number of other programs sharing the tempo.
        """
        return int(self._link.numPeers())

    def close(self) -> None:
        """Leave the session."""
        self._link.enabled = False


class LinkSync:
    """Keep a scheduler in step with an Ableton Link session.

    Parameters
    ----------
    scheduler : Scheduler
        The song to steer. It is held until the next bar of the shared grid, and afterwards a press on Play also waits for
        the next bar.
    session : object, optional
        Something with ``read() -> (beat, bpm)``, ``set_tempo(bpm)``, ``peers()`` and ``close()``; tests pass a fake. By
        default the real Link library is used.
    interval : float, default 0.005
        How often, in seconds, the shared grid is read.
    gain : float, default 0.5
        How hard a gap between the song's beat and the shared beat is pulled back: the tempo is changed by ``gain`` cycles
        per second for each cycle of error, so a gap closes in about ``1 / gain`` seconds, without a jump.

    Raises
    ------
    RuntimeError
        If the real library is wanted and not installed.

    Notes
    -----
    Start and stop are not shared (Link's optional start/stop sync): each program starts on a bar of its own accord.
    """

    #: Gaps smaller than this (in cycles, about a millisecond) are not worth correcting.
    DEADBAND = 0.0005

    def __init__(self, scheduler, session=None, interval: float = 0.005, gain: float = 0.5):
        self.scheduler = scheduler
        self.session = session or LinkSession(scheduler.clock.cps * 240.0)
        self.interval = interval
        self.gain = gain
        self._pending = None                       # the cycle of the bar the song starts on, once it is due
        self._applied = None                       # the tempo this object last gave the clock
        self._lock = threading.Lock()
        self._stop = threading.Event()
        beat, bpm = self.session.read()
        scheduler.clock.align(beat / BEATS_PER_CYCLE, bpm / 240.0)
        self._applied = scheduler.clock.cps
        scheduler.link = self
        scheduler.rewind()                         # held at the start until the next bar of the shared grid
        self.resume_at_next_bar()
        self._thread = threading.Thread(target=self._run, name="pytidal-link", daemon=True)
        self._thread.start()

    @property
    def peers(self) -> int:
        """How many other programs are in the Link session."""
        return self.session.peers()

    def resume_at_next_bar(self) -> None:
        """Start (or restart) the song on the next bar of the shared grid."""
        beat, _ = self.session.read()
        with self._lock:
            self._pending = math.floor(beat / BEATS_PER_CYCLE) + 1

    def poll(self) -> None:
        """Read the shared grid once and follow it (the background thread calls this every ``interval`` seconds)."""
        sched = self.scheduler
        clock = sched.clock
        if self._applied is not None and abs(clock.cps - self._applied) > 1e-9:
            self.session.set_tempo(clock.cps * 240.0)              # the tempo was changed here: share it
        beat, bpm = self.session.read()
        cycle, cps = beat / BEATS_PER_CYCLE, bpm / 240.0
        now = clock.now()
        if sched.paused:
            clock.align(cycle, cps)                                # nothing is playing: just line the clock up
        else:
            err = cycle - clock.cycle_at(now)
            if abs(err) < self.DEADBAND:
                target = cps
            else:
                target = min(max(cps + self.gain * err, cps * 0.9), cps * 1.1)
            clock.set_cps(target)                                  # a smooth nudge, never a jump
        self._applied = clock.cps
        with self._lock:
            due = self._pending is not None and cycle >= self._pending - sched.lookahead * clock.cps
            bar, self._pending = (self._pending, None) if due else (None, self._pending)
        if due:
            sched.resume(wall_cycle=bar)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.poll()
            except Exception:                                      # noqa: BLE001 (a hiccup must not stop the clock)
                pass
            time.sleep(self.interval)

    def close(self) -> None:
        """Leave the Link session and let the scheduler run on its own again."""
        self._stop.set()
        self._thread.join(timeout=1)
        if self.scheduler.link is self:
            self.scheduler.link = None
        try:
            self.session.close()
        except Exception:                                          # noqa: BLE001
            pass
