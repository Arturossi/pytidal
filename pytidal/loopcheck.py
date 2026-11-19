"""Check how well a rendered loop joins up with itself when it repeats.

:func:`check_loop` looks at the seam (the last sample followed by the first) for two things a listener hears: a *click*
(a jump between the two samples much bigger than the steps around it) and a *level jump* (the sound just after the
seam much louder or quieter than just before). They are plain measurements on the samples, nothing more.

Examples
--------
>>> import numpy as np
>>> from pytidal.loopcheck import check_loop
>>> t = np.arange(44100) / 44100
>>> check_loop(np.sin(2 * np.pi * 441 * t), 44100).ok       # a whole number of periods: it joins up
True
>>> check_loop(np.linspace(-1, 1, 44100), 44100).click      # a ramp ends high and starts low: a click
True
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

WINDOW = 0.05          # seconds looked at on each side of the seam
CLICK_RATIO = 4.0      # a seam step this many times the usual step is a click ...
CLICK_FLOOR = 0.005    # ... unless it is too small to hear
LEVEL_DB = 6.0         # level difference across the seam that sounds like a jump
SILENCE_DB = -60.0     # quieter than this counts as silence on that side


@dataclass
class SeamReport:
    """What :func:`check_loop` found at the seam of a loop.

    Attributes
    ----------
    jump : float
        The size of the step across the seam (the largest over the channels).
    usual_step : float
        The typical step between neighbouring samples near the seam.
    ratio : float
        ``jump / usual_step``.
    before_db, after_db : float
        The level of the last and the first 50 ms, in dB.
    click : bool
        Whether the step across the seam is much bigger than usual (and big enough to hear).
    level_jump : bool
        Whether the level changes by more than 6 dB across the seam.
    """
    jump: float            # size of the step across the seam (largest over the channels)
    usual_step: float      # typical step between neighbouring samples near the seam
    ratio: float           # jump / usual_step
    before_db: float       # level of the last WINDOW seconds
    after_db: float        # level of the first WINDOW seconds
    click: bool
    level_jump: bool

    @property
    def ok(self) -> bool:
        """Whether the seam is clean: no click and no level jump."""
        return not (self.click or self.level_jump)

    def describe(self) -> str:
        """Describe the result in one sentence for a log.

        Returns
        -------
        str
            ``"seam ok (...)"`` or ``"seam problem: ..."`` naming what is wrong.
        """
        if self.ok:
            return f"seam ok (step x{self.ratio:.1f} the usual, level {self.before_db:.1f} -> {self.after_db:.1f} dB)"
        issues = []
        if self.click:
            issues.append(f"click: the step across the seam is {self.ratio:.1f}x the usual one")
        if self.level_jump:
            issues.append(f"level jump: {self.before_db:.1f} dB before the seam, {self.after_db:.1f} dB after")
        return "seam problem: " + "; ".join(issues)


def _db(x: np.ndarray) -> float:
    r = float(np.sqrt(np.mean(np.square(x, dtype=np.float64)))) if x.size else 0.0
    return 20 * math.log10(r) if r > 0 else -200.0


def check_loop(audio, sr: int) -> SeamReport:
    """Measure the join between the end and the start of a loop.

    Parameters
    ----------
    audio : array_like
        The samples: a 1-D array (mono) or ``(samples, channels)``.
    sr : int
        The sample rate in hertz; the 50 ms looked at on each side of the seam depends on it.

    Returns
    -------
    SeamReport
        The measurements and the verdicts.

    Raises
    ------
    ValueError
        If the loop is too short to check.
    """
    a = np.asarray(audio, dtype=np.float64)
    if a.ndim == 1:
        a = a[:, None]
    n = min(max(int(WINDOW * sr), 8), len(a) // 2)
    if n < 2:
        raise ValueError("the loop is too short to check")
    jump = float(np.max(np.abs(a[0] - a[-1])))
    near = np.concatenate([a[-n:], a[:n]])                        # the stretch around the seam, as it plays
    steps = np.abs(np.diff(near, axis=0))
    steps = np.delete(steps, n - 1, axis=0)                       # without the seam step itself
    usual = float(np.sqrt(np.mean(np.square(steps)))) if steps.size else 0.0
    ratio = jump / usual if usual > 0 else (math.inf if jump > 0 else 0.0)
    before, after = _db(a[-n:]), _db(a[:n])
    quiet = before < SILENCE_DB and after < SILENCE_DB
    click = jump > CLICK_FLOOR and ratio > CLICK_RATIO
    level = (not quiet) and abs(before - after) > LEVEL_DB
    return SeamReport(jump, usual, ratio, before, after, click, level)
