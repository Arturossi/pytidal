"""Pattern core: rational time, events and the pattern algebra (after Tidal / Strudel).

A :class:`Pattern` is a function from a time span (in cycles, as exact :class:`~fractions.Fraction` values) to a
list of :class:`Event` objects. Everything else (``fast``, ``slow``, ``every``, ``stack``, ...) is built by
transforming that function, so patterns are cheap to combine and can be queried for any stretch of time.

Examples
--------
>>> from pytidal import mini
>>> [e.value for e in mini("bd sn").first_cycle()]
['bd', 'sn']
>>> [e.value for e in mini("bd sn").fast(2).first_cycle()]
['bd', 'sn', 'bd', 'sn']
"""
from __future__ import annotations

import functools
import math
import operator
from fractions import Fraction
from typing import Any, Callable


def F(x) -> Fraction:
    """Convert a number to an exact :class:`~fractions.Fraction`.

    Parameters
    ----------
    x : int, float, str or Fraction
        The value. Floats are rounded to a denominator of at most one million, so ``0.1`` becomes ``1/10`` and not
        the long binary fraction.

    Returns
    -------
    fractions.Fraction
        The exact value.

    Examples
    --------
    >>> from pytidal.pattern import F
    >>> F(0.25)
    Fraction(1, 4)
    >>> F(0.1)
    Fraction(1, 10)
    """
    if type(x) is Fraction:                       # the common case, checked the cheapest way
        return x
    if isinstance(x, Fraction):
        return x
    if isinstance(x, bool):
        return Fraction(int(x))
    if isinstance(x, int):
        return Fraction(x)
    if isinstance(x, float):
        return Fraction(x).limit_denominator(1_000_000)
    return Fraction(x)


