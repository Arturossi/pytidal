"""Mini-notation: write a rhythm as a short string.

``"bd*2 [sn cp]"`` is two kicks, then a snare and a clap squeezed into one step. The notation is read into a
:class:`~pytidal.pattern.Pattern`; every control and pattern method that takes a pattern also takes such a string.

* ``a b``: steps of equal length in one cycle
* ``[a b]``: a group, squeezed into one step
* ``a*2``: repeat (faster); ``a/2``: slower
* ``<a b>``: one of them each cycle, in turn
* ``a . b``: a dot splits the cycle into feet of equal length
* ``~``: a rest
* ``a?``: play with a 50 percent chance (``a?0.2`` for 20)
* ``a(3,8)``: a Euclidean rhythm, 3 pulses in 8 steps
* ``a,b``: play together (a chord when inside a group)
* ``{a b}%4``: a polymeter with 4 steps per cycle
* ``a@3``: a step three times as long; ``a!2``: repeat the step
* ``0 .. 3``: a range of numbers

Examples
--------
>>> from pytidal import mini
>>> [e.value for e in mini("bd*2 [sn cp]").first_cycle()]
['bd', 'bd', 'sn', 'cp']
>>> [e.value for e in mini("<a b>").first_cycle(1)]
['b']
"""
from __future__ import annotations

import re
from fractions import Fraction
from functools import lru_cache

from .pattern import (Pattern, choose_in_with, fastcat, pure, rand, silence, stack,
                      timecat, F)


class MiniError(ValueError):
    """Raised when a mini-notation string cannot be read.

    The message names the unexpected text, where it is, and the whole string.
    """
    pass


_TOKEN = re.compile(
    r"""
    (?P<ws>\s*)
    (?:
        (?P<num>-?(?:\d+(?:\.\d+)?|\.\d+))(?![A-Za-z0-9_#:'\-]|\.\d)
      | (?P<range>\.\.)
      | (?P<word>[A-Za-z_#'][A-Za-z0-9_#.:'\-]*|\d[A-Za-z0-9_#.:'\-]*)
      | (?P<dot>\.)
      | (?P<sym>[\[\]<>{}(),|*/!@?~%])
    )
    """,
    re.X,
)


class _Tok:
    __slots__ = ("kind", "text", "ws", "pos")

    def __init__(self, kind, text, ws, pos):
        self.kind, self.text, self.ws, self.pos = kind, text, ws, pos

    def __repr__(self):
        return f"{self.kind}:{self.text}"


def _tokenize(src: str) -> list[_Tok]:
    toks, pos = [], 0
    while True:
        rest = src[pos:]
        if not rest.strip():
            break
        m = _TOKEN.match(src, pos)
        if not m:
            raise MiniError(f"unexpected character {src[pos:pos + 1]!r} at {pos} in {src!r}")
        for kind in ("num", "range", "word", "dot", "sym"):
            if m.group(kind) is not None:
                toks.append(_Tok(kind, m.group(kind), bool(m.group("ws")), m.start(kind)))
                break
        pos = m.end()
    toks.append(_Tok("eof", "", True, len(src)))
    return toks


class _Step:
    __slots__ = ("weight", "pat", "num")

    def __init__(self, pat: Pattern, num=None, weight=1):
        self.pat, self.num, self.weight = pat, num, Fraction(weight)

    def copy(self):
        return _Step(self.pat, self.num, self.weight)


class _Seq:
    def __init__(self, steps, groups=None):
        self.steps = steps
        self.groups = groups  # list of lists of steps when "." separators are used

    def step_count(self) -> Fraction:
        if self.groups is not None:
            return Fraction(len(self.groups))
        return sum((s.weight for s in self.steps), Fraction(0))

    def to_pattern(self) -> Pattern:
        if self.groups is not None:
            return fastcat(*[_Seq(g).to_pattern() for g in self.groups])
        if not self.steps:
            return silence
        if all(s.weight == 1 for s in self.steps):
            if len(self.steps) == 1:
                return self.steps[0].pat
            return fastcat(*[s.pat for s in self.steps])
        return timecat(*[(s.weight, s.pat) for s in self.steps])

    def constant(self):
        """The plain number when this sequence is just one numeric literal."""
        if self.groups is None and len(self.steps) == 1 and self.steps[0].num is not None:
            return self.steps[0].num
        return None


def _to_num(text: str):
    return float(text) if "." in text else int(text)


class LocStr(str):
    """A string that knows where it was written.

    The browser view wraps the strings of your code in this class (``loc_id`` is an id it makes up) so that each note can
    be traced back to the exact characters that made it: see :attr:`~pytidal.pattern.Event.context` and :func:`mini_at`.
    It behaves like a normal ``str`` otherwise.

    Parameters
    ----------
    text : str
        The string.
    loc_id : int
        The id of the place in the text.
    """

    loc_id: int

    def __new__(cls, text: str, loc_id: int):
        obj = super().__new__(cls, text)
        obj.loc_id = loc_id
        return obj


