"""pytidal: TidalCycles / Strudel-style live-coding patterns in Python."""
from .pattern import (Event, Pattern, Span, arrange, bjorklund, cat, choose, choose_by, cosine, fastcat, irand,
                      isaw, polymeter, pure, rand, reify, saw, seq, sequence, signal, silence, sine,
                      slowcat, square, stack, steady, timecat, tri)
from .mini import MiniError, mini
from .controls import (CONTROL_NAMES, SCALES, as_params, controls, midi_to_freq, note_to_midi,
                       scale_degree)
from .more import perlin, randcat, run, wchoose
from .audio import set_soundfont as soundfont
from .scheduler import Clock, ListSink, PrintSink, Scheduler, SchedEvent
from .osc import SuperDirtSink
from .midi import load_midi
from .samples import samples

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
    "SchedEvent", "SuperDirtSink", "load_midi", "samples", "perlin", "randcat", "run", "wchoose", "soundfont", "CONTROL_NAMES", "SCALES",
    *controls.keys(),
]
