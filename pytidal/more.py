"""Extra pattern functions.

Every function here is written from its *documented behaviour* (what it does to a pattern), with an
implementation designed independently, not translated from any other project's source.
See docs/PROVENANCE.md for what each one is based on.
"""
from __future__ import annotations

import math
import operator
import re
from fractions import Fraction

from .pattern import (Event, Pattern, Span, F, _patternify, _time_to_rand, choose_in_with, fastcat,
                      pure, rand, reify, sam, signal, silence, slowcat, stack, timecat)


# ---- helper: move discrete events in time ---------------------------------------------------------------
def _shift_events(pat: Pattern, delta_of, lo: Fraction, hi: Fraction) -> Pattern:
    """Shift each discrete event by delta_of(whole), where lo <= delta <= hi. Continuous events pass through."""

    def query(span):
        out = [e for e in pat.query(span) if e.whole is None]
        for ev in pat.query(Span(span.begin - hi, span.end - lo)):
            if ev.whole is None:
                continue
            d = delta_of(ev.whole)
            part = Span(ev.part.begin + d, ev.part.end + d).subspan(span)
            if part is None:
                continue
            out.append(Event(Span(ev.whole.begin + d, ev.whole.end + d), part, ev.value, ev.context))
        return out

    return Pattern(query)


# ---- structure -------------------------------------------------------------------------------------------
def run(n) -> Pattern:
    """The numbers from 0 up to (not including) ``n``, as a sequence.

    Parameters
    ----------
    n : int, str or Pattern
        How many numbers.

    Returns
    -------
    Pattern
        ``run(4)`` is the sequence ``0 1 2 3`` in one cycle.

    Examples
    --------
    >>> from pytidal import run
    >>> [e.value for e in run(4).first_cycle()]
    [0, 1, 2, 3]
    """
    return reify(n).fmap(lambda k: fastcat(*[pure(i) for i in range(int(k))])).inner_join()


def _swing_by(self, amount, n):
    """Cut each cycle into n slices; delay events starting in the second half of a slice by
    `amount` of a slice."""
    amount, n = F(amount), F(n)
    size = 1 / n
    delay = amount * size

    def delta(whole):
        return delay if (whole.begin % size) / size >= Fraction(1, 2) else Fraction(0)

    return _shift_events(self, delta, min(delay, Fraction(0)), max(delay, Fraction(0)))


def _swing(self, n):
    return self.swing_by(Fraction(1, 3), n)


def _rolled_by(self, t):
    """Stagger chord notes (events sharing a whole) so they start one after another, spread over the
    fraction `t` of the chord's length. Notes roll in written order; negative t rolls the other way."""
    t = F(t)

    def query(span):
        groups: dict = {}
        for i, e in enumerate(self.query(span)):
            groups.setdefault(e.whole if e.whole is not None else ("solo", i), []).append(e)
        out = []
        for key, grp in groups.items():
            whole = grp[0].whole
            if whole is None or len(grp) == 1 or t == 0:
                out.extend(grp)
                continue
            step = abs(t) * (whole.end - whole.begin) / len(grp)
            for i, e in enumerate(grp):
                rank = i if t > 0 else len(grp) - 1 - i
                new_whole = Span(whole.begin + rank * step, whole.end)
                part = e.part.subspan(new_whole)
                if part is not None:
                    out.append(Event(new_whole, part, e.value, e.context))
        return out

    return Pattern(query)


def _rolled(self):
    return self.rolled_by(Fraction(1, 4))


def _press_by(self, t):
    """Start each event `t` of the way through its own length (it still ends where it did)."""
    t = F(t)
    return Pattern(lambda span: [
        Event(w, p, e.value, e.context)
        for e in self.query(span)
        for w in [Span(e.whole.begin + t * (e.whole.end - e.whole.begin), e.whole.end) if e.whole else None]
        for p in [e.part if w is None else e.part.subspan(w)]
        if p is not None
    ])


def _press(self):
    return self.press_by(Fraction(1, 2))