class LocFloat(float):
    """A decimal number that knows where it was written (see :class:`LocStr`).

    Parameters
    ----------
    value : float
        The number.
    loc_id : int
        The id of the place in the text.
    text : str
        The characters it was written with (``"0.8"``).
    """

    loc_id: int
    loc_text: str

    def __new__(cls, value: float, loc_id: int, text: str):
        obj = super().__new__(cls, value)
        obj.loc_id, obj.loc_text = loc_id, text
        return obj


class LocInt(int):
    """A whole number that knows where it was written (see :class:`LocStr`).

    Parameters
    ----------
    value : int
        The number.
    loc_id : int
        The id of the place in the text.
    text : str
        The characters it was written with (``"1"``).
    """

    loc_id: int
    loc_text: str

    def __new__(cls, value: int, loc_id: int, text: str):
        obj = super().__new__(cls, value)
        obj.loc_id, obj.loc_text = loc_id, text
        return obj


def mark_location(value, loc_id: int, text: str | None = None):
    """Make a string or a number that knows where it was written.

    Parameters
    ----------
    value : str, int or float
        What the code wrote.
    loc_id : int
        The id of the place in the text.
    text : str, optional
        For a number, the characters it was written with (needed to edit it); ignored for strings.

    Returns
    -------
    LocStr, LocInt, LocFloat or object
        The same value, carrying ``loc_id``; anything else (a ``bool``, a list, ...) is returned unchanged.

    Examples
    --------
    >>> from pytidal.mini import mark_location
    >>> x = mark_location(0.8, 7, "0.8")
    >>> (x + 1, x.loc_id, x.loc_text)
    (1.8, 7, '0.8')
    """
    if isinstance(value, str):
        return LocStr(value, loc_id)
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return LocInt(value, loc_id, text if text is not None else str(value))
    if isinstance(value, float):
        return LocFloat(value, loc_id, text if text is not None else repr(float(value)))
    return value


