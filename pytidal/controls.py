"""Controls (``s``, ``n``, ``note``, ``gain``, ...), note names and scales.

A control pattern's values are dicts such as ``{"s": "bd", "n": 3, "gain": 0.8}``, which the scheduler sends to the
output (SuperDirt over OSC, or the built-in synth). Every control exists twice: as a function that starts a pattern
(``gain(0.5)``) and as a method that sets it on an existing one (``s("bd").gain(0.5)``). :data:`CONTROL_DOCS` says
what each one does; the table below is generated from it.

.. pytidal-controls::
"""
from __future__ import annotations

import math
import re

from .pattern import Pattern, reify

_NOTE_RE = re.compile(r"^([a-gA-G])([#sbf]*)(-?\d+)?$")
_BASE = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}


def note_to_midi(name, default_octave: int = 3) -> float:
    """The MIDI number of a note name.

    Parameters
    ----------
    name : str, int or float
        A name such as ``"c3"``, ``"a4"``, ``"ef3"`` (e flat), ``"cs4"`` or ``"c#4"`` (c sharp), or a number, which is
        returned unchanged.
    default_octave : int, default 3
        The octave to use when the name has none (``"c"``).

    Returns
    -------
    float
        The MIDI note number, where 60 is ``"c4"`` (middle C) and 69 is ``"a4"`` (440 Hz).

    Raises
    ------
    ValueError
        If ``name`` is not a note name.

    Examples
    --------
    >>> from pytidal import note_to_midi
    >>> note_to_midi("c3"), note_to_midi("a4"), note_to_midi("ef3"), note_to_midi("cs4")
    (48, 69, 51, 61)
    """
    if isinstance(name, (int, float)):
        return name
    m = _NOTE_RE.match(str(name))
    if not m:
        raise ValueError(f"not a note name: {name!r}")
    letter, accidentals, octave = m.groups()
    semis = _BASE[letter.lower()]
    for a in accidentals:
        semis += 1 if a in "#s" else -1
    octave = int(octave) if octave is not None else default_octave
    return (octave + 1) * 12 + semis


def is_note_name(x) -> bool:
    """Whether a value is a note name like ``"c3"`` or ``"ef4"``.

    Parameters
    ----------
    x : object
        Any value.

    Returns
    -------
    bool
        ``True`` for strings that :func:`note_to_midi` can read.
    """
    return isinstance(x, str) and bool(_NOTE_RE.match(x))


def midi_to_freq(m: float) -> float:
    """The frequency of a MIDI note.

    Parameters
    ----------
    m : float
        A MIDI note number (fractions give pitches in between).

    Returns
    -------
    float
        The frequency in hertz, with 69 at 440 Hz and 12 notes per octave.

    Examples
    --------
    >>> from pytidal import midi_to_freq
    >>> midi_to_freq(69), round(midi_to_freq(81))
    (440.0, 880)
    """
    return 440.0 * 2 ** ((m - 69) / 12)


SCALES = {
    "major": [0, 2, 4, 5, 7, 9, 11],
    "ionian": [0, 2, 4, 5, 7, 9, 11],
    "minor": [0, 2, 3, 5, 7, 8, 10],
    "aeolian": [0, 2, 3, 5, 7, 8, 10],
    "dorian": [0, 2, 3, 5, 7, 9, 10],
    "phrygian": [0, 1, 3, 5, 7, 8, 10],
    "lydian": [0, 2, 4, 6, 7, 9, 11],
    "mixolydian": [0, 2, 4, 5, 7, 9, 10],
    "locrian": [0, 1, 3, 5, 6, 8, 10],
    "harmonic_minor": [0, 2, 3, 5, 7, 8, 11],
    "melodic_minor": [0, 2, 3, 5, 7, 9, 11],
    "pentatonic": [0, 2, 4, 7, 9],
    "major_pentatonic": [0, 2, 4, 7, 9],
    "minor_pentatonic": [0, 3, 5, 7, 10],
    "blues": [0, 3, 5, 6, 7, 10],
    "whole": [0, 2, 4, 6, 8, 10],
    "chromatic": list(range(12)),
}