def _linger(self, t):
    """Each cycle, repeat its first fraction `t` to fill the cycle (negative t repeats the last part)."""
    t = F(t)
    if t == 0:
        return silence
    size = abs(t)
    source_offset = Fraction(0) if t > 0 else 1 - size
    reps = math.ceil(1 / size)
    pat = self

    def query(span):
        c = sam(span.begin)
        out = []
        for k in range(reps):
            window = Span(c + k * size, min(c + (k + 1) * size, c + 1))
            q = span.subspan(window)
            if q is None:
                continue
            shift = k * size - source_offset  # output time = source time + shift
            for ev in pat.query(Span(q.begin - shift, q.end - shift)):
                out.append(ev.with_span(lambda s, sh=shift: s.with_time(lambda x: x + sh)))
        return out

    return Pattern(query).split_queries()


def _rot(self, n):
    """Shift the values n steps to the left among the events that start in each cycle; the
    rhythm stays the same."""
    n = int(n)
    pat = self

    def query(span):
        c = sam(span.begin)
        evs = pat.query(Span(c, c + 1))
        starts = sorted((i for i, e in enumerate(evs) if e.whole is not None and e.has_onset()),
                        key=lambda i: (evs[i].whole.begin, i))
        if starts:
            vals = [(evs[i].value, evs[i].context) for i in starts]
            k = n % len(vals)
            vals = vals[k:] + vals[:k]
            for i, (v, c) in zip(starts, vals):
                evs[i] = Event(evs[i].whole, evs[i].part, v, c)
        out = []
        for e in evs:
            part = e.part.subspan(span)
            if part is not None:
                out.append(Event(e.whole, part, e.value, e.context))
        return out

    return Pattern(query).split_queries()


def _zoom(self, begin, end):
    """Play only the part of each cycle between begin and end (as fractions of a cycle), stretched
    to fill the whole cycle."""
    b, e = F(begin), F(end)
    d = e - b
    if d <= 0:
        return silence
    pat = self

    def query(span):
        c = sam(span.begin)
        src = Span(c + b + (span.begin - c) * d, c + b + (span.end - c) * d)
        back = lambda t: c + (t - c - b) / d
        return [ev.with_span(lambda s: Span(back(s.begin), back(s.end))) for ev in pat.query(src)]

    return Pattern(query).split_queries()


def _bite(self, n, indices):
    """Cut each cycle into n parts and play them in the order given by the index pattern, each
    squeezed into its step: p.bite(4, "0 2")."""
    n = int(n)
    return reify(indices).fmap(
        lambda i: self.zoom(Fraction(int(i) % n, n), Fraction(int(i) % n + 1, n))).squeeze_join()


def _stut_with(self, n, time, f):
    """Repeat the pattern, each repeat later than the last and changed once more by a function.

    This is Tidal's ``stutWith``: the first repeat is ``f(pattern.late(time))``, the second is ``f`` of the first one moved
    later again, and so on, so a function such as "a bit quieter" or "an octave up" builds up with every repeat. (Strudel's
    ``echoWith`` applies the function once to each repeat instead.)

    Parameters
    ----------
    n : int, str or Pattern
        How many copies there are in all, the original included; 1 or less gives the pattern unchanged.
    time : number, str or Pattern
        The gap between one copy and the next, in cycles (``0.125`` is an eighth of a cycle).
    f : callable
        Maps a pattern to a pattern, applied once more to each later copy.

    Returns
    -------
    Pattern
        The original with its changing echoes on top. Also available as ``echo_with`` and in camelCase as ``stutWith``.

    See Also
    --------
    Pattern.off, Pattern.superimpose, pytidal.controls.echo

    Examples
    --------
    >>> from pytidal import note
    >>> p = note("c3").stut_with(3, 0.25, lambda x: x.add(note(12)))
    >>> sorted((float(e.whole.begin), e.value["note"]) for e in p.first_cycle() if e.has_onset())
    [(0.0, 48), (0.25, 60), (0.5, 72)]
    """
    n = int(n)

    def build(count):
        if count <= 1:
            return self
        return stack(f(build(count - 1).late(time)), self)

    return build(n)