def sam(t) -> Fraction:
    """Start of the cycle that contains a time.

    Parameters
    ----------
    t : int, float or Fraction
        A time in cycles.

    Returns
    -------
    fractions.Fraction
        The largest whole number of cycles not after ``t``.

    Examples
    --------
    >>> from pytidal.pattern import sam
    >>> sam(2.75)
    Fraction(2, 1)
    """
    if type(t) is Fraction:
        return Fraction(t.numerator // t.denominator)
    return Fraction(math.floor(t))


class Span:
    """A half-open stretch of time ``[begin, end)``, measured in cycles.

    Parameters
    ----------
    begin, end : int, float or Fraction
        The ends of the span, converted with :func:`F`.

    Attributes
    ----------
    begin, end : fractions.Fraction
        The ends of the span.

    Examples
    --------
    >>> from pytidal.pattern import Span
    >>> Span(0, 1).width
    Fraction(1, 1)
    """

    __slots__ = ("begin", "end")

    def __init__(self, begin, end):
        self.begin = begin if type(begin) is Fraction else F(begin)
        self.end = end if type(end) is Fraction else F(end)

    def __eq__(self, other):
        return isinstance(other, Span) and self.begin == other.begin and self.end == other.end

    def __hash__(self):
        return hash((self.begin, self.end))

    def __repr__(self):
        return f"Span({self.begin}, {self.end})"

    @property
    def width(self) -> Fraction:
        """The length of the span in cycles (``end - begin``)."""
        return self.end - self.begin

    def span_cycles(self) -> list["Span"]:
        """Split the span into pieces that do not cross a cycle boundary.

        Returns
        -------
        list of Span
            One piece per cycle touched. A zero-width span comes back as itself.

        Examples
        --------
        >>> from pytidal.pattern import Span
        >>> Span(0.5, 2.25).span_cycles()
        [Span(1/2, 1), Span(1, 2), Span(2, 9/4)]
        """
        begin, end = self.begin, self.end
        if begin == end:
            return [self]
        first = begin.numerator // begin.denominator if type(begin) is Fraction else math.floor(begin)
        if end <= first + 1:                          # inside one cycle (spans are never changed in place, so self will do)
            return [self]
        out = []
        end_sam = sam(end)
        while end > begin:
            if sam(begin) == end_sam:
                out.append(Span(begin, end))
                break
            nxt = sam(begin) + 1
            out.append(Span(begin, nxt))
            begin = nxt
        return out

    def with_time(self, f: Callable) -> "Span":
        """Apply a function to both ends of the span.

        Parameters
        ----------
        f : callable
            Maps a time to a time.

        Returns
        -------
        Span
            A new span ``Span(f(begin), f(end))``.
        """
        return Span(f(self.begin), f(self.end))

    def sect(self, other: "Span") -> "Span":
        """Intersect with another span, without checking that they overlap.

        Parameters
        ----------
        other : Span
            The span to intersect with.

        Returns
        -------
        Span
            ``Span(max(begins), min(ends))``. If the spans do not overlap the result is reversed (``begin > end``); use
            :meth:`subspan` when that matters.
        """
        return _span(max(self.begin, other.begin), min(self.end, other.end))

    def subspan(self, other: "Span") -> "Span | None":
        """Intersect with another span, checking that they really overlap.

        Parameters
        ----------
        other : Span
            The span to intersect with.

        Returns
        -------
        Span or None
            The overlap, or ``None`` when the spans do not overlap (touching at one end does not count, unless one of
            them has no width).
        """
        b = max(self.begin, other.begin)
        e = min(self.end, other.end)
        if b > e:
            return None
        if b == e:
            if b == self.end and self.begin < self.end:
                return None
            if b == other.end and other.begin < other.end:
                return None
        return _span(b, e)


def _span(begin: Fraction, end: Fraction) -> Span:
    """A Span from two values that are already Fractions (the engine's own arithmetic), without converting them."""
    s = object.__new__(Span)
    s.begin, s.end = begin, end
    return s


def _shifted(e: "Event", o) -> "Event":
    """The event moved later by ``o`` cycles."""
    w, p = e.whole, e.part
    return Event(None if w is None else _span(w.begin + o, w.end + o), _span(p.begin + o, p.end + o), e.value, e.context)


class Event:
    """A value that is active over a time span.

    Parameters
    ----------
    whole : Span or None
        The whole span the value lasts, as the pattern was written. ``None`` for a continuous signal.
    part : Span
        The fragment of ``whole`` that was actually asked for. When a query cuts an event in two, each half has the
        same ``whole`` and a different ``part``.
    value : object
        The value: a string, a number, or a dict of controls such as ``{"s": "bd", "gain": 0.8}``.
    context : tuple, optional
        Where in the song's text the event came from, as ``((string id, start, end), ...)``. The browser view uses it to
        light up the code that is sounding; it has no effect on the sound.

    Attributes
    ----------
    whole, part, value, context
        As the parameters.

    Notes
    -----
    An event *has an onset* when its part starts where its whole starts: only then is it a note that starts now, rather
    than the tail of one that started earlier.
    """

    __slots__ = ("whole", "part", "value", "context")

    def __init__(self, whole: "Span | None", part: Span, value: Any, context: tuple = ()):
        self.whole = whole
        self.part = part
        self.value = value
        self.context = context        # where in the song's text this event comes from: ((string id, start, end), ...)

    def has_onset(self) -> bool:
        """Whether this event starts at the beginning of its whole.

        Returns
        -------
        bool
            ``True`` for the first fragment of an event with a ``whole``; ``False`` for later fragments and for signals.
        """
        return self.whole is not None and self.whole.begin == self.part.begin

    def whole_or_part(self) -> Span:
        """The whole of the event, or its part when it has no whole (a signal).

        Returns
        -------
        Span
            The span that says when the event happens.
        """
        return self.whole if self.whole is not None else self.part

    def with_span(self, f: Callable[[Span], Span]) -> "Event":
        """Apply a function to the whole and the part of the event.

        Parameters
        ----------
        f : callable
            Maps a :class:`Span` to a :class:`Span`.

        Returns
        -------
        Event
            A new event with the new spans, the same value and context.
        """
        return Event(f(self.whole) if self.whole is not None else None, f(self.part), self.value, self.context)

    def with_value(self, f: Callable) -> "Event":
        """Apply a function to the value of the event.

        Parameters
        ----------
        f : callable
            Maps the value to a new value.

        Returns
        -------
        Event
            A new event with the new value and the same spans and context.
        """
        return Event(self.whole, self.part, f(self.value), self.context)

    def __repr__(self):
        return f"Event({self.whole}, {self.part}, {self.value!r})"


def _truthy(v) -> bool:
    """Booleans from mini-notation: t/true/1 are true, f/false/0 are false."""
    if isinstance(v, str):
        return v.lower() not in ("f", "false", "0", "")
    return bool(v)


def _patternifiable(a) -> bool:
    return isinstance(a, (Pattern, str))


def _patternify(fn):
    """Let every argument of `fn` be a pattern (or mini-notation string)."""

    @functools.wraps(fn)
    def wrapper(self, *args):
        if not any(_patternifiable(a) for a in args):
            return fn(self, *args)
        pats = [reify(a) for a in args]
        combined = pats[0].fmap(lambda v: (v,))
        for p in pats[1:]:
            combined = combined.app_both(p, lambda t, v: t + (v,))
        return combined.fmap(lambda tup: fn(self, *tup)).inner_join()

    return wrapper


UNTRACED = (0, 0, 0)       # in an event's context: "the rhythm of this note comes from something that is not text"


def _contexts(*events) -> tuple:
    """The origins of several events combined into one, each listed once (see Event.context)."""
    out: tuple = ()
    for e in events:
        for item in e.context:
            if item not in out:
                out += (item,)
    return out


def _structured(structure, values) -> tuple:
    """The origins of an event whose rhythm comes from `structure` and whose values also come from `values`.

    The origin of the rhythm always comes first. When the rhythm is not written as text (a variable, a signal) but the
    values are, a marker (UNTRACED) goes first, so that an editor never takes a value's text for the rhythm's."""
    out = _contexts(structure, values)
    return (UNTRACED,) + out if not structure.context and values.context else out


class Pattern:
    """A function from a span of time to the events that happen in it.

    Patterns are made with :func:`mini` (the mini-notation), the constructors :func:`seq`, :func:`stack`, :func:`pure`
    and friends, or the controls (``s``, ``note``, ``gain``, ...). They are changed with the methods below, which all
    return a new pattern and leave the old one alone.

    Parameters
    ----------
    query : callable
        ``query(span)`` returns the list of :class:`Event` objects that touch ``span``.

    Notes
    -----
    Most methods that take a number also take a pattern or a mini-notation string, so ``p.fast("2 4")`` speeds the
    pattern up by 2 in the first half of each cycle and 4 in the second. Every method has a camelCase alias
    (``degrade_by`` is also ``degradeBy``) so snippets from Strudel and Tidal port directly.

    Examples
    --------
    >>> from pytidal import mini
    >>> p = mini("bd sn")
    >>> [(str(e.whole.begin), e.value) for e in p.first_cycle()]
    [('0', 'bd'), ('1/2', 'sn')]
    """
    def __init__(self, query: Callable[[Span], list]):
        self.query = query

    # ---- querying -----------------------------------------------------------------
    def query_arc(self, begin, end) -> list[Event]:
        """Ask for the events in a stretch of time.

        Parameters
        ----------
        begin, end : int, float or Fraction
            The ends of the stretch, in cycles.

        Returns
        -------
        list of Event
            The events that touch ``[begin, end)``, in no particular order. Events that cross the ends are cut: look at
            ``event.part`` for the piece inside and ``event.whole`` for the whole event.
        """
        return self.query(Span(begin, end))

    def first_cycle(self, cycle: int = 0) -> list[Event]:
        """The events of one cycle, in time order.

        Parameters
        ----------
        cycle : int, default 0
            Which cycle to look at.

        Returns
        -------
        list of Event
            The events of ``[cycle, cycle + 1)``, sorted by where their part starts.

        Examples
        --------
        >>> from pytidal import mini
        >>> [e.value for e in mini("a [b c]").first_cycle()]
        ['a', 'b', 'c']
        """
        return sorted(self.query_arc(cycle, cycle + 1), key=lambda e: (e.part.begin, e.part.end))

    def show(self, cycles: int = 1) -> None:
        """Print the events of the first cycles, for looking at a pattern in the REPL.

        Parameters
        ----------
        cycles : int, default 1
            How many cycles to print. A ``(frag)`` mark means the event started in an earlier cycle.
        """
        for c in range(cycles):
            for e in self.first_cycle(c):
                w = e.whole_or_part()
                mark = "" if e.has_onset() else " (frag)"
                print(f"{str(w.begin):>8} - {str(w.end):<8} {e.value!r}{mark}")

    # ---- functor / filters ----------------------------------------------------------
    def fmap(self, f: Callable) -> "Pattern":
        """Change every value of the pattern with a function.

        Parameters
        ----------
        f : callable
            Maps a value to a new value. The rhythm does not change.

        Returns
        -------
        Pattern
            The pattern with new values.

        Examples
        --------
        >>> from pytidal import mini
        >>> [e.value for e in mini("1 2 3").fmap(int).fmap(lambda v: v * 10).first_cycle()]
        [10, 20, 30]
        """
        return Pattern(lambda span: [e.with_value(f) for e in self.query(span)])

    with_value = fmap

    def with_query_span(self, f: Callable[[Span], Span]) -> "Pattern":
        """Change the span of every query before it reaches the pattern.

        Parameters
        ----------
        f : callable
            Maps a :class:`Span` to a :class:`Span`.

        Returns
        -------
        Pattern
            A pattern that asks the original about ``f(span)``. Used to build time changes such as :meth:`fast`.
        """
        return Pattern(lambda span: self.query(f(span)))

    def with_query_time(self, f: Callable) -> "Pattern":
        """Change the begin and end of every query with the same function.

        Parameters
        ----------
        f : callable
            Maps a time to a time.

        Returns
        -------
        Pattern
            The pattern, queried at changed times.
        """
        return self.with_query_span(lambda s: s.with_time(f))

    def with_event_span(self, f: Callable[[Span], Span]) -> "Pattern":
        """Change the spans of every event the pattern returns.

        Parameters
        ----------
        f : callable
            Maps a :class:`Span` to a :class:`Span`; applied to the whole and the part.

        Returns
        -------
        Pattern
            The pattern with moved or stretched events.
        """
        return Pattern(lambda span: [e.with_span(f) for e in self.query(span)])

    def with_event_time(self, f: Callable) -> "Pattern":
        """Change the begin and end of every event with the same function.

        Parameters
        ----------
        f : callable
            Maps a time to a time.

        Returns
        -------
        Pattern
            The pattern with moved or stretched events.
        """
        return self.with_event_span(lambda s: s.with_time(f))

    def split_queries(self) -> "Pattern":
        """Make the pattern see one cycle at a time.

        Returns
        -------
        Pattern
            A pattern whose queries never cross a cycle boundary. Needed by patterns that behave differently in each
            cycle (``rev``, ``every``).
        """
        return Pattern(lambda span: [e for s in span.span_cycles() for e in self.query(s)])

    def filter_events(self, pred: Callable[[Event], bool]) -> "Pattern":
        """Keep only the events that pass a test.

        Parameters
        ----------
        pred : callable
            ``pred(event)`` returns true for the events to keep.

        Returns
        -------
        Pattern
            The pattern without the other events.
        """
        return Pattern(lambda span: [e for e in self.query(span) if pred(e)])

    def filter_values(self, pred: Callable[[Any], bool]) -> "Pattern":
        """Keep only the events whose value passes a test.

        Parameters
        ----------
        pred : callable
            ``pred(value)`` returns true for the values to keep.

        Returns
        -------
        Pattern
            The pattern without the other events.

        Examples
        --------
        >>> from pytidal import mini
        >>> [e.value for e in mini("1 2 3 4").fmap(int).filter_values(lambda v: v % 2 == 0).first_cycle()]
        [2, 4]
        """
        return self.filter_events(lambda e: pred(e.value))

    def onsets_only(self) -> "Pattern":
        """Keep only the events that start in the queried span.

        Returns
        -------
        Pattern
            The pattern without the fragments of events that began earlier.
        """
        return self.filter_events(lambda e: e.has_onset())

    def discrete_only(self) -> "Pattern":
        """Keep only events that have a whole (drop continuous signals).

        Returns
        -------
        Pattern
            The pattern without signal events.
        """
        return self.filter_events(lambda e: e.whole is not None)

    # ---- applicative -----------------------------------------------------------------
    def _app_whole(self, whole_func, other: "Pattern", f: Callable) -> "Pattern":
        def query(span):
            out = []
            for a in self.query(span):
                for b in other.query(span):
                    part = a.part.subspan(b.part)
                    if part is None:
                        continue
                    out.append(Event(whole_func(a.whole, b.whole), part, f(a.value, b.value), _contexts(a, b)))
            return out

        return Pattern(query)

    def app_both(self, other, f: Callable) -> "Pattern":
        """Combine two patterns, taking the rhythm from where both have events.

        Parameters
        ----------
        other : Pattern, str or number
            The pattern to combine with.
        f : callable
            ``f(self_value, other_value)`` gives the new value.

        Returns
        -------
        Pattern
            Events exist where an event of this pattern overlaps one of ``other``; their whole is the overlap.

        See Also
        --------
        app_left, app_right
        """
        def whole(a, b):
            if a is None or b is None:
                return None
            return a.sect(b)

        return self._app_whole(whole, reify(other), f)

    def app_left(self, other, f: Callable) -> "Pattern":
        """Combine two patterns, keeping the rhythm of this one.

        Parameters
        ----------
        other : Pattern, str or number
            The pattern whose values are looked up at each event of this pattern.
        f : callable
            ``f(self_value, other_value)`` gives the new value.

        Returns
        -------
        Pattern
            One event for each event of this pattern (per overlapping event of ``other``), with this pattern's whole.

        See Also
        --------
        app_right, app_both

        Examples
        --------
        >>> from pytidal import mini
        >>> p = mini("1 2").fmap(int).app_left(mini("10 20 30").fmap(int), lambda a, b: a + b)
        >>> sorted(e.value for e in p.first_cycle())     # the second step meets both halves of the first value
        [11, 21, 22, 32]
        """
        other = reify(other)

        def query(span):
            out = []
            for a in self.query(span):
                for b in other.query(a.whole_or_part()):
                    part = a.part.subspan(b.part)
                    if part is None:
                        continue
                    out.append(Event(a.whole, part, f(a.value, b.value), _structured(a, b)))
            return out

        return Pattern(query)

    def app_right(self, other, f: Callable) -> "Pattern":
        """Combine two patterns, taking the rhythm from the other one.

        Parameters
        ----------
        other : Pattern, str or number
            The pattern that gives the rhythm.
        f : callable
            ``f(self_value, other_value)`` gives the new value.

        Returns
        -------
        Pattern
            One event for each event of ``other``, with its whole.

        See Also
        --------
        app_left, app_both
        """
        other = reify(other)

        def query(span):
            out = []
            for b in other.query(span):
                for a in self.query(b.whole_or_part()):
                    part = a.part.subspan(b.part)
                    if part is None:
                        continue
                    out.append(Event(b.whole, part, f(a.value, b.value), _structured(b, a)))
            return out

        return Pattern(query)

    # ---- joins (patterns of patterns) ------------------------------------------------------
    def inner_join(self) -> "Pattern":
        """Flatten a pattern of patterns, taking the rhythm from the inner patterns.

        Returns
        -------
        Pattern
            For each outer event, the inner pattern's events inside it, with the inner wholes.

        See Also
        --------
        outer_join, squeeze_join
        """

        def query(span):
            out = []
            for outer in self.query(span):
                for inner in outer.value.query(outer.part):
                    out.append(Event(inner.whole, inner.part, inner.value, _contexts(inner, outer)))
            return out

        return Pattern(query)

    def outer_join(self) -> "Pattern":
        """Flatten a pattern of patterns, taking the rhythm from the outer pattern.

        Returns
        -------
        Pattern
            One event per outer event, with the value the inner pattern has at the outer event's start.

        See Also
        --------
        inner_join, squeeze_join
        """

        def query(span):
            out = []
            for outer in self.query(span):
                t = outer.whole_or_part().begin
                for inner in outer.value.query(Span(t, t)):
                    out.append(Event(outer.whole, outer.part, inner.value, _contexts(outer, inner)))
            return out

        return Pattern(query)

    def squeeze_join(self) -> "Pattern":
        """Flatten a pattern of patterns, squeezing one cycle of each inner pattern into its outer event.

        Returns
        -------
        Pattern
            Each inner pattern plays in full, in the time of the outer event that holds it.

        See Also
        --------
        inner_join, outer_join
        """

        def query(span):
            out = []
            for outer in self.query(span):
                w = outer.whole_or_part()
                inner_pat = outer.value.focus_span(w.begin, w.end)
                for inner in inner_pat.query(outer.part):
                    whole = None
                    if inner.whole is not None and outer.whole is not None:
                        whole = inner.whole.subspan(outer.whole)
                        if whole is None:
                            continue
                    part = inner.part.subspan(outer.part)
                    if part is None:
                        continue
                    out.append(Event(whole, part, inner.value, _contexts(inner, outer)))
            return out

        return Pattern(query)

    def inner_bind(self, f: Callable) -> "Pattern":
        """Map each value to a pattern, then flatten with :meth:`inner_join`.

        Parameters
        ----------
        f : callable
            Maps a value to a pattern.

        Returns
        -------
        Pattern
            The flattened pattern.
        """
        return self.fmap(f).inner_join()

    def outer_bind(self, f: Callable) -> "Pattern":
        """Map each value to a pattern, then flatten with :meth:`outer_join`.

        Parameters
        ----------
        f : callable
            Maps a value to a pattern.

        Returns
        -------
        Pattern
            The flattened pattern.
        """
        return self.fmap(f).outer_join()

    def squeeze_bind(self, f: Callable) -> "Pattern":
        """Map each value to a pattern, then flatten with :meth:`squeeze_join`.

        Parameters
        ----------
        f : callable
            Maps a value to a pattern.

        Returns
        -------
        Pattern
            The flattened pattern.
        """
        return self.fmap(f).squeeze_join()

    # ---- time -----------------------------------------------------------------------------
    @_patternify
    def fast(self, factor):
        """Speed the pattern up.

        Parameters
        ----------
        factor : number, str or Pattern
            How many times faster. ``2`` plays the pattern twice per cycle, ``0.5`` at half speed. A negative factor plays
            backwards, ``0`` gives silence.

        Returns
        -------
        Pattern
            The faster pattern.

        See Also
        --------
        slow

        Examples
        --------
        >>> from pytidal import mini
        >>> [e.value for e in mini("a b").fast(2).first_cycle()]
        ['a', 'b', 'a', 'b']
        """
        factor = F(factor)
        if factor == 0:
            return silence
        if factor < 0:
            return self.fast(-factor).rev()
        return self.with_query_time(lambda t: t * factor).with_event_time(lambda t: t / factor)

    @_patternify
    def slow(self, factor):
        """Slow the pattern down.

        Parameters
        ----------
        factor : number, str or Pattern
            How many times slower. ``2`` stretches the pattern over two cycles. ``0`` gives silence.

        Returns
        -------
        Pattern
            The slower pattern.

        See Also
        --------
        fast

        Examples
        --------
        >>> from pytidal import mini
        >>> [e.value for e in mini("a b").slow(2).first_cycle()]
        ['a']
        """
        factor = F(factor)
        if factor == 0:
            return silence
        return self.fast(1 / factor)

    @_patternify
    def early(self, t):
        """Shift the pattern earlier in time.

        Parameters
        ----------
        t : number, str or Pattern
            How many cycles to shift by.

        Returns
        -------
        Pattern
            The pattern, starting ``t`` cycles sooner.

        See Also
        --------
        late

        Examples
        --------
        >>> from pytidal import mini
        >>> [e.value for e in mini("a b c d").early(0.25).first_cycle()]
        ['b', 'c', 'd', 'a']
        """
        t = F(t)
        return self.with_query_time(lambda x: x + t).with_event_time(lambda x: x - t)

    @_patternify
    def late(self, t):
        """Shift the pattern later in time.

        Parameters
        ----------
        t : number, str or Pattern
            How many cycles to shift by.

        Returns
        -------
        Pattern
            The pattern, starting ``t`` cycles later.

        See Also
        --------
        early
        """
        return self.early(-F(t))

    def rev(self) -> "Pattern":
        """Reverse each cycle.

        Returns
        -------
        Pattern
            The pattern played backwards, cycle by cycle.

        Examples
        --------
        >>> from pytidal import mini
        >>> [e.value for e in mini("a b c").rev().first_cycle()]
        ['c', 'b', 'a']
        """
        pat = self

        def query(span):
            cycle = sam(span.begin)
            nxt = cycle + 1

            def reflect(s):
                return Span(cycle + (nxt - s.end), cycle + (nxt - s.begin))

            return [e.with_span(reflect) for e in pat.query(reflect(span))]

        return Pattern(query).split_queries()

    def fast_gap(self, factor) -> "Pattern":
        """Squash each cycle into the start of the cycle, leaving a gap.

        Parameters
        ----------
        factor : number
            How much faster; the pattern plays in the first ``1/factor`` of each cycle and is silent afterwards.

        Returns
        -------
        Pattern
            The squashed pattern. ``factor <= 0`` gives silence.
        """
        factor = F(factor)
        if factor <= 0:
            return silence
        pat = self

        def query(span):
            cycle = sam(span.begin)
            bpos = min((span.begin - cycle) * factor, Fraction(1))
            epos = min((span.end - cycle) * factor, Fraction(1))
            if bpos >= 1:
                return []
            out = []
            for e in pat.query(Span(cycle + bpos, cycle + epos)):
                begin, end = e.part.begin, e.part.end
                c = sam(begin)
                nb = min((begin - c) / factor, Fraction(1))
                ne = min((end - c) / factor, Fraction(1))
                part = Span(c + nb, c + ne)
                whole = None
                if e.whole is not None:
                    whole = Span(part.begin - (begin - e.whole.begin) / factor,
                                 part.end + (e.whole.end - end) / factor)
                out.append(Event(whole, part, e.value, e.context))
            return out

        return Pattern(query).split_queries()

    def compress(self, begin, end) -> "Pattern":
        """Fit each cycle into a part of the cycle.

        Parameters
        ----------
        begin, end : number
            The part of the cycle to play in, as fractions from 0 to 1 (``compress(0.25, 0.75)`` plays in the middle half).

        Returns
        -------
        Pattern
            The compressed pattern, silent outside ``[begin, end)``. Silence if the range is empty or outside 0 to 1.

        Examples
        --------
        >>> from pytidal import mini
        >>> [(str(e.whole.begin), e.value) for e in mini("a b").compress(0.5, 1).first_cycle()]
        [('1/2', 'a'), ('3/4', 'b')]
        """
        b, e = F(begin), F(end)
        if b > e or b > 1 or e > 1 or b < 0 or e < 0 or b == e:
            return silence
        return self.fast_gap(1 / (e - b)).late(b)

    def focus_span(self, begin, end) -> "Pattern":
        """Make one cycle of the pattern fill a span of time.

        Parameters
        ----------
        begin, end : number
            The span, in cycles. Cycle ``n`` of the pattern (``n`` = the cycle ``begin`` is in) fills it.

        Returns
        -------
        Pattern
            The stretched pattern; unlike :meth:`compress` it keeps playing outside the span.
        """
        b, e = F(begin), F(end)
        d = e - b
        if d <= 0:
            return silence
        n = math.floor(b)
        return self.fast(1 / d).late(b - n * d)

    def play_when(self, test: Callable) -> "Pattern":
        """Keep the events whose start time passes a test.

        Parameters
        ----------
        test : callable
            ``test(time)`` is called with the start of each event's whole and returns true to keep it.

        Returns
        -------
        Pattern
            The pattern without the other events. Signals (no whole) are dropped.
        """
        return self.filter_events(lambda e: e.whole is not None and test(e.whole.begin))

    def when_cycle(self, test: Callable[[int], bool], f: Callable) -> "Pattern":
        """Apply a function in the cycles that pass a test.

        Parameters
        ----------
        test : callable
            ``test(cycle_number)`` returns true for the cycles to change.
        f : callable
            Maps a pattern to a pattern; used in the cycles where ``test`` is true.

        Returns
        -------
        Pattern
            The pattern, changed in some cycles.
        """
        pat = self
        fpat = f(self)

        def query(span):
            c = math.floor(span.begin)
            return (fpat if test(c) else pat).query(span)

        return Pattern(query).split_queries()

    # ---- structure / repetition ------------------------------------------------------------------
    @_patternify
    def every(self, n, f):
        """Apply a function every ``n`` cycles.

        Parameters
        ----------
        n : int, str or Pattern
            The period; the function is used in cycles 0, ``n``, ``2n``, ... ``n <= 0`` leaves the pattern unchanged.
        f : callable
            Maps a pattern to a pattern, for example ``lambda p: p.fast(2)``.

        Returns
        -------
        Pattern
            The pattern, changed every ``n``-th cycle.

        See Also
        --------
        last_of, first_of, when_cycle

        Examples
        --------
        >>> from pytidal import mini
        >>> p = mini("a b").every(2, lambda p: p.rev())
        >>> [e.value for e in p.first_cycle(0)], [e.value for e in p.first_cycle(1)]
        (['b', 'a'], ['a', 'b'])
        """
        n = int(n)
        if n <= 0:
            return self
        return self.when_cycle(lambda c: c % n == 0, f)

    @_patternify
    def first_of(self, n, f):
        """Apply a function in the first of every ``n`` cycles (the same as :meth:`every`).

        Parameters
        ----------
        n : int, str or Pattern
            The period.
        f : callable
            Maps a pattern to a pattern.

        Returns
        -------
        Pattern
            The changed pattern.
        """
        return self.every(n, f)

    @_patternify
    def last_of(self, n, f):
        """Apply a function in the last of every ``n`` cycles.

        Parameters
        ----------
        n : int, str or Pattern
            The period; the function is used in cycles ``n-1``, ``2n-1``, ...
        f : callable
            Maps a pattern to a pattern.

        Returns
        -------
        Pattern
            The changed pattern.
        """
        n = int(n)
        if n <= 0:
            return self
        return self.when_cycle(lambda c: c % n == n - 1, f)

    def superimpose(self, f: Callable) -> "Pattern":
        """Play the pattern together with a changed copy of itself.

        Parameters
        ----------
        f : callable
            Maps a pattern to a pattern.

        Returns
        -------
        Pattern
            ``stack(self, f(self))``.
        """
        return stack(self, f(self))

    @_patternify
    def off(self, t, f):
        """Play the pattern together with a delayed, changed copy of itself.

        Parameters
        ----------
        t : number, str or Pattern
            How many cycles to delay the copy.
        f : callable
            Maps a pattern to a pattern, applied to the delayed copy.

        Returns
        -------
        Pattern
            The pattern plus its echo.

        Examples
        --------
        >>> from pytidal import mini
        >>> p = mini("a").off(0.25, lambda p: p.fmap(str.upper))
        >>> sorted(e.value for e in p.first_cycle() if e.has_onset())
        ['A', 'a']
        """
        return stack(self, f(self.late(t)))

    @_patternify
    def ply(self, n):
        """Repeat each event.

        Parameters
        ----------
        n : number, str or Pattern
            How many times to play each event inside its own time.

        Returns
        -------
        Pattern
            The pattern with every event repeated ``n`` times, quicker.

        Examples
        --------
        >>> from pytidal import mini
        >>> [e.value for e in mini("a b").ply(2).first_cycle()]
        ['a', 'a', 'b', 'b']
        """
        n = F(n)
        return self.fmap(lambda x: pure(x).fast(n)).squeeze_join()

    @_patternify
    def segment(self, n):
        """Sample the pattern ``n`` times per cycle.

        Parameters
        ----------
        n : number, str or Pattern
            How many events per cycle.

        Returns
        -------
        Pattern
            Discrete events cut from the pattern; use it to turn a continuous signal (``sine``, ``rand``) into notes.

        Examples
        --------
        >>> from pytidal import saw
        >>> [round(e.value, 3) for e in saw.segment(4).first_cycle()]
        [0.125, 0.375, 0.625, 0.875]
        """
        return pure(None).fast(n).app_left(self, lambda _, v: v)

    @_patternify
    def iter(self, n):
        """Shift the start of the pattern by one step more each cycle.

        Parameters
        ----------
        n : int, str or Pattern
            The number of steps to rotate through.

        Returns
        -------
        Pattern
            In cycle ``k`` the pattern starts ``k/n`` of a cycle later in its loop.

        Examples
        --------
        >>> from pytidal import mini
        >>> p = mini("a b c d").iter(4)
        >>> [e.value for e in p.first_cycle(1)]
        ['b', 'c', 'd', 'a']
        """
        n = int(n)
        if n == 0:
            return self
        return slowcat(*[self.early(Fraction(i, n)) for i in range(n)])

    def palindrome(self) -> "Pattern":
        """Play forwards, then backwards, on alternate cycles.

        Returns
        -------
        Pattern
            ``slowcat(self, self.rev())``.
        """
        return slowcat(self, self.rev())

    def within(self, begin, end, f: Callable) -> "Pattern":
        """Apply a function to a part of each cycle only.

        Parameters
        ----------
        begin, end : number
            The part of the cycle, from 0 to 1.
        f : callable
            Maps a pattern to a pattern; its events in ``[begin, end)`` replace the original ones there.

        Returns
        -------
        Pattern
            The pattern, changed inside that part of the cycle.
        """
        b, e = F(begin), F(end)

        def inside(t):
            p = t - math.floor(t)
            return b <= p < e

        return stack(f(self).play_when(inside), self.play_when(lambda t: not inside(t)))

    @_patternify
    def chunk(self, n, f):
        """Apply a function to one part of the cycle, a different part each cycle.

        Parameters
        ----------
        n : int, str or Pattern
            How many parts to divide the cycle in; each cycle changes the next part.
        f : callable
            Maps a pattern to a pattern.

        Returns
        -------
        Pattern
            The pattern with a moving changed part.
        """
        n = int(n)
        if n <= 0:
            return self
        return slowcat(*[self.within(Fraction(i, n), Fraction(i + 1, n), f) for i in range(n)])

    def struct(self, bools) -> "Pattern":
        """Give this pattern's values the rhythm of a boolean pattern.

        Parameters
        ----------
        bools : Pattern or str
            A pattern of booleans such as ``"t f t t"`` or ``"1 0 1 1"``; events happen where it is true.

        Returns
        -------
        Pattern
            One event for each true step, with the value this pattern has there.

        Examples
        --------
        >>> from pytidal import mini, pure
        >>> [str(e.whole.begin) for e in pure("bd").struct("t f t t").first_cycle()]
        ['0', '1/2', '3/4']
        """
        return reify(bools).filter_values(_truthy).app_left(self, lambda _b, v: v)

    def mask(self, bools) -> "Pattern":
        """Silence this pattern where a boolean pattern is false.

        Parameters
        ----------
        bools : Pattern or str
            A pattern of booleans such as ``"t f"``.

        Returns
        -------
        Pattern
            This pattern's own rhythm, kept only where ``bools`` is true.

        Examples
        --------
        >>> from pytidal import mini
        >>> [e.value for e in mini("a b c d").mask("t f").first_cycle()]
        ['a', 'b']
        """
        return self.app_left(reify(bools).filter_values(_truthy), lambda v, _b: v)

    @_patternify
    def euclid(self, pulses, steps, rotation=0):
        """Play on a Euclidean rhythm.

        Parameters
        ----------
        pulses : int, str or Pattern
            How many events to spread out. A negative number inverts the rhythm.
        steps : int, str or Pattern
            How many steps in the cycle.
        rotation : int, str or Pattern, default 0
            How many steps to rotate the rhythm by.

        Returns
        -------
        Pattern
            This pattern's value, repeated on the steps of the rhythm.

        See Also
        --------
        bjorklund, euclid_inv

        Examples
        --------
        >>> from pytidal import pure
        >>> [str(e.whole.begin) for e in pure("bd").euclid(3, 8).first_cycle()]
        ['0', '3/8', '3/4']
        """
        pulses, steps, rotation = int(pulses), int(steps), int(rotation)
        if steps <= 0:
            return silence
        if pulses >= 0:
            bits = bjorklund(pulses, steps)
        else:
            bits = [not b for b in bjorklund(-pulses, steps)]
        r = rotation % steps
        bits = bits[r:] + bits[:r]
        return self.struct(fastcat(*[pure(b) for b in bits]))

    @_patternify
    def euclid_inv(self, pulses, steps, rotation=0):
        """Play on the gaps of a Euclidean rhythm (the opposite of :meth:`euclid`).

        Parameters
        ----------
        pulses, steps, rotation
            As for :meth:`euclid`.

        Returns
        -------
        Pattern
            The pattern on the steps :meth:`euclid` leaves empty.
        """
        return self.euclid(-int(pulses), steps, rotation)

    # ---- randomness ----------------------------------------------------------------------------------
    def degrade_by_with(self, with_pat, amount) -> "Pattern":
        """Randomly drop events, using a given source of randomness.

        Parameters
        ----------
        with_pat : Pattern
            A pattern of numbers from 0 to 1 (for example ``rand``); an event is kept where the value is at least
            ``amount``.
        amount : float
            The chance, from 0 to 1, that an event is dropped.

        Returns
        -------
        Pattern
            The pattern with some events removed.
        """
        amount = float(amount)
        return self.app_left(reify(with_pat).filter_values(lambda r: r >= amount), lambda a, _r: a)

    def undegrade_by_with(self, with_pat, amount) -> "Pattern":
        """Keep only the events :meth:`degrade_by_with` would drop.

        Parameters
        ----------
        with_pat : Pattern
            A pattern of numbers from 0 to 1.
        amount : float
            The chance that an event is kept.

        Returns
        -------
        Pattern
            The events that were removed by the matching :meth:`degrade_by_with`.
        """
        amount = float(amount)
        return self.app_left(reify(with_pat).filter_values(lambda r: r < amount), lambda a, _r: a)

    @_patternify
    def degrade_by(self, amount=0.5):
        """Randomly drop events.

        Parameters
        ----------
        amount : float, str or Pattern, default 0.5
            The chance, from 0 to 1, that each event is dropped. The same notes are dropped every time the song plays.

        Returns
        -------
        Pattern
            The pattern with some events removed.

        See Also
        --------
        degrade, sometimes_by
        """
        return self.degrade_by_with(rand, amount)

    @_patternify
    def undegrade_by(self, amount=0.5):
        """Keep only the events :meth:`degrade_by` would drop.

        Parameters
        ----------
        amount : float, str or Pattern, default 0.5
            The chance that each event is kept.

        Returns
        -------
        Pattern
            The removed events.
        """
        return self.undegrade_by_with(rand, amount)

    def degrade(self) -> "Pattern":
        """Randomly drop half of the events (``degrade_by(0.5)``).

        Returns
        -------
        Pattern
            The pattern with about half of its events removed.
        """
        return self.degrade_by(0.5)

    @_patternify
    def sometimes_by(self, amount, f):
        """Apply a function to a random share of the events.

        Parameters
        ----------
        amount : float, str or Pattern
            The share of events, from 0 to 1, that are changed.
        f : callable
            Maps a pattern to a pattern, applied to the chosen events.

        Returns
        -------
        Pattern
            The pattern, with some events changed.

        See Also
        --------
        sometimes, often, rarely
        """
        return stack(self.degrade_by(amount), f(self.undegrade_by(amount)))

    def sometimes(self, f):
        """Apply a function to about half of the events.

        Parameters
        ----------
        f : callable
            Maps a pattern to a pattern.

        Returns
        -------
        Pattern
            ``sometimes_by(0.5, f)``.
        """
        return self.sometimes_by(0.5, f)

    def often(self, f):
        """Apply a function to about three quarters of the events.

        Parameters
        ----------
        f : callable
            Maps a pattern to a pattern.

        Returns
        -------
        Pattern
            ``sometimes_by(0.75, f)``.
        """
        return self.sometimes_by(0.75, f)

    def rarely(self, f):
        """Apply a function to about a quarter of the events.

        Parameters
        ----------
        f : callable
            Maps a pattern to a pattern.

        Returns
        -------
        Pattern
            ``sometimes_by(0.25, f)``.
        """
        return self.sometimes_by(0.25, f)

    def almost_always(self, f):
        """Apply a function to about nine tenths of the events.

        Parameters
        ----------
        f : callable
            Maps a pattern to a pattern.

        Returns
        -------
        Pattern
            ``sometimes_by(0.9, f)``.
        """
        return self.sometimes_by(0.9, f)

    def almost_never(self, f):
        """Apply a function to about a tenth of the events.

        Parameters
        ----------
        f : callable
            Maps a pattern to a pattern.

        Returns
        -------
        Pattern
            ``sometimes_by(0.1, f)``.
        """
        return self.sometimes_by(0.1, f)

    def always(self, f):
        """Apply a function to every event (``f(self)``); handy to switch an effect on while keeping the line.

        Parameters
        ----------
        f : callable
            Maps a pattern to a pattern.

        Returns
        -------
        Pattern
            ``f(self)``.
        """
        return f(self)

    def never(self, f):
        """Do not apply the function (returns the pattern unchanged); handy to switch an effect off while keeping the line.

        Parameters
        ----------
        f : callable
            Ignored.

        Returns
        -------
        Pattern
            The pattern itself.
        """
        return self

    # ---- numeric helpers --------------------------------------------------------------------------------
    def range(self, lo, hi) -> "Pattern":
        """Scale a 0 to 1 pattern to a range of values.

        Parameters
        ----------
        lo, hi : number, str or Pattern
            The new smallest and largest value.

        Returns
        -------
        Pattern
            ``self * (hi - lo) + lo``. Made for signals: ``sine.range(200, 2000)`` sweeps from 200 to 2000.

        Examples
        --------
        >>> from pytidal import saw
        >>> [round(e.value, 2) for e in saw.range(10, 20).segment(2).first_cycle()]
        [12.5, 17.5]
        """
        lo_p, hi_p = reify(lo), reify(hi)
        return self.mul(hi_p.sub(lo_p)).add(lo_p)

    # ---- arpeggios -----------------------------------------------------------------------------------------
    def collect(self) -> "Pattern":
        """Group events that happen together into one event holding a list.

        Returns
        -------
        Pattern
            One event for each set of simultaneous events (same whole and part); its value is the list of their values.
            This is how a chord ``"[c3,e3,g3]"`` becomes one thing to arpeggiate.
        """
        pat = self

        def query(span):
            groups: dict = {}
            for e in pat.query(span):
                groups.setdefault((e.whole, e.part), []).append(e)
            return [Event(w, p, [e.value for e in es], _contexts(*es)) for (w, p), es in groups.items()]

        return Pattern(query)

    def arp_with(self, func: Callable) -> "Pattern":
        """Replace each chord by a pattern made from its notes.

        Parameters
        ----------
        func : callable
            ``func(list_of_chord_values)`` returns a pattern; one cycle of it is squeezed into the chord's time.

        Returns
        -------
        Pattern
            The arpeggiated pattern.
        """
        return self.collect().fmap(lambda vs: reify(func(vs))).squeeze_join()

    def arp(self, mode) -> "Pattern":
        """Arpeggiate chords.

        Parameters
        ----------
        mode : str or Pattern
            Either the name of a mode (``up``, ``down``, ``updown``, ``downup``, ``up&down``, ``down&up``, ``converge``,
            ``diverge``, ``disconverge``, ``pinkyup``, ``pinkyupdown``, ``thumbup``, ``thumbupdown``), or one of the random modes
            ``random`` (every step picks any note of the chord, so notes can repeat) and ``shuffle`` (each note once, in a
            new random order), or a pattern of indices into the chord such as ``"0 1 2 1"``. The random modes change every
            cycle, and the same song always gives the same notes.

        Returns
        -------
        Pattern
            The chord notes played one after the other in the time of the chord.

        Examples
        --------
        >>> from pytidal import mini
        >>> [e.value for e in mini("[c,e,g]").arp("down").first_cycle()]
        ['g', 'e', 'c']
        """
        if mode == "random":
            return self.arp_with(lambda vs: irand(len(vs)).segment(len(vs)).fmap(lambda i: vs[int(i) % len(vs)]))
        if mode == "shuffle":
            return self.arp_with(_shuffled)
        if isinstance(mode, str) and mode in _ARP_MODES:
            order = _ARP_MODES[mode]
            return self.arp_with(lambda vs: fastcat(*[pure(vs[i % len(vs)]) for i in (order(len(vs)) or [0])]))
        idx = reify(mode)
        return self.arp_with(lambda vs: idx.fmap(lambda i: vs[int(i) % len(vs)]))

    def stack(self, *others) -> "Pattern":
        """Play this pattern together with others.

        Parameters
        ----------
        *others : Pattern or str
            The other patterns.

        Returns
        -------
        Pattern
            :func:`stack` of this pattern and the others.
        """
        return stack(self, *others)

    def cat(self, *others) -> "Pattern":
        """Play this pattern, then the others, one cycle each.

        Parameters
        ----------
        *others : Pattern or str
            The patterns to follow.

        Returns
        -------
        Pattern
            :func:`slowcat` of this pattern and the others.
        """
        return slowcat(self, *others)

    def __repr__(self):
        return "Pattern(<function>)"


# ---- arithmetic -------------------------------------------------------------------------------------------
def _combine(op):
    def go(a, b):
        if isinstance(a, dict) and isinstance(b, dict):
            out = dict(a)
            for k, v in b.items():
                out[k] = go(a[k], v) if k in a else v
            return out
        # control dict with a plain number: act on the pitch (note, else n), as in Strudel
        if isinstance(a, dict) and not isinstance(b, dict):
            key = "note" if "note" in a else "n" if "n" in a else None
            if key is None:
                raise TypeError(f"cannot apply a number to controls without note/n: {a!r}")
            return {**a, key: op(a[key], b)}
        if isinstance(b, dict) and not isinstance(a, dict):
            key = "note" if "note" in b else "n" if "n" in b else None
            if key is None:
                raise TypeError(f"cannot apply a number to controls without note/n: {b!r}")
            return {**b, key: op(a, b[key])}
        return op(a, b)

    return go


def _install_binop(name: str, op, dunder: str):
    f = _combine(op)

    def method(self, other, how: str = "left"):
        o = reify(other)
        if how == "left":
            return self.app_left(o, f)
        if how == "right":
            return self.app_right(o, f)
        if how == "both":
            return self.app_both(o, f)
        raise ValueError("how must be 'left', 'right' or 'both'")

    def reflected(self, other):
        return self.app_left(reify(other), lambda a, b: f(b, a))

    method.__name__ = name
    method.__qualname__ = f"Pattern.{name}"
    method.__doc__ = (
        f"Combine the values with ``{name}`` (the operator ``{dunder}`` does the same).\n\n"
        "Parameters\n----------\n"
        "other : Pattern, str or number\n    The values to combine with (a number or a mini-notation string is fine).\n"
        "how : {'left', 'right', 'both'}, default 'left'\n"
        "    Whose rhythm the result has: this pattern's (``left``), ``other``'s (``right``), or only where both have\n"
        "    events (``both``).\n\n"
        "Returns\n-------\nPattern\n    The combined pattern. Controls (dicts) are combined key by key; a plain number\n"
        "    applied to controls acts on ``note``, or on ``n`` when there is no note.\n"
    )
    setattr(Pattern, name, method)
    setattr(Pattern, f"__{dunder}__", lambda self, other: method(self, other))
    setattr(Pattern, f"__r{dunder}__", reflected)


for _name, _op, _dunder in [
    ("add", operator.add, "add"),
    ("sub", operator.sub, "sub"),
    ("mul", operator.mul, "mul"),
    ("div", operator.truediv, "truediv"),
    ("mod", operator.mod, "mod"),
]:
    _install_binop(_name, _op, _dunder)


# ---- constructors ------------------------------------------------------------------------------------------
#: A pattern with no events at all: the rest, and what a muted or cleared track plays.
silence = Pattern(lambda span: [])


def pure(value, context: tuple = ()) -> Pattern:
    """A pattern with one event per cycle holding a value.

    Parameters
    ----------
    value : object
        The value of the events.
    context : tuple, optional
        Where in the song's text the value was written (see :class:`Event`).

    Returns
    -------
    Pattern
        A pattern with one whole-cycle event in every cycle.

    Examples
    --------
    >>> from pytidal import pure
    >>> [e.value for e in pure("bd").first_cycle()]
    ['bd']
    """

    def query(span):
        return [Event(Span(sam(s.begin), sam(s.begin) + 1), s, value, context) for s in span.span_cycles()]

    return Pattern(query)


def reify(x) -> Pattern:
    """Turn something into a pattern.

    Parameters
    ----------
    x : Pattern, str or object
        A pattern is returned as it is, a string is read as mini-notation, anything else becomes :func:`pure`.

    Returns
    -------
    Pattern
        The pattern.

    Examples
    --------
    >>> from pytidal import reify
    >>> [e.value for e in reify("a b").first_cycle()]
    ['a', 'b']
    >>> [e.value for e in reify(3).first_cycle()]
    [3]
    """
    if isinstance(x, Pattern):
        return x
    if isinstance(x, str):
        from .mini import mini, mini_at

        loc = getattr(x, "loc_id", None)           # a string the editor marked with where it sits in the text
        return mini_at(str(x), loc) if loc is not None else mini(x)
    loc = getattr(x, "loc_id", None)               # a number the editor marked (gain(0.8)): its characters are the origin
    if loc is not None and isinstance(x, (int, float)):
        return pure(float(x) if isinstance(x, float) else int(x), ((loc, 0, len(getattr(x, "loc_text", ""))),))
    return pure(x)


def stack(*pats) -> Pattern:
    """Play patterns at the same time.

    Parameters
    ----------
    *pats : Pattern or str
        The patterns (strings are read as mini-notation).

    Returns
    -------
    Pattern
        All of their events together.

    Examples
    --------
    >>> from pytidal import stack
    >>> sorted(e.value for e in stack("a", "b").first_cycle())
    ['a', 'b']
    """
    pats = [reify(p) for p in pats]
    return Pattern(lambda span: [e for p in pats for e in p.query(span)])


def slowcat(*pats) -> Pattern:
    """Play patterns one after the other, one cycle each.

    Parameters
    ----------
    *pats : Pattern or str
        The patterns; cycle ``k`` plays pattern ``k`` modulo the count, and each pattern continues from where it left
        off, not from its start.

    Returns
    -------
    Pattern
        The concatenation. Also available as :data:`cat`.

    Examples
    --------
    >>> from pytidal import slowcat
    >>> p = slowcat("a", "b")
    >>> [e.value for e in p.first_cycle(0)], [e.value for e in p.first_cycle(1)]
    (['a'], ['b'])
    """
    pats = [reify(p) for p in pats]
    n = len(pats)
    if n == 0:
        return silence

    def query(span):
        out = []
        for a in span.span_cycles():
            cyc = math.floor(a.begin)
            i = cyc % n
            offset = cyc - (cyc - i) // n
            events = pats[i].query(_span(a.begin - offset, a.end - offset))
            if offset:
                out.extend(_shifted(e, offset) for e in events)
            else:
                out.extend(events)
        return out

    return Pattern(query)


def fastcat(*pats) -> Pattern:
    """Squeeze patterns into one cycle, one after the other.

    Parameters
    ----------
    *pats : Pattern or str
        The patterns; each takes an equal share of the cycle.

    Returns
    -------
    Pattern
        The sequence. Also available as :data:`seq` and :data:`sequence`.

    Examples
    --------
    >>> from pytidal import seq
    >>> [e.value for e in seq("a", "b", "c").first_cycle()]
    ['a', 'b', 'c']
    """
    if not pats:
        return silence
    return slowcat(*pats).fast(len(pats))


def timecat(*pairs) -> Pattern:
    """Squeeze patterns into one cycle, each with a share of the cycle given by a weight.

    Parameters
    ----------
    *pairs : tuple of (number, Pattern or str)
        ``(weight, pattern)`` pairs; a pattern with weight 3 gets three times the time of one with weight 1.

    Returns
    -------
    Pattern
        The weighted sequence.

    Examples
    --------
    >>> from pytidal import timecat
    >>> [(str(e.whole.begin), e.value) for e in timecat((3, "a"), (1, "b")).first_cycle()]
    [('0', 'a'), ('3/4', 'b')]
    """
    items = [(F(w), reify(p)) for w, p in pairs]
    total = sum((w for w, _ in items), Fraction(0))
    if total == 0:
        return silence
    pos = Fraction(0)
    out = []
    for w, p in items:
        out.append(p.compress(pos / total, (pos + w) / total))
        pos += w
    return stack(*out)


def arrange(*sections, loop_from=None) -> Pattern:
    """Lay patterns out in time, a given number of cycles each, and loop the whole.

    Parameters
    ----------
    *sections : tuple
        ``(cycles, pattern)`` or ``(name, cycles, pattern)``. Give a section a name to be able to jump to it while
        playing (``goto("chorus")``). Each section runs its own cycles 0, 1, 2 ... in order, so ``<a b>`` inside a
        section starts at ``a``.
    loop_from : str or number, optional
        A section name or cycle number. The song plays once, then keeps repeating from there: an intro that plays one
        time followed by a body that loops.

    Returns
    -------
    Pattern
        The song. It has the attributes ``marks`` (section name to first cycle), ``length`` (cycles before it loops)
        and, with ``loop_from``, ``loop_start``.

    Raises
    ------
    ValueError
        If two sections have the same name, if ``loop_from`` names no section or lies outside the song.

    Examples
    --------
    >>> from pytidal import arrange
    >>> song = arrange(("intro", 2, "a"), ("verse", 4, "b"))
    >>> song.length, song.marks["verse"]
    (Fraction(6, 1), Fraction(2, 1))
    """
    secs, names = [], []
    for section in sections:
        if len(section) == 3:                      # ("chorus", 8, pattern): a named section
            name, cycles, pat = section
        else:
            (cycles, pat), name = section, None
        secs.append((F(cycles), reify(pat)))
        names.append(name)
    total = sum((c for c, _ in secs), Fraction(0))
    if total == 0:
        return silence
    marks, start = {}, Fraction(0)
    for name, (cycles, _) in zip(names, secs):
        if name is not None:
            if name in marks:
                raise ValueError(f"two sections are both called {name!r}")
            marks[name] = start
        start += cycles
    result = timecat(*[(c, p.fast(c)) for c, p in secs]).slow(total)
    result.marks = marks        # section name -> first cycle; goto("chorus") uses these
    result.length = total       # the song loops after this many cycles
    if loop_from is not None:
        if isinstance(loop_from, str):
            if loop_from not in marks:
                raise ValueError(f"loop_from={loop_from!r}: no section with that name; sections: {', '.join(marks) or 'none named'}")
            start = marks[loop_from]
        else:
            start = F(loop_from)
        if not 0 <= start < total:
            raise ValueError("loop_from must be a cycle inside the song")
        if start > 0:
            result = _intro_then_loop(result, total, start, marks)
    return result


def _intro_then_loop(base: Pattern, total: Fraction, start: Fraction, marks: dict) -> Pattern:
    """Play `base` (period `total`) once, then repeat its stretch from `start` to the end for ever."""
    body = total - start

    def query(span):
        if span.end <= total and not (span.begin == span.end and span.begin >= total):
            return base.query(span)
        out, cur = [], span.begin
        while True:
            if cur < total:
                hi = min(span.end, total)
                shift = Fraction(0)
            else:
                k = math.floor((cur - total) / body)
                hi = min(span.end, total + (k + 1) * body)
                shift = (k + 1) * body
            if span.begin == span.end:
                hi = cur
            for e in base.query(Span(cur - shift, hi - shift)):
                if shift:
                    e = Event(None if e.whole is None else Span(e.whole.begin + shift, e.whole.end + shift),
                              Span(e.part.begin + shift, e.part.end + shift), e.value, e.context)
                out.append(e)
            if hi >= span.end:
                return out
            cur = hi

    result = Pattern(query)
    result.marks = marks
    result.length = total
    result.loop_start = start
    return result


def _converge(n: int) -> list:
    """0, n-1, 1, n-2, ...: from both ends towards the middle."""
    out, lo, hi = [], 0, n - 1
    while lo <= hi:
        out.append(lo)
        if hi != lo:
            out.append(hi)
        lo, hi = lo + 1, hi - 1
    return out


def _with_last(indices: list, n: int) -> list:
    """Each index followed by the top note: the 'pinky' modes."""
    return [i for x in indices for i in (x, n - 1)]


def _with_first(indices: list) -> list:
    """Each index preceded by the bottom note: the 'thumb' modes."""
    return [i for x in indices for i in (0, x)]


def _shuffled(values: list) -> "Pattern":
    """Each of ``values`` once per cycle, in an order that is random but fixed for a given cycle."""
    n = len(values)

    def query(span):
        out = []
        for cycle in range(math.floor(span.begin), math.ceil(span.end)):
            part = Span(max(span.begin, Fraction(cycle)), min(span.end, Fraction(cycle + 1)))
            if part.begin >= part.end:
                continue
            order = sorted(range(n), key=lambda i: _time_to_rand(cycle + (i + 0.5) / (n + 1)))
            out += fastcat(*[pure(values[i]) for i in order]).query(part)
        return out

    return Pattern(query)


#: The arpeggio modes that choose their order at random.
RANDOM_ARP_MODES = ("random", "shuffle")

_ARP_MODES = {
    "up": lambda n: list(range(n)),
    "down": lambda n: list(range(n - 1, -1, -1)),
    "updown": lambda n: list(range(n)) + list(range(n - 2, 0, -1)),
    "downup": lambda n: list(range(n - 1, -1, -1)) + list(range(1, n - 1)),
    "up&down": lambda n: list(range(n)) + list(range(n - 1, -1, -1)),
    "down&up": lambda n: list(range(n - 1, -1, -1)) + list(range(n)),
    "converge": _converge,
    "diverge": lambda n: _converge(n)[::-1],
    "disconverge": lambda n: _converge(n) + _converge(n)[::-1][1:],
    "pinkyup": lambda n: _with_last(list(range(n - 1)), n),
    "pinkyupdown": lambda n: _with_last(list(range(n - 1)) + list(range(n - 2, -1, -1)), n),
    "thumbup": lambda n: _with_first(list(range(1, n))),
    "thumbupdown": lambda n: _with_first(list(range(1, n)) + list(range(n - 2, 0, -1))),
}

#: Alias of :func:`slowcat`.
cat = slowcat
#: Aliases of :func:`fastcat`.
seq = sequence = fastcat


def polymeter(steps, *seqs) -> Pattern:
    """Play several sequences against each other with the same step length.

    Parameters
    ----------
    steps : number
        How many steps of each sequence fit in a cycle.
    *seqs : list of Pattern or str
        The sequences, each a list of patterns.

    Returns
    -------
    Pattern
        The sequences stacked, each sped up or down to ``steps`` steps per cycle.
    """
    out = []
    for s in seqs:
        if not s:
            continue
        out.append(fastcat(*s).fast(F(steps) / len(s)))
    return stack(*out)


def bjorklund(k: int, n: int) -> list[bool]:
    """The Euclidean rhythm of ``k`` pulses over ``n`` steps.

    Parameters
    ----------
    k : int
        The number of pulses (clamped to ``0..n``).
    n : int
        The number of steps.

    Returns
    -------
    list of bool
        ``True`` on the steps that have a pulse, spread as evenly as possible (Tidal's algorithm).

    Examples
    --------
    >>> from pytidal import bjorklund
    >>> ''.join('x' if b else '.' for b in bjorklund(3, 8))
    'x..x..x.'
    """
    k = max(0, min(k, n))
    xs = [[True] for _ in range(k)]
    ys = [[False] for _ in range(n - k)]
    i, j = k, n - k
    while min(i, j) > 1:
        if i > j:  # left
            head, rest = xs[:j], xs[j:]
            xs, ys = [a + b for a, b in zip(head, ys)], rest
            i, j = j, i - j
        else:  # right
            head, rest = ys[:i], ys[i:]
            xs, ys = [a + b for a, b in zip(xs, head)], rest
            i, j = i, j - i
    return [b for group in xs + ys for b in group]


# ---- signals -----------------------------------------------------------------------------------------------
def signal(f: Callable[[float], Any]) -> Pattern:
    """A continuous pattern made from a function of time.

    Parameters
    ----------
    f : callable
        ``f(t)`` takes the time in cycles (the middle of the queried span) and returns the value.

    Returns
    -------
    Pattern
        A pattern of events without a whole. Use :meth:`Pattern.segment` to turn it into notes.

    Examples
    --------
    >>> from pytidal import signal
    >>> [e.value for e in signal(lambda t: t * 2).segment(2).first_cycle()]
    [0.5, 1.5]
    """
    return Pattern(lambda span: [Event(None, span, f(float(span.begin + (span.end - span.begin) / 2)))])


def steady(value) -> Pattern:
    """A continuous pattern that always has the same value.

    Parameters
    ----------
    value : object
        The value.

    Returns
    -------
    Pattern
        A signal with a constant value.
    """
    return Pattern(lambda span: [Event(None, span, value)])


def _i32(x: int) -> int:
    x &= 0xFFFFFFFF
    return x - 0x100000000 if x & 0x80000000 else x


def _xorwise(x: int) -> int:
    a = _i32(_i32(x << 13) ^ x)
    b = _i32((a >> 17) ^ a)
    return _i32(_i32(b << 5) ^ b)


def _time_to_rand(t: float) -> float:
    frac = t / 300 - math.floor(t / 300)
    seed = _xorwise(int(frac * 536870912))
    return abs(math.fmod(seed, 536870912) / 536870912)


#: A sine wave from 0 to 1, one period per cycle, starting at 0.5 and rising.
sine = signal(lambda t: (math.sin(t * 2 * math.pi) + 1) / 2)
#: A sine wave a quarter of a cycle ahead of :data:`sine` (starts at its peak).
cosine = sine.early(Fraction(1, 4))
#: A ramp from 0 to 1 once per cycle.
saw = signal(lambda t: t - math.floor(t))
#: A ramp from 1 down to 0 once per cycle.
isaw = signal(lambda t: 1 - (t - math.floor(t)))
#: A triangle wave from 0 to 1 and back, once per cycle.
tri = fastcat(saw, isaw)
#: A square wave: 0 in the first half of each cycle, 1 in the second.
square = signal(lambda t: math.floor((t * 2) % 2))
#: Random numbers from 0 to 1, the same every time the song plays.
rand = signal(_time_to_rand)


def irand(n) -> Pattern:
    """Random whole numbers.

    Parameters
    ----------
    n : int, str or Pattern
        The upper limit: values are ``0`` to ``n - 1``.

    Returns
    -------
    Pattern
        A signal of integers. The sequence is the same each time the song plays; use :meth:`Pattern.segment` to pick
        how often it changes.

    Examples
    --------
    >>> from pytidal import irand
    >>> all(0 <= e.value < 8 for e in irand(8).segment(8).first_cycle())
    True
    """
    return reify(n).fmap(lambda k: rand.fmap(lambda r: math.floor(r * k))).inner_join()


def choose_by(pat: Pattern, xs) -> Pattern:
    """Pick values from a list using a pattern of numbers from 0 to 1.

    Parameters
    ----------
    pat : Pattern
        The source of numbers, for example ``rand`` or ``sine``.
    xs : sequence
        The values to choose from.

    Returns
    -------
    Pattern
        For a number ``r`` the value at index ``floor(r * len(xs))``.
    """
    xs = list(xs)
    return reify(pat).fmap(lambda r: xs[min(int(r * len(xs)), len(xs) - 1)])


def choose(*xs) -> Pattern:
    """Pick a random value from a list.

    Parameters
    ----------
    *xs : object
        The values to choose from.

    Returns
    -------
    Pattern
        A signal that picks one of the values at random; use :meth:`Pattern.segment` for how often.

    Examples
    --------
    >>> from pytidal import choose
    >>> {e.value for e in choose("a", "b").segment(16).first_cycle()} <= {"a", "b"}
    True
    """
    return choose_by(rand, xs)


def choose_in_with(pat: Pattern, pats) -> Pattern:
    """Pick one of several patterns using a pattern of numbers from 0 to 1.

    Parameters
    ----------
    pat : Pattern
        The source of numbers.
    pats : sequence of Pattern or str
        The patterns to choose from.

    Returns
    -------
    Pattern
        The chosen patterns, taking the rhythm from them.
    """
    pats = [reify(p) for p in pats]
    return choose_by(pat, pats).inner_join()
