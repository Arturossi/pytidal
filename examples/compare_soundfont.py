"""Render the same phrase twice, with the built-in synthesis and with a soundfont, to compare them by ear.

    python examples/compare_soundfont.py /usr/share/sounds/sf2/FluidR3_GM.sf2 [output folder]

Writes compare_synth.wav and compare_soundfont.wav (about 40 seconds each). Run it from any folder.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pytidal import note, stack                              # noqa: E402
from pytidal.audio import render, set_soundfont, write_audio  # noqa: E402

CPS = 0.5     # two seconds per bar


def phrase():
    """Eight bars; each family of instruments gets its moment."""
    return stack(
        # bars 1-2: celesta arpeggio
        note("[c4 e4 g4 c5 g4 e4 g4 e4]").s("gm_celesta").gain(.5).slow(1).mask("<1 1 0 0 0 0 0 0>"),
        # bars 3-4: vibraphone chords
        note("<[c3,e3,g3,b3] [a2,c3,e3,g3]>").s("gm_vibraphone").gain(.4).mask("<0 0 1 1 0 0 0 0>"),
        # all bars: acoustic bass line
        note("c2 ~ g1 ~ a1 ~ e2 ~").s("gm_acoustic_bass").gain(.55).legato(.9),
        # bars 5-6: cello, long notes
        note("<c3 g2 a2 e3>").s("gm_cello").gain(.5).attack(.15).mask("<0 0 0 0 1 1 0 0>"),
        # bars 5-8: violin melody
        note("e5 ~ g5 ~ a5 g5 e5 ~").s("gm_violin").gain(.4).attack(.1).mask("<0 0 0 0 1 1 1 1>"),
        # bars 7-8: choir chord
        note("[c4,e4,g4,c5]").s("gm_choir_aahs").gain(.35).attack(.3).release(1).mask("<0 0 0 0 0 0 1 1>"),
    )


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    font_path = argv[0]
    out = Path(argv[1]) if len(argv) > 1 else Path.cwd()
    out.mkdir(parents=True, exist_ok=True)
    song = phrase()
    set_soundfont(None)
    write_audio(str(out / "compare_synth.wav"), render(song, 8, CPS))
    set_soundfont(font_path)
    write_audio(str(out / "compare_soundfont.wav"), render(song, 8, CPS))
    print(f"wrote {out / 'compare_synth.wav'} and {out / 'compare_soundfont.wav'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