def _ply_with(self, n, f):
    """Like ply, but repetition k has f applied k times: p.ply_with(3, lambda x: x.mul(2))."""
    n = int(n)

    def expand(value):
        layers = [pure(value)]
        for _ in range(n - 1):
            layers.append(f(layers[-1]))
        return fastcat(*layers)

    return self.fmap(expand).squeeze_join()


def _brak(self):
    """Every other cycle, squash the pattern into the first half and push it back a quarter."""
    return self.when_cycle(lambda c: c % 2 == 1,
                           lambda p: fastcat(p, silence).late(Fraction(1, 4)))


def _iter_back(self, n):
    n = int(n)
    if n == 0:
        return self
    return slowcat(*[self.late(Fraction(i, n)) for i in range(n)])


def _layer(self, *funcs):
    """Stack the results of several functions applied to this pattern."""
    return stack(*[f(self) for f in funcs])


def _inside(self, n, f):
    """Apply f to the pattern as though it were n times slower, then speed it back up."""
    return f(self.slow(n)).fast(n)


def _outside(self, n, f):
    return self.inside(1 / F(n), f)


def _ribbon(self, start, length):
    """Loop `length` cycles of the pattern beginning at cycle `start`."""
    start, length = int(start), int(length)
    if length <= 0:
        return silence
    pat = self

    def query(span):
        c = math.floor(span.begin)
        shift = c - (start + c % length)  # output time = source time + shift
        return [e.with_span(lambda s: s.with_time(lambda x: x + shift))
                for e in pat.query(Span(span.begin - shift, span.end - shift))]

    return Pattern(query).split_queries()


def _euclid_legato(self, pulses, steps, rotation=0):
    """Euclidean rhythm where each pulse lasts until the next pulse (or the end of the cycle)."""
    from .pattern import bjorklund

    pulses, steps, rotation = int(pulses), int(steps), int(rotation)
    if steps <= 0 or pulses <= 0:
        return silence
    bits = bjorklund(pulses, steps)
    r = rotation % steps
    bits = bits[r:] + bits[:r]
    onsets = [i for i, b in enumerate(bits) if b]
    if not onsets:
        return silence
    parts = []
    if onsets[0] > 0:
        parts.append((onsets[0], silence))
    for j, start in enumerate(onsets):
        end = onsets[j + 1] if j + 1 < len(onsets) else steps
        parts.append((end - start, pure(True)))
    return self.struct(timecat(*parts))


def _hurry(self, factor):
    """Speed the pattern up and raise the playback speed by the same factor."""
    from .controls import as_params

    f = float(F(factor))

    def bump(v):
        d = as_params(v)
        return {**d, "speed": d.get("speed", 1.0) * f}

    return self.fast(factor).fmap(bump)


def _jux_by(self, amount, f):
    """Like jux, but with a narrower stereo spread: amount 1 = full left/right, 0 = centre."""
    amount = float(amount)
    return stack(self.pan(0.5 - amount / 2), f(self).pan(0.5 + amount / 2))


def _reflect_query(pat: Pattern, span: Span, b: Fraction, e: Fraction, sound: bool) -> list:
    """Events for `span` when the stretch [b, e) of the pattern is played backwards."""
    flip = b + e
    out = []
    if span.begin == span.end:  # zero-width query: decide by position only
        inside = Span(span.begin, span.end) if b <= span.begin < e else None
        outside = [] if inside else [span]
    else:
        lo, hi = max(span.begin, b), min(span.end, e)
        inside = Span(lo, hi) if lo < hi else None
        outside = []
        if span.begin < b:
            outside.append(Span(span.begin, min(span.end, b)))
        if span.end > e:
            outside.append(Span(max(span.begin, e), span.end))
    for piece in outside:
        out.extend(pat.query(piece))
    if inside is not None:
        mirror = lambda s: Span(flip - s.end, flip - s.begin)
        for ev in pat.query(mirror(inside)):
            value = ev.value
            if sound:
                from .controls import as_params

                value = {**as_params(value), "reverse": 1}
            out.append(Event(mirror(ev.whole) if ev.whole is not None else None, mirror(ev.part), value, ev.context))
    return out


