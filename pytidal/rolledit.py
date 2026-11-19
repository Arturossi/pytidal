"""Editing the code from the piano roll: the text changes that a drag, a delete or a new note in the roll stand for.

A note on the roll knows which characters of the code made it (see :attr:`~pytidal.pattern.Event.context`). Moving it
up or down changes the note name there; deleting it turns it into a rest (``~``); moving it sideways swaps two steps of
the sequence it comes from; double-clicking an empty step puts a note in a rest. Everything here works on plain text and
returns plain text: no code is run. What cannot be done safely (a sequence with brackets, ``*``, ``<>``, a pattern that
is transformed so that its steps cannot be told apart) is refused with an :class:`EditError` whose message says what to
do by hand.

Examples
--------
>>> from pytidal.rolledit import shift_atom, swap_tokens
>>> shift_atom("e3", 2)
'f#3'
>>> swap_tokens("c3 e3 ~ g3", 1, 2)
'c3 ~ e3 g3'
"""
from __future__ import annotations

import re
import statistics

from .controls import SCALES, note_to_midi, scale_degree

SHARP_NAMES = ["c", "c#", "d", "d#", "e", "f", "f#", "g", "g#", "a", "a#", "b"]
FLAT_NAMES = ["c", "db", "d", "eb", "e", "f", "gb", "g", "ab", "a", "bb", "b"]
_NOTE = re.compile(r"^([a-gA-G])([#sbf]*)(-?\d+)?$")
_TOKEN = re.compile(r"[A-Za-z0-9_#.:'\-]+|~")


class EditError(ValueError):
    """The edit cannot be made.

    The message says why and what to do instead; the browser view shows it under the piano roll.
    """


# ---- plain sequences ("c3 e3 ~ g3") ----------------------------------------------------------------------------
def flat_tokens(text: str):
    """Split a plain sequence of steps into its words.

    Parameters
    ----------
    text : str
        The text of a mini-notation string, for example ``"c3 e3 ~ g3"``.

    Returns
    -------
    list of tuple or None
        ``(start, end, token)`` for each step, with the character positions in ``text``; or ``None`` when the text uses
        any mini-notation operator (brackets, ``* / ! @ ? , | %``, ranges and so on), because only plain sequences can have
        their steps moved safely.

    Examples
    --------
    >>> from pytidal.rolledit import flat_tokens
    >>> flat_tokens("c3 ~ g3")
    [(0, 2, 'c3'), (3, 4, '~'), (5, 7, 'g3')]
    >>> flat_tokens("c3*2 g3") is None
    True
    """
    out = []
    for m in re.finditer(r"\S+", text):
        token = m.group(0)
        if not _TOKEN.fullmatch(token) or set(token) <= {"_", "."} or ".." in token:
            return None
        out.append((m.start(), m.end(), token))
    return out or None


def token_index(tokens: list, offset: int):
    """Find the step that contains a character position.

    Parameters
    ----------
    tokens : list of tuple
        The result of :func:`flat_tokens`.
    offset : int
        A character position in the text.

    Returns
    -------
    int or None
        The index of the step, or ``None`` when the position is in no step (a space).
    """
    for i, (a, b, _) in enumerate(tokens):
        if a <= offset < b:
            return i
    return None


def replace_range(text: str, a: int, b: int, new: str) -> str:
    """Replace a stretch of text.

    Parameters
    ----------
    text : str
        The text.
    a, b : int
        The start and end of the stretch to replace.
    new : str
        The replacement.

    Returns
    -------
    str
        ``text[:a] + new + text[b:]``.
    """
    return text[:a] + new + text[b:]