def scale_degree(root: str, scale_name: str, degree) -> float:
    """The MIDI note of a degree of a scale.

    Parameters
    ----------
    root : str
        The note the scale starts on, for example ``"c3"``.
    scale_name : str
        A name from :data:`SCALES` (``"major"``, ``"minor"``, ``"dorian"``, ``"minor_pentatonic"``, ...); spaces are read as
        underscores and case does not matter.
    degree : int or float
        The degree, counted from 0 at the root. Degrees past the end of the scale go up an octave, negative ones go down.
        A fraction is rounded down.

    Returns
    -------
    float
        The MIDI note number.

    Raises
    ------
    KeyError
        If the scale is not known.

    Examples
    --------
    >>> from pytidal import scale_degree
    >>> [scale_degree("c3", "major", d) for d in (0, 2, 4, 7)]
    [48, 52, 55, 60]
    """
    intervals = SCALES[scale_name.lower().replace(" ", "_")]
    d = math.floor(degree)
    octave, idx = divmod(d, len(intervals))
    return note_to_midi(root) + 12 * octave + intervals[idx]


def as_params(value) -> dict:
    """Turn any event value into a dict of controls.

    Parameters
    ----------
    value : dict, number, str or bool
        A dict is copied; a number becomes ``{"note": value}``; a note name becomes ``{"note": midi}``; any other string
        becomes ``{"s": value}``; ``True`` and ``False`` become ``{}``.

    Returns
    -------
    dict
        The controls.

    Examples
    --------
    >>> from pytidal import as_params
    >>> as_params("bd"), as_params(60), as_params("c3")
    ({'s': 'bd'}, {'note': 60}, {'note': 48})
    """
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, bool):
        return {}
    if isinstance(value, (int, float)):
        return {"note": value}
    if isinstance(value, str):
        return {"note": note_to_midi(value)} if is_note_name(value) else {"s": value}
    return {"value": value}


_ALIASES = {"sound": "s", "lpf": "cutoff", "hpf": "hcutoff", "lpq": "resonance", "att": "attack",
            "rel": "release", "sus": "sustain", "dec": "decay", "delayfb": "delayfeedback",
            "delayt": "delaytime", "sz": "size", "roomsize": "size", "legato": "legato"}

CONTROL_NAMES = [
    "s", "n", "note", "freq", "gain", "pan", "speed", "cutoff", "hcutoff", "resonance", "attack",
    "release", "sustain", "decay", "legato", "orbit", "room", "size", "delay", "delaytime",
    "delayfeedback", "shape", "coarse", "crush", "vowel", "accelerate", "unit", "begin", "end",
    "cut", "channel", "squiz", "detune", "velocity", "fm", "fmh", "reverse",
    "chorus", "chorusrate", "chorusdepth", "phaser", "phaserdepth", "phasercenter", "phasersweep",
    "duck", "duckattack", "duckrelease", "ducked", "tailducked",
    "lpenv", "lpattack", "lpdecay", "lpsustain", "lprelease", "lplfo", "lplfodepth",
    "tremolo", "tremolodepth", "vibrato", "vibratodepth", "panlfo", "pandepth", "penv", "pdecay",
    "fadefrom", "fadeto", "kit", "program", "bank",
    "nrpn", "nrpnn", "nrpv",
    "root", "splice", "compressor", "compressorratio", "compressorattack", "compressorrelease", "compressorgain", "limiter",
    "flanger", "flangerdepth", "flangerfeedback", "flangerdelay", "ring", "ringdepth", "pingpong", "damp", "lfosync",
]


