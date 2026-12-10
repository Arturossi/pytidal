"""pytidal: TidalCycles / Strudel-style live-coding patterns in Python."""
__version__ = "0.1.0"   # the one place the version lives: the package, the app, its window and the builds read it

from .pattern import (Event, Pattern, Span, arrange, bjorklund, cat, choose, choose_by, cosine, fastcat, irand,
                      isaw, polymeter, pure, rand, reify, saw, seq, sequence, signal, silence, sine,
                      slowcat, square, stack, steady, timecat, tri)
from .mini import MiniError, mini
from .controls import (CONTROL_NAMES, SCALES, as_params, controls, midi_to_freq, note_to_midi,
                       scale_degree)
from .more import chooseCycles, choose_cycles, perlin, randcat, run, wchoose
from .scheduler import Clock, ListSink, PrintSink, Scheduler, SchedEvent
from .osc import SuperDirtSink
from .midi import cc, load_midi
from .samples import samples

def soundfont(path, normalize=True, quiet: bool = False, stereo: bool = True):
    """Use a General MIDI soundfont for the ``gm_*`` sounds (see :func:`pytidal.audio.set_soundfont`).

    The audio engine (and numpy) is loaded on the first call, so ``import pytidal`` stays quick for pattern work.

    Parameters
    ----------
    path : str, path-like or None
        The ``.sf2`` or ``.sf3`` file; ``None`` goes back to the built-in synthesis.
    normalize : bool or str, default True
        Balance the loudness of the instruments (see :func:`pytidal.audio.set_soundfont`).
    quiet : bool, default False
        Do not print the font's name.
    stereo : bool, default True
        Keep the stereo image of stereo-sampled instruments.

    Returns
    -------
    SoundFont or None
        The loaded font.
    """
    from .audio import set_soundfont

    return set_soundfont(path, normalize=normalize, quiet=quiet, stereo=stereo)


# Top-level control constructors: s("bd sn"), n("0 1"), note("c3 e3"), gain(.8), ...
globals().update(controls)


def _install_camel_aliases() -> None:
    """Pattern.degrade_by -> Pattern.degradeBy, so Strudel/Tidal snippets port directly."""
    for name in list(vars(Pattern)):
        if name.startswith("_") or "_" not in name:
            continue
        head, *rest = name.split("_")
        camel = head + "".join(p.capitalize() for p in rest)
        if not hasattr(Pattern, camel):
            setattr(Pattern, camel, getattr(Pattern, name))


_install_camel_aliases()

__all__ = [
    "Event", "Pattern", "Span", "arrange", "bjorklund", "cat", "choose", "choose_by", "cosine", "fastcat", "irand",
    "isaw", "polymeter", "pure", "rand", "reify", "saw", "seq", "sequence", "signal", "silence", "sine",
    "slowcat", "square", "stack", "steady", "timecat", "tri", "mini", "MiniError", "note_to_midi",
    "midi_to_freq", "scale_degree", "as_params", "Clock", "ListSink", "PrintSink", "Scheduler",
    "SchedEvent", "SuperDirtSink", "load_midi", "samples", "perlin", "randcat", "run", "wchoose", "choose_cycles", "chooseCycles", "cc", "soundfont", "CONTROL_NAMES", "SCALES",
    *controls.keys(),
]