def _rev_range(self, begin, end, sound=False, every=None):
    """Play the stretch of the track between `begin` and `end` (in cycles) backwards, from its end to
    its start, and leave everything else alone. Notes inside the stretch come out in reverse order.

    sound=True also plays each note's own sound backwards (a swell into the note's end, like a reverse
    cymbal). every=N repeats the effect on the same stretch of every N-cycle loop of the track, which
    is what you want for a looping arrange(...): rev_range(24, 32, every=40).
    """
    b, e = F(begin), F(end)
    if e <= b:
        return self
    pat = self
    if every is None:
        return Pattern(lambda span: _reflect_query(pat, span, b, e, bool(sound)))
    period = F(every)

    def query(span):
        if span.begin == span.end:
            k = math.floor(span.begin / period)
            return _reflect_query(pat, span, b + k * period, e + k * period, bool(sound))
        out = []
        start = span.begin
        while start < span.end:
            k = math.floor(start / period)
            stop = min(span.end, (k + 1) * period)
            out.extend(_reflect_query(pat, Span(start, stop), b + k * period, e + k * period, bool(sound)))
            start = stop
        return out

    return Pattern(query)


def _somecycles_by(self, probability, f):
    """Apply f to a random selection of whole cycles (deterministic per cycle)."""
    p = float(probability)
    return self.when_cycle(lambda c: _time_to_rand(c + 0.5) < p, f)


def _somecycles(self, f):
    return self.somecycles_by(0.5, f)


# ---- random and signals -----------------------------------------------------------------------------------
def randcat(*pats) -> Pattern:
    """Play one of several patterns each cycle, chosen at random.

    Parameters
    ----------
    *pats : Pattern or str
        The patterns to choose from.

    Returns
    -------
    Pattern
        A pattern that plays a different pick each cycle; the picks are the same every time the song plays.
    """
    return choose_in_with(rand.segment(1).early(Fraction(1, 7)), pats)


def choose_cycles(*xs) -> Pattern:
    """Play one of several things each cycle, chosen at random.

    Parameters
    ----------
    *xs : Pattern, str or object
        The things to choose from: patterns, mini-notation strings, or plain values.

    Returns
    -------
    Pattern
        One of them for the whole of each cycle. The picks are the same every time the song plays, and a different one can
        follow another or repeat. Also available as ``chooseCycles``.

    See Also
    --------
    randcat : the same idea with a different shuffle of the picks.
    pytidal.pattern.choose : a random value as often as you sample it.

    Examples
    --------
    >>> from pytidal import choose_cycles
    >>> p = choose_cycles("a b", "c d", "e f")
    >>> all(len(p.first_cycle(c)) == 2 for c in range(8))                 # each cycle plays one whole pattern
    True
    >>> picks = lambda: [p.first_cycle(c)[0].value for c in range(16)]
    >>> picks() == picks() and len(set(picks())) == 3                      # the same every time; all three get chosen
    True
    """
    return choose_in_with(rand.segment(1), xs)


chooseCycles = choose_cycles


def wchoose(*pairs) -> Pattern:
    """Pick values at random, with some more likely than others.

    Parameters
    ----------
    *pairs : tuple
        ``(value, weight)`` pairs: ``wchoose(("bd", 3), ("sn", 1))`` gives ``bd`` three times as often as ``sn``.

    Returns
    -------
    Pattern
        A continuous random choice; use :meth:`~pytidal.pattern.Pattern.segment` to say how often it is sampled.
    """
    values = [v for v, _ in pairs]
    weights = [float(w) for _, w in pairs]
    total = sum(weights)

    def pick(r):
        acc = 0.0
        for v, w in zip(values, weights):
            acc += w
            if r * total < acc:
                return v
        return values[-1]

    return rand.fmap(pick)


def _perlin_at(t: float) -> float:
    i = math.floor(t)
    a, b = _time_to_rand(float(i)), _time_to_rand(float(i + 1))
    x = (1 - math.cos(math.pi * (t - i))) / 2  # cosine interpolation between two random values
    return a + (b - a) * x


perlin = signal(_perlin_at)


# ---- fades and crossfaded loops ---------------------------------------------------------------------------
FADE_CURVES = ("linear", "equal_power", "smooth", "exponential")