#: What each control does: ``name: (group, description)``. The text is also the first line of the control's
#: docstring and the table in the API reference. Controls marked "SuperDirt only" are passed through to SuperDirt
#: and ignored by the built-in synth.
CONTROL_DOCS = {
    # sound and pitch
    "s": ("Sound", "the sound to play: a drum or sample name, a synth (sine, saw, square, tri, noise), a soundfont "
                   "instrument (gm_piano), or a name:number pair (bd:3) that picks a sample"),
    "n": ("Sound", "a sample number, or a scale degree when followed by .scale(...)"),
    "note": ("Sound", "the pitch, as a note name (c3, ef4) or a MIDI number (60 is middle C)"),
    "freq": ("Sound", "the pitch in hertz"),
    "speed": ("Sound", "playback speed of drums and samples: 2 is an octave up and half as long, -1 plays backwards"),
    "accelerate": ("Sound", "pitch slide: the speed changes in a straight line from 1 to 1 + accelerate over the note, so 1 ends an octave up and -0.5 an octave down"),
    "detune": ("Sound", "detune amount (SuperDirt only)"),
    "kit": ("Sound", "play drum names from the named soundfont drum kit"),
    "program": ("Sound", "play the soundfont preset with this number, whatever s says"),
    "bank": ("Sound", "with program, the soundfont bank (default 0); a text name is ignored so songs written for "
                      "SuperDirt still play"),
    "fm": ("Sound", "FM synthesis index on the built-in oscillators"),
    "fmh": ("Sound", "FM harmonic ratio (default 1)"),
    "vowel": ("Sound", "shape the sound like a spoken vowel: a, e, i, o or u"),
    # level and position
    "gain": ("Level", "volume on a squared curve: 0.5 is a quarter of the power; default 1"),
    "velocity": ("Level", "note strength from 0 to 1, default 0.8; only soundfont instruments use it"),
    "pan": ("Level", "stereo position: 0 is left, 0.5 centre (default), 1 right"),
    "channel": ("Level", "output channel (SuperDirt only)"),
    "orbit": ("Level", "effect bus in SuperDirt; the built-in synth gives each distinct setting its own"),
    # envelope
    "attack": ("Envelope", "seconds to fade in"),
    "decay": ("Envelope", "seconds to fall from the peak to the sustain level"),
    "sustain": ("Envelope", "level held while the note lasts, from 0 to 1"),
    "release": ("Envelope", "seconds to fade out after the note ends"),
    "legato": ("Envelope", "how long the key is held, as a multiple of the event's length: 0.5 is staccato, 2 overlaps"),
    # filters
    "cutoff": ("Filter", "low-pass filter: removes frequencies above this many hertz"),
    "hcutoff": ("Filter", "high-pass filter: removes frequencies below this many hertz"),
    "resonance": ("Filter", "filter resonance (SuperDirt only)"),
    "squiz": ("Filter", "squeeze the sound (SuperDirt only)"),
    # space
    "room": ("Space", "how much of the sound goes to the reverb, from 0 to 1"),
    "size": ("Space", "reverb size from 0 to 1, default 0.5"),
    "damp": ("Space", "darker reverb: 0 is bright (default), 1 a dull tail"),
    "delay": ("Space", "how much of the sound goes to the echo, from 0 to 1"),
    "delaytime": ("Space", "seconds between echoes, default 0.25"),
    "delayfeedback": ("Space", "how many repeats, from 0 to 0.95, default 0.5"),
    "pingpong": ("Space", "1 makes the echoes bounce left, right, left"),
    # dirt
    "shape": ("Dirt", "soft distortion, from 0 up to (not including) 1"),
    "crush": ("Dirt", "bit crusher: fewer bits sound crunchier (try 4 to 8)"),
    "coarse": ("Dirt", "sample-rate reduction: keeps every n-th sample"),
    "reverse": ("Dirt", "1 plays the sound backwards"),
    # modulation
    "lpenv": ("Movement", "filter envelope: the cutoff (default 500 Hz) opens by this many octaves at each note"),
    "lpattack": ("Movement", "filter envelope attack in seconds (default 0.005)"),
    "lpdecay": ("Movement", "filter envelope decay in seconds (default 0.2)"),
    "lpsustain": ("Movement", "filter envelope sustain level (default 0)"),
    "lprelease": ("Movement", "filter envelope release in seconds (default 0.1)"),
    "lplfo": ("Movement", "wobbling cutoff: LFO rate in hertz"),
    "lplfodepth": ("Movement", "depth of the cutoff wobble in octaves (default 1)"),
    "tremolo": ("Movement", "volume wobble: LFO rate in hertz"),
    "tremolodepth": ("Movement", "depth of the tremolo from 0 to 1 (default 0.5)"),
    "vibrato": ("Movement", "pitch wobble: LFO rate in hertz"),
    "vibratodepth": ("Movement", "depth of the vibrato in cents (default 30)"),
    "panlfo": ("Movement", "auto-pan around pan: LFO rate in hertz"),
    "pandepth": ("Movement", "depth of the auto-pan from 0 to 1 (default 0.5)"),
    "penv": ("Movement", "pitch envelope: starts this many semitones away and settles"),
    "pdecay": ("Movement", "pitch envelope decay in seconds (default 0.12)"),
    "chorus": ("Movement", "a thicker, wider sound: amount from 0 to 1"),
    "chorusrate": ("Movement", "chorus rate in hertz (default 0.8)"),
    "chorusdepth": ("Movement", "chorus depth from 0 to 1 (default 0.5)"),
    "phaser": ("Movement", "sweeping notches: LFO rate in hertz"),
    "phaserdepth": ("Movement", "phaser depth (default 0.75)"),
    "phasercenter": ("Movement", "phaser centre frequency in hertz (default 1000)"),
    "phasersweep": ("Movement", "phaser sweep width in hertz (default 1500)"),
    "flanger": ("Movement", "a short delay swept by an LFO: the jet-plane sweep; rate in hertz"),
    "flangerdepth": ("Movement", "flanger depth from 0 to 1 (default 0.8)"),
    "flangerdelay": ("Movement", "flanger delay in milliseconds (default 2)"),
    "flangerfeedback": ("Movement", "flanger feedback from 0 to 0.95 (default 0.4)"),
    "ring": ("Movement", "ring modulation: multiplies the sound by a sine of this many hertz"),
    "ringdepth": ("Movement", "ring modulation depth from 0 to 1 (default 1)"),
    "lfosync": ("Movement", "1 lets the LFOs run on the song clock instead of restarting with every note"),
    # dynamics
    "compressor": ("Dynamics", "compressor threshold in dB (try -18) for the whole track; turns the compressor on"),
    "compressorratio": ("Dynamics", "compression ratio (default 4)"),
    "compressorattack": ("Dynamics", "how quickly the compressor clamps down, in seconds (default 0.01)"),
    "compressorrelease": ("Dynamics", "how quickly the compressor lets go, in seconds (default 0.15)"),
    "compressorgain": ("Dynamics", "make-up gain after compression, in dB (default 0)"),
    "limiter": ("Dynamics", "limiter ceiling in dB (try -1) for the whole track; turns the limiter on"),
    "duck": ("Dynamics", "on a trigger track (usually the kick): how deep the others dip, from 0 to 1"),
    "tailducked": ("Dynamics", "on a sound with room or delay: how much its reverb and echo tails also dip with the trigger, from 0 to 1"),
    "ducked": ("Dynamics", "on a track that should dip: how much it follows the trigger, from 0 to 1"),
    "duckattack": ("Dynamics", "how fast the dip starts, in seconds (default 0.005)"),
    "duckrelease": ("Dynamics", "how fast the dip recovers, in seconds (default 0.25)"),
    "fadefrom": ("Dynamics", "gain at the start of each note (a ramp with fadeto); normally set by fade_in and fade_out"),
    "fadeto": ("Dynamics", "gain at the end of each note, held afterwards"),
    # midi
    "nrpn": ("MIDI", "send a MIDI NRPN message as number:value, for example nrpn(\"10:64\") (each from 0 to 16383); "
                     "it makes no sound of its own"),
    "nrpnn": ("MIDI", "the number of an NRPN message, from 0 to 16383 (see nrpn)"),
    "nrpv": ("MIDI", "the value of an NRPN message, from 0 to 16383 (see nrpn)"),
    # samples
    "begin": ("Samples", "where in the sample to start, as a fraction from 0 to 1"),
    "end": ("Samples", "where in the sample to stop, as a fraction from 0 to 1"),
    "cut": ("Samples", "a group number: a new sound in a group cuts off the one still playing"),
    "unit": ("Samples", "how speed is read (SuperDirt only)"),
    "root": ("Samples", "the MIDI note at which a sample plays at its original speed, so note() can tune it"),
    "splice": ("Samples", "set by the splice method: fit each slice into the length of its event"),
}