class _Parser:
    def __init__(self, src: str, loc_id: int | None = None):
        self.src = src
        self.toks = _tokenize(src)
        self.i = 0
        self.seed = 0
        self.loc_id = loc_id

    def where(self, tok: "_Tok") -> tuple:
        """The origin of an atom: ((string id, first character, end),) when the string's place is known."""
        return () if self.loc_id is None else ((self.loc_id, tok.pos, tok.pos + len(tok.text)),)

    # -- token helpers
    def peek(self) -> _Tok:
        return self.toks[self.i]

    def take(self) -> _Tok:
        t = self.toks[self.i]
        self.i += 1
        return t

    def at_sym(self, *syms) -> bool:
        t = self.peek()
        return t.kind == "sym" and t.text in syms

    def expect_sym(self, sym: str):
        t = self.take()
        if t.kind != "sym" or t.text != sym:
            raise MiniError(f"expected {sym!r} at {t.pos} in {self.src!r}")

    def next_seed(self) -> int:
        s = self.seed
        self.seed += 1
        return s

    # -- grammar
    def parse_top(self) -> Pattern:
        seqs, sep = self.parse_stackish(None)
        return self.combine(seqs, sep)

    def combine(self, seqs, sep) -> Pattern:
        pats = [s.to_pattern() for s in seqs]
        if len(pats) == 1:
            return pats[0]
        if sep == "|":
            seed = self.next_seed()
            return choose_in_with(rand.segment(1).early(Fraction(seed, 10000)), pats)
        return stack(*pats)

    def parse_stackish(self, close):
        seqs = [self.parse_sequence()]
        sep = None
        while self.at_sym(",", "|"):
            s = self.take().text
            if sep is not None and s != sep:
                raise MiniError(f"cannot mix ',' and '|' in {self.src!r}")
            sep = s
            seqs.append(self.parse_sequence())
        if close is None:
            if self.peek().kind != "eof":
                raise MiniError(f"unexpected {self.peek().text!r} at {self.peek().pos} in {self.src!r}")
        else:
            self.expect_sym(close)
        return seqs, sep

    def parse_sequence(self) -> _Seq:
        steps: list[_Step] = []
        groups = None
        while True:
            t = self.peek()
            if t.kind == "eof" or (t.kind == "sym" and t.text in ")]>},|"):
                break
            if t.kind == "dot":
                self.take()
                groups = groups or []
                groups.append(steps)
                steps = []
                continue
            if t.kind == "word" and t.text == "_":
                self.take()
                if not steps:
                    raise MiniError(f"'_' with nothing to extend in {self.src!r}")
                steps[-1].weight += 1
                continue
            if t.kind == "range":
                self.take()
                nxt = self.take()
                if not steps or steps[-1].num is None or nxt.kind != "num":
                    raise MiniError(f"'..' needs numbers on both sides in {self.src!r}")
                a, b = int(steps.pop().num), int(_to_num(nxt.text))
                rng = range(a, b + 1) if a <= b else range(a, b - 1, -1)
                steps.extend(_Step(pure(v), v) for v in rng)
                continue
            steps.extend(self.parse_step())
        if groups is not None:
            groups.append(steps)
            return _Seq([], [g for g in groups if g])
        return _Seq(steps)

    def parse_factor(self):
        """A number, or a [..] / <..> group, used after * / % ."""
        t = self.peek()
        if t.kind == "num":
            self.take()
            return _to_num(t.text)
        if self.at_sym("[", "<"):
            return self.parse_term().pat
        raise MiniError(f"expected a number or group at {t.pos} in {self.src!r}")

    def parse_step(self) -> list[_Step]:
        step = self.parse_term()
        reps = 1
        while True:
            t = self.peek()
            if t.kind != "sym":
                break
            if t.text == "*":
                self.take()
                step = _Step(step.pat.fast(self.parse_factor()), None, step.weight)
            elif t.text == "/":
                self.take()
                step = _Step(step.pat.slow(self.parse_factor()), None, step.weight)
            elif t.text == "!":
                self.take()
                n = self.peek()
                if n.kind == "num" and not n.ws:
                    self.take()
                    reps = int(_to_num(n.text))
                else:
                    reps += 1
            elif t.text == "@":
                self.take()
                n = self.take()
                if n.kind != "num":
                    raise MiniError(f"'@' needs a number in {self.src!r}")
                step.weight = F(_to_num(n.text))
            elif t.text == "?":
                self.take()
                n = self.peek()
                prob = 0.5
                if n.kind == "num" and not n.ws:
                    self.take()
                    prob = float(n.text)
                seed = self.next_seed()
                step = _Step(step.pat.degrade_by_with(rand.early(Fraction(seed, 10000)), prob),
                             None, step.weight)
            elif t.text == "(":
                self.take()
                args = [self.parse_sequence()]
                while self.at_sym(","):
                    self.take()
                    args.append(self.parse_sequence())
                self.expect_sym(")")
                if not 2 <= len(args) <= 3:
                    raise MiniError(f"euclid needs 2 or 3 arguments in {self.src!r}")
                vals = [a.constant() if a.constant() is not None else a.to_pattern() for a in args]
                step = _Step(step.pat.euclid(*vals), None, step.weight)
            else:
                break
        return [step.copy() for _ in range(reps)]

    def parse_term(self) -> _Step:
        t = self.take()
        if t.kind == "num":
            v = _to_num(t.text)
            return _Step(pure(v, self.where(t)), v)
        if t.kind == "word":
            return _Step(pure(t.text, self.where(t)))
        if t.kind == "sym":
            if t.text == "~":
                return _Step(silence)
            if t.text == "[":
                seqs, sep = self.parse_stackish("]")
                return _Step(self.combine(seqs, sep))
            if t.text == "<":
                seqs, _ = self.parse_stackish(">")
                return _Step(stack(*[s.to_pattern().fast(1 / s.step_count()) for s in seqs if s.step_count()]))
            if t.text == "{":
                seqs, _ = self.parse_stackish("}")
                base = seqs[0].step_count()
                target = base
                if self.at_sym("%"):
                    self.take()
                    target = self.parse_factor()
                pats = []
                for s in seqs:
                    c = s.step_count()
                    if not c:
                        continue
                    if isinstance(target, Pattern):
                        factor = target.fmap(lambda x, c=c: F(x) / c)
                    else:
                        factor = F(target) / c
                    pats.append(s.to_pattern().fast(factor))
                return _Step(stack(*pats))
        raise MiniError(f"unexpected {t.text!r} at {t.pos} in {self.src!r}")


@lru_cache(maxsize=1024)
def mini(src: str) -> Pattern:
    """Read a mini-notation string into a pattern.

    Parameters
    ----------
    src : str
        The notation, for example ``"bd*2 [sn cp]"``. Results are cached, so reading the same string again is free.

    Returns
    -------
    Pattern
        The pattern. Words stay strings, numbers become ``int`` or ``float``.

    Raises
    ------
    MiniError
        If the string is not valid notation (an unclosed bracket, an unknown symbol, ...).

    Examples
    --------
    >>> from pytidal import mini
    >>> [e.value for e in mini("1 2.5 ~ 4").first_cycle()]
    [1, 2.5, 4]
    """
    return _Parser(src).parse_top()


@lru_cache(maxsize=2048)
def mini_at(src: str, loc_id: int) -> Pattern:
    """Read a mini-notation string, remembering where each note comes from.

    Parameters
    ----------
    src : str
        The notation.
    loc_id : int
        An id for the place the string sits in the text.

    Returns
    -------
    Pattern
        Like :func:`mini`, but every event's ``context`` is ``((loc_id, start, end), ...)``: the characters of ``src``
        that made it. Used by the browser view to light up the code that is sounding and to edit it from the piano roll.
    """
    return _Parser(src, loc_id).parse_top()