def swap_tokens(text: str, i: int, j: int) -> str:
    """Exchange two steps of a plain sequence.

    Parameters
    ----------
    text : str
        The sequence, for example ``"c3 e3 ~ g3"``.
    i, j : int
        The indices of the two steps.

    Returns
    -------
    str
        The sequence with the two steps swapped (a note and a rest, or two notes).

    Raises
    ------
    EditError
        If the text is not a plain sequence or an index is outside it.

    Examples
    --------
    >>> from pytidal.rolledit import swap_tokens
    >>> swap_tokens("a b c", 0, 2)
    'c b a'
    """
    tokens = flat_tokens(text)
    if tokens is None:
        raise EditError("only a plain sequence like \"c3 e3 ~ g3\" can have its steps moved")
    if not (0 <= i < len(tokens) and 0 <= j < len(tokens)):
        raise EditError("that step is outside the sequence")
    if i == j:
        return text
    first, second = sorted([tokens[i], tokens[j]])                    # by position in the text
    return text[:first[0]] + second[2] + text[first[1]:second[0]] + first[2] + text[second[1]:]


# ---- notes ---------------------------------------------------------------------------------------------------------
def key_name(key: int, flats: bool = False) -> str:
    """The name of a MIDI note, in the library's octave numbering.

    Parameters
    ----------
    key : int
        The MIDI note number (48 is ``c3``).
    flats : bool, default False
        Use flats (``db``) instead of sharps (``c#``).

    Returns
    -------
    str
        The note name.

    Examples
    --------
    >>> from pytidal.rolledit import key_name
    >>> key_name(48), key_name(49), key_name(49, flats=True)
    ('c3', 'c#3', 'db3')
    """
    return f"{(FLAT_NAMES if flats else SHARP_NAMES)[key % 12]}{key // 12 - 1}"


def is_note_name(text: str) -> bool:
    """Whether a word is a note name like ``c3`` or ``ef4``.

    Parameters
    ----------
    text : str
        The word.

    Returns
    -------
    bool
        ``True`` if it is a note name.
    """
    return bool(_NOTE.match(text))


def shift_atom(atom: str, delta: int) -> str:
    """Move a note name or number by some semitones, keeping its style.

    Parameters
    ----------
    atom : str
        A note name (``"e3"``, ``"Eb4"``) or a number (``"60"``).
    delta : int
        The number of semitones to move by (negative is down).

    Returns
    -------
    str
        The new note, written like the old one (flats stay flats, a capital stays a capital, a name without an octave stays
        without one).

    Raises
    ------
    EditError
        If ``atom`` is neither a note nor a number, or the result leaves the MIDI range.

    Examples
    --------
    >>> from pytidal.rolledit import shift_atom
    >>> shift_atom("eb3", 1), shift_atom("60", -2)
    ('e3', '58')
    """
    m = _NOTE.match(atom)
    if m:
        flats = any(c in "bf" for c in m.group(2))
        key = int(note_to_midi(atom)) + delta
        if not 0 <= key <= 127:
            raise EditError("that note would be outside the range of MIDI notes")
        name = key_name(key, flats)
        if m.group(3) is None and key // 12 - 1 == 3:                 # written without an octave: keep it that way
            name = name[:-1]
        return name.upper() if atom[0].isupper() else name
    try:
        value = float(atom)
    except ValueError:
        raise EditError(f"{atom!r} is not a note name or a number, so its pitch cannot be changed here") from None
    value += delta
    return str(int(value)) if "." not in atom else str(value)


def parse_scale(text: str):
    """Read a scale name such as ``"C:minor"``.

    Parameters
    ----------
    text : str
        ``"root:scale"``; the root defaults to ``c`` and the scale to ``major``.

    Returns
    -------
    tuple of str
        ``(root, scale name)``, with the scale name in lower case.

    Raises
    ------
    EditError
        If the scale is not known.

    Examples
    --------
    >>> from pytidal.rolledit import parse_scale
    >>> parse_scale("C:Minor"), parse_scale("")
    (('C', 'minor'), ('c', 'major'))
    """
    root, _, name = str(text).partition(":")
    name = (name or "major").lower().replace(" ", "_")
    if name not in SCALES:
        raise EditError(f"unknown scale {name!r}")
    return (root or "c"), name


