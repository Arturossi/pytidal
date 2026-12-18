"""Render the listening set into listen/<folder>: python scripts/listening_set.py after [--play] (see LISTENING.md)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pytidal import note, s, stack
from pytidal.audio import render, write_wav

ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
out = Path(__file__).resolve().parent.parent / "listen" / (ARGS[0] if ARGS else "after")
out.mkdir(parents=True, exist_ok=True)
SONGS = {
    "1_report_pad": (note("<[d3,a3,f4] [a#2,f3,d4]>").s("gm_string_ensemble_2").attack(2).release(4).legato(1).room(.7).size(.9), 16),
    "2_piano_sparse": (note("<[d4 ~ a4 ~] [f4 ~ ~ d5]>").s("gm_acoustic_grand_piano").room(.6).size(.8), 8),
    "3_music_box": (note("a5 d6 f6 e6 d6 ~ a5 ~").s("gm_music_box").room(.8).size(.85), 8),
    "4_saw_and_violin": (stack(note("<a2 f2>").s("saw").lpf(1200).gain(.5), note("<e5 d5>").s("gm_violin").attack(.4).legato(1).gain(.6)).room(.6).size(.8), 8),
    "5_drums_and_square": (stack(s("bd ~ sn ~, hh*8").gain(.8), note("d4 f4 a4 c5").s("square").gain(.35).release(.2)).room(.3), 8),
}
for name, (pattern, cycles) in SONGS.items():
    audio = render(pattern, cycles=cycles, cps=0.5)
    write_wav(str(out / f"{name}.wav"), audio)
    peak = max(abs(float(audio.max())), abs(float(audio.min())))
    print(f"{name}: peak {peak:.2f}, rms {float((audio ** 2).mean()) ** .5:.3f}")

print(f"\nThe files are in {out}. This script only writes them: open them in a player, or run it with --play to hear them here.")
if "--play" in sys.argv:
    try:
        import sounddevice
    except Exception as err:        # noqa: BLE001 (missing package or PortAudio)
        raise SystemExit(f"Cannot play: {err}. pip install sounddevice, or open the files in a player.")
    from pytidal.audio import SR
    for name in SONGS:
        import wave
        import numpy as np
        with wave.open(str(out / f"{name}.wav")) as w:
            data = np.frombuffer(w.readframes(w.getnframes()), np.int16).reshape(-1, w.getnchannels())
        print("playing", name)
        sounddevice.play(data, SR, blocking=True)