#: The controls that make a sound: an event with none of them (``nrpn("10:64")`` alone) is a message, not a note.
SOUND_KEYS = ("s", "n", "note", "freq", "sound")


def is_control_only(params: dict) -> bool:
    """Whether an event is only a MIDI control message and plays no sound.

    Parameters
    ----------
    params : dict
        The controls of an event.

    Returns
    -------
    bool
        ``True`` when it carries an NRPN message (``nrpnn``) and none of ``s``, ``n``, ``note``, ``freq``: the synth, the piano
        roll and the pictures leave such events out, and only the MIDI output sends them.

    Examples
    --------
    >>> from pytidal.controls import is_control_only
    >>> is_control_only({"nrpnn": 10, "nrpv": 64}), is_control_only({"nrpnn": 10, "nrpv": 64, "s": "sine"}), is_control_only({"s": "bd"})
    (True, False, False)
    """
    return params.get("nrpnn") is not None and not any(k in params for k in SOUND_KEYS)


def _nrpn_dict(value) -> dict:
    """``"10:64"`` -> ``{"nrpnn": 10, "nrpv": 64}``."""
    m = re.fullmatch(r"\s*(\d+)\s*:\s*(\d+)\s*", str(value))
    if not m:
        raise ValueError(f'nrpn wants "number:value" such as nrpn("10:64"), not {value!r}')
    return {"nrpnn": int(m.group(1)), "nrpv": int(m.group(2))}