def shift_degree(atom: str, delta: int, key_now: float, scale_text: str) -> str:
    """Move a scale degree towards the note a drag asked for.

    Parameters
    ----------
    atom : str
        The degree as written in the code (``"2"``).
    delta : int
        How many semitones the note was dragged by (negative is down).
    key_now : float
        The MIDI note the degree sounds as now.
    scale_text : str
        The scale (``"C:minor"``).

    Returns
    -------
    str
        The degree, in the direction of ``delta``, that comes closest to sounding ``delta`` semitones from where the note
        is now, so dragging by one row always moves it to the next degree.

    Raises
    ------
    EditError
        If ``atom`` is not a number or the scale is unknown.
    """
    try:
        degree = float(atom)
    except ValueError:
        raise EditError(f"{atom!r} is not a scale degree") from None
    if delta == 0:
        return atom
    root, name = parse_scale(scale_text)
    offset = key_now - scale_degree(root, name, degree)               # anything else added after the scale (add(note(12)))
    target = key_now + delta
    base = int(degree)
    options = range(base + 1, base + 25) if delta > 0 else range(base - 24, base)
    return str(min(options, key=lambda d: (abs(scale_degree(root, name, d) + offset - target), abs(d - base))))


def degree_for_key(key: float, scale_text: str, offset: float = 0.0) -> str:
    """The scale degree that sounds closest to a note.

    Parameters
    ----------
    key : float
        The MIDI note to match.
    scale_text : str
        The scale (``"C:minor"``).
    offset : float, default 0
        Anything added after the scale (``.add(note(12))`` is 12), in semitones.

    Returns
    -------
    str
        The degree as text, for putting into ``n("...")``.

    Examples
    --------
    >>> from pytidal.rolledit import degree_for_key
    >>> degree_for_key(53, "C:minor"), degree_for_key(48, "C:minor")
    ('3', '0')
    """
    root, name = parse_scale(scale_text)
    return str(min(range(-24, 49), key=lambda d: (abs(scale_degree(root, name, d) + offset - key), abs(d))))


# ---- finding the steps of a sequence in time -----------------------------------------------------------------------
def infer_grid(events: list, tokens: list):
    """Work out how the steps of a plain sequence line up with time.

    Parameters
    ----------
    events : list of tuple
        ``(character offset of the step, start, end)`` for the notes the sequence makes, in cycles.
    tokens : list of tuple
        The result of :func:`flat_tokens` for the sequence.

    Returns
    -------
    dict or None
        ``{"w": length of a step, "t0": time of step i0, "i0": a step index, "n": number of steps}`` when every note fits
        "step ``i`` is at ``t0 + (i - i0) * w``, plus whole repeats of the sequence"; ``None`` when the pattern is
        transformed so that the steps cannot be told apart.
    """
    if not events or not tokens:
        return None
    n = len(tokens)
    indices = []
    for offset, _, _ in events:
        i = token_index(tokens, offset)
        if i is None:
            return None
        indices.append(i)
    w = statistics.median(b - a for _, a, b in events)
    if w <= 0 or any(abs((b - a) - w) > 1e-6 + 1e-4 * w for _, a, b in events):
        return None
    i0, t0 = indices[0], events[0][1]
    for i, (_, a, _) in zip(indices, events):
        k = (a - t0) / w - (i - i0)
        if abs(k / n - round(k / n)) > 1e-3:
            return None
    return {"w": w, "t0": t0, "i0": i0, "n": n}


def step_at(grid: dict, t: float) -> int:
    """The step that covers a moment.

    Parameters
    ----------
    grid : dict
        The result of :func:`infer_grid`.
    t : float
        The time in cycles.

    Returns
    -------
    int
        The index of the step (the sequence repeats, so the answer is always inside it).
    """
    return int((grid["i0"] + round((t - grid["t0"]) / grid["w"])) % grid["n"])


def format_gain(value: float) -> str:
    """Write a volume the way a person would: at most two decimals, no trailing zeros.

    Parameters
    ----------
    value : float
        The volume; it is limited to 0 to 2 (the range of the faders).

    Returns
    -------
    str
        The text to put in the code.

    Examples
    --------
    >>> from pytidal.rolledit import format_gain
    >>> format_gain(0.8), format_gain(1.0), format_gain(0.333), format_gain(5), format_gain(-1)
    ('0.8', '1', '0.33', '2', '0')
    """
    text = f"{min(max(float(value), 0.0), 2.0):.2f}".rstrip("0").rstrip(".")
    return text or "0"