def _curve(name: str):
    """Shape of a fade: a function from progress 0..1 to loudness 0..1."""
    if name == "linear":
        return lambda x: x
    if name in ("equal_power", "sine"):          # sin: the two halves of a crossfade then add up to constant power
        return lambda x: math.sin(x * math.pi / 2)
    if name in ("smooth", "cosine"):             # an S: gentle at both ends
        return lambda x: (1 - math.cos(math.pi * x)) / 2
    if name in ("exponential", "exp"):           # even steps in decibels over 60 dB
        return lambda x: (10 ** (3 * (x - 1)) - 0.001) / 0.999
    raise ValueError(f"unknown fade curve {name!r}; use one of: {', '.join(FADE_CURVES)}")


def _numbers_may_be_patterns(*names):
    """Let the named (numeric) arguments of a pattern method also be patterns or mini-notation strings:
    fade_in("<4 8>") fades over 4 cycles, then 8. Each value applies for the time it is in force."""
    import functools
    import inspect

    from .pattern import _patternifiable

    def decorate(fn):
        sig = inspect.signature(fn)

        @functools.wraps(fn)
        def wrapper(self, *args, **kwargs):
            bound = sig.bind(self, *args, **kwargs)
            bound.apply_defaults()
            values = dict(bound.arguments)
            live = [n for n in names if _patternifiable(values[n])]
            if not live:
                return fn(self, *args, **kwargs)
            combined = pure({})
            for n in live:
                combined = combined.app_both(reify(values[n]), lambda d, v, n=n: {**d, n: v})

            def build(chosen):
                return fn(**{**{k: v for k, v in values.items()}, **chosen})

            return combined.fmap(build).inner_join()

        return wrapper

    return decorate


def _clamp01(x) -> float:
    return float(min(max(x, 0), 1))


def _with_ramp(value, g0: float, g1: float):
    """The event's value with a gain ramp across the note (multiplied into any ramp already there)."""
    from .controls import as_params

    d = as_params(value)
    f0 = float(d.get("fadefrom", 1.0))
    f1 = float(d.get("fadeto", f0))
    return {**d, "fadefrom": f0 * g0, "fadeto": f1 * g1}


def _ramped(pat: Pattern, loudness, every=None) -> Pattern:
    """Give every note a gain ramp from loudness(its start) to loudness(its end); silent notes are dropped."""
    period = F(every) if every is not None else None

    def query(span):
        out = []
        for e in pat.query(span):
            if e.whole is None:
                out.append(e)
                continue
            begin = e.whole.begin % period if period else e.whole.begin
            g0, g1 = loudness(begin), loudness(begin + (e.whole.end - e.whole.begin))
            if g0 <= 0 and g1 <= 0:
                continue                                        # nothing left to hear
            out.append(e.with_value(lambda v, a=g0, b=g1: _with_ramp(v, a, b)))
        return out

    return Pattern(query)


@_numbers_may_be_patterns("cycles", "start")
def _fade_in(self, cycles, start=0, curve="linear", every=None):
    """Fade the pattern in over `cycles` cycles from cycle `start`: silent before `start`, full volume after.

    Each note gets a smooth gain ramp across its own length, so a long pad fades smoothly too. every=N repeats
    the fade at the start of each N-cycle stretch (for a looping song). curve: linear, equal_power, smooth or
    exponential. Put it after any speed change (fast, slow, ...): positions are those of the pattern as it is
    when fade_in is applied.
    """
    cycles, start, shape = F(cycles), F(start), _curve(curve)
    if cycles <= 0:
        raise ValueError("a fade needs a length above 0 cycles")
    return _ramped(self, lambda t: shape(_clamp01((t - start) / cycles)), every)


@_numbers_may_be_patterns("cycles", "end")
def _fade_out(self, cycles, end, curve="linear", every=None):
    """Fade the pattern out over the `cycles` cycles before cycle `end`: full volume until then, silent after.

    Same smooth per-note ramps and options as fade_in: fade_out(8, end=40) makes the last 8 bars of a 40-bar song
    die away; fade_out(8, end=40, every=40) does it on every loop.
    """
    cycles, end, shape = F(cycles), F(end), _curve(curve)
    if cycles <= 0:
        raise ValueError("a fade needs a length above 0 cycles")
    return _ramped(self, lambda t: shape(_clamp01((end - t) / cycles)), every)