def _control_dict(name: str, value) -> dict:
    name = _ALIASES.get(name, name)
    if name == "nrpn":
        return _nrpn_dict(value)
    if name == "s" and isinstance(value, str) and ":" in value:
        sound, _, idx = value.partition(":")
        try:
            return {"s": sound, "n": int(idx)}
        except ValueError:
            return {"s": value}
    if name == "note" and isinstance(value, str):
        return {"note": note_to_midi(value)}
    return {name: value}


def _control_doc(name: str, method: bool) -> str:
    """The docstring of a control, as a function (``gain(0.5)``) or as a pattern method (``p.gain(0.5)``)."""
    canonical = _ALIASES.get(name, name)
    group, text = CONTROL_DOCS.get(canonical, ("Other", f"the {canonical} control"))
    lines = [text[0].upper() + text[1:] + "." if not text.endswith(".") else text[0].upper() + text[1:], ""]
    if name != canonical:
        lines += [f"``{name}`` is another name for ``{canonical}``.", ""]
    lines += ["Parameters", "----------",
              "value : number, str or Pattern",
              "    The value for each event. A string is read as mini-notation (``\"1 0.5\"``), so the value can change "
              "within a cycle."]
    if method:
        lines += ["", "Returns", "-------", "Pattern",
                  f"    This pattern with ``{canonical}`` set on every event (events keep their rhythm)."]
    else:
        lines += ["", "Returns", "-------", "Pattern",
                  f"    A pattern with one ``{{{canonical!r}: value}}`` event per step; combine it with others using "
                  "``.add`` or by chaining controls on a pattern."]
    lines += ["", "Notes", "-----", f"Group: {group}."]
    return "\n".join(lines) + "\n"


def make_control(name: str):
    """Build the function that makes a control pattern: ``s("bd sn")``, ``gain("<1 .5>")``, ...

    Parameters
    ----------
    name : str
        The control name (or one of its aliases).

    Returns
    -------
    callable
        ``make(value)``, which turns a value, a mini-notation string or a pattern into a pattern of control dicts.
    """

    def make(value) -> Pattern:
        return reify(value).fmap(lambda v: _control_dict(name, v))

    make.__name__ = name
    make.__qualname__ = name
    make.__doc__ = _control_doc(name, method=False)
    return make


def _install():
    names = CONTROL_NAMES + [a for a in _ALIASES if a not in CONTROL_NAMES]
    for name in names:

        def method(self, value, _name=name):
            def merge(d, v):
                base = d if isinstance(d, dict) else {"value": d}
                return {**base, **_control_dict(_name, v)}

            return self.app_left(reify(value), merge)

        method.__name__ = name
        method.__qualname__ = f"Pattern.{name}"
        method.__doc__ = _control_doc(name, method=True)
        setattr(Pattern, name, method)


_install()

controls = {name: make_control(name) for name in CONTROL_NAMES + list(_ALIASES)}


def _scale(self, name):
    """Turn scale degrees into notes of a scale.

    Parameters
    ----------
    name : str or Pattern
        The scale, as ``"root:scale"`` such as ``"C:minor"`` or ``"d:dorian"``. The root defaults to ``c`` and the scale to
        ``major``. It can be a pattern (``"<C:major A:minor>"``) so the key changes over time. The scale names are the keys
        of :data:`~pytidal.controls.SCALES`.

    Returns
    -------
    Pattern
        This pattern with each ``n`` (or plain number) replaced by the ``note`` of that degree.

    Examples
    --------
    >>> from pytidal import n
    >>> [e.value["note"] for e in n("0 2 4").scale("C:major").first_cycle()]
    [48, 52, 55]
    """
    pat = reify(name)

    def apply(value, scale):
        root, _, sname = str(scale).partition(":")
        sname = sname or "major"
        root = root or "c"
        if isinstance(value, dict):
            out = dict(value)
            if "n" in out:
                out["note"] = scale_degree(root, sname, out.pop("n"))
            return out
        return {"note": scale_degree(root, sname, value)}

    return self.app_left(pat, apply)


Pattern.scale = _scale


def jux(self, f):
    """Play the pattern on the left and a changed copy on the right.

    Parameters
    ----------
    f : callable
        Maps a pattern to a pattern, applied to the right-hand copy (for example ``lambda p: p.rev()``).

    Returns
    -------
    Pattern
        The pattern panned hard left stacked with ``f(pattern)`` panned hard right.
    """
    from .pattern import stack

    return stack(self.pan(0), f(self).pan(1))


def echo(self, times: int, time, feedback: float):
    """Repeat each event a number of times, each repeat quieter.

    Parameters
    ----------
    times : int
        How many copies in all (the original included).
    time : number
        The distance between copies, in cycles.
    feedback : float
        How much quieter each repeat is: the gain of the ``k``-th repeat is multiplied by ``feedback ** k``.

    Returns
    -------
    Pattern
        The pattern stacked with its delayed, fading copies.

    See Also
    --------
    Pattern.off, Pattern.superimpose
    """
    from .pattern import stack, F

    layers = []
    for i in range(int(times)):
        layer = self.late(F(time) * i)
        if i:
            layer = layer.mul_gain(feedback ** i)
        layers.append(layer)
    return stack(*layers)


def mul_gain(self, factor: float):
    """Multiply the gain of every event.

    Parameters
    ----------
    factor : float
        The number to multiply by (1 when an event has no gain yet).

    Returns
    -------
    Pattern
        The pattern with the new gains.
    """
    return self.fmap(lambda d: {**as_params(d), "gain": as_params(d).get("gain", 1.0) * factor})


Pattern.jux = jux
Pattern.echo = echo
Pattern.mul_gain = mul_gain