@_numbers_may_be_patterns("length", "fade")
def _crossfade_loop(self, length, fade, curve="equal_power"):
    """Make the first `length` cycles of the pattern loop seamlessly by crossfading the seam.

    The pattern must also have material for `fade` cycles after `length` (the stretch that would have come next).
    Each pass of the loop then plays: the middle of the pattern as it is; the start of the pattern fading IN over
    the first `fade` cycles; and, on top of it, the material that follows the end fading OUT over the same
    cycles. The loop's last note therefore runs into the very notes that come after it, instead of jumping back
    to a start it has nothing to do with. fade must be between 0 and half the length. With the default
    equal_power curve the two halves keep a constant power; use linear for correlated material (a held pad).
    Play it as a loop with `--cycles <length> --loop`, which also wraps the reverb tails.
    """
    L, width, shape = F(length), F(fade), _curve(curve)
    if not 0 < width <= L / 2:
        raise ValueError("fade must be more than 0 and at most half the length of the loop")
    pat = self

    def clip(a, b, lo, hi):
        if a == b:
            return Span(a, b) if lo <= a < hi else None
        lo2, hi2 = max(a, lo), min(b, hi)
        return Span(lo2, hi2) if lo2 < hi2 else None

    def place(events, lo, hi, source_offset, base, fade_kind):
        """events of the source pattern whose start lies in [lo, hi), moved into this pass of the loop."""
        out = []
        for e in events:
            if e.whole is None or not (lo <= e.whole.begin < hi):
                continue
            local = e.whole.begin - source_offset                        # position inside the pass
            value = e.value
            if fade_kind is not None:
                u0 = _clamp01((local) / width)
                u1 = _clamp01((local + (e.whole.end - e.whole.begin)) / width)
                if fade_kind == "in":
                    g0, g1 = shape(u0), shape(u1)
                else:
                    g0, g1 = shape(1 - u0), shape(1 - u1)
                value = _with_ramp(value, g0, g1)
            delta = base - source_offset
            out.append(Event(Span(e.whole.begin + delta, e.whole.end + delta),
                             Span(e.part.begin + delta, e.part.end + delta), value, e.context))
        return out

    def query(span):
        out = []
        k = math.floor(span.begin / L)
        while True:
            base = k * L
            if base > span.end or (base == span.end and span.begin != span.end):
                break
            a, b = max(span.begin, base) - base, min(span.end, base + L) - base
            if span.begin != span.end and b <= a:
                k += 1
                continue
            q = clip(a, b, width, L)                                      # the middle, untouched
            if q is not None:
                out += place(pat.query(q), width, L, 0, base, None)
            q = clip(a, b, Fraction(0), width)                            # the start, fading in
            if q is not None:
                out += place(pat.query(q), Fraction(0), width, 0, base, "in")
                src = Span(q.begin + L, q.end + L)                        # what follows the end, fading out
                out += place(pat.query(src), L, L + width, L, base, "out")
            if span.begin == span.end:
                break
            k += 1
        return out

    return Pattern(query)


_OPERATORS = {
    "+": operator.add, "++": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv, "%": operator.mod,
}


def _op(self, symbol, other) -> Pattern:
    """Combine two patterns with one of Tidal's operators, written as a string.

    Tidal's ``#``, ``|+|``, ``|<`` and the rest cannot be written in Python (``#`` starts a comment), so they are named
    here instead. The bars say where the rhythm comes from: both bars (``"|+|"``) keep only where the two overlap, a bar on
    the left (``"|+"``) keeps this pattern's rhythm, a bar on the right (``"+|"``) keeps ``other``'s. The symbol in the
    middle says how the values meet: ``+ - * / % ++`` calculate, key by key for controls (``++`` joins text), ``<`` keeps
    the values from this pattern, ``>`` takes them from ``other``.

    Parameters
    ----------
    symbol : str
        One of ``#``, or ``|`` / nothing around ``+ - * / % ++ < >``, for example ``"|+|"``, ``"|<"``, ``"*|"``. ``#`` is
        the same as ``"|>"``; a bare ``"+"`` is the same as ``"|+|"``.
    other : Pattern, str or number
        The pattern to combine with.

    Returns
    -------
    Pattern
        The combined pattern. Controls are combined key by key, and a key only one side has is kept.

    Raises
    ------
    ValueError
        If the symbol is not one of the operators above.

    See Also
    --------
    Pattern.add, Pattern.sub, Pattern.mul : the same calculations with ``how='left'|'right'|'both'``.

    Examples
    --------
    >>> from pytidal import n, s
    >>> p = s("bd sn").op("#", n("1 2 3"))                      # the rhythm of the left, the values of both
    >>> sorted((str(e.whole.begin), e.value["s"], e.value["n"]) for e in p.first_cycle())
    [('0', 'bd', 1), ('0', 'bd', 2), ('1/2', 'sn', 2), ('1/2', 'sn', 3)]
    >>> q = n("1 2").op("|+|", n("10 20 30 40"))
    >>> sorted((str(e.whole.begin), e.value["n"]) for e in q.first_cycle())
    [('0', 11), ('1/2', 32), ('1/4', 21), ('3/4', 42)]
    >>> [e.value["n"] for e in n("1 2").op("|<", n("9")).first_cycle()]
    [1, 2]
    """
    m = re.fullmatch(r"(\|?)(\+\+|[-+*/%<>])(\|?)|#", str(symbol).strip())
    if not m:
        raise ValueError(f"unknown operator {symbol!r}: use # or one of + - * / % ++ < > with | on the side(s) that give the rhythm")
    if m.group(0) == "#":
        left, core, right = True, ">", False
    else:
        left, core, right = bool(m.group(1)), m.group(2), bool(m.group(3))
    how = "both" if left == right else ("left" if left else "right")
    if core in ("<", ">"):
        def pick(a, b):
            loser, winner = (b, a) if core == "<" else (a, b)
            if isinstance(a, dict) and isinstance(b, dict):
                return {**loser, **winner}
            return winner
        o = reify(other)
        return {"left": self.app_left, "right": self.app_right, "both": self.app_both}[how](o, pick)
    name = {"+": "add", "++": "add", "-": "sub", "*": "mul", "/": "div", "%": "mod"}[core]
    return getattr(self, name)(other, how=how)


def _keep_right(self, other) -> Pattern:
    """``self >> other``: Tidal's ``#``, this pattern's rhythm with the controls of ``other`` added (``other`` wins a clash)."""
    return _op(self, "#", other)


def _keep_left(self, other) -> Pattern:
    """``self << other``: Tidal's ``|<``, this pattern's rhythm, with ``other`` only adding controls this one lacks."""
    return _op(self, "|<", other)


def _install() -> None:
    methods = {
        "swing_by": _patternify(_swing_by), "swing": _patternify(_swing),
        "rolled_by": _patternify(_rolled_by), "rolled": _rolled,
        "press_by": _patternify(_press_by), "press": _press,
        "linger": _patternify(_linger), "rot": _patternify(_rot),
        "zoom": _zoom, "bite": _bite,  # `indices` is itself a pattern, so it must not be patternified
        "ply_with": _patternify(_ply_with), "brak": _brak,
        "iter_back": _patternify(_iter_back), "layer": _layer,
        "inside": _patternify(_inside), "outside": _patternify(_outside),
        "ribbon": _patternify(_ribbon), "euclid_legato": _patternify(_euclid_legato),
        "hurry": _patternify(_hurry), "jux_by": _jux_by,
        "somecycles_by": _patternify(_somecycles_by), "somecycles": _somecycles,
        "rev_range": _rev_range,
        "stut_with": _patternify(_stut_with), "echo_with": _patternify(_stut_with),
        "op": _op, "set": _keep_right, "__rshift__": _keep_right, "__lshift__": _keep_left,
        "fade_in": _fade_in, "fade_out": _fade_out, "crossfade_loop": _crossfade_loop,
    }
    for name, fn in methods.items():
        setattr(Pattern, name, fn)


_install()
