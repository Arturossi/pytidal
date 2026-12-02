# A random dark phonk / moody synth-pop track, new every time you run it.
# Inspired by the mood of slowed phonk and dark synth-pop (bell leads, heavy 808s, cowbells, minor keys).
# Everything is generated from a seed; nothing is copied from any song.
#
#   play:    python -m pytidal examples/dark_phonk.py --watch --sink audio
#   gui:     python -m pytidal examples/dark_phonk.py --gui
#   render:  python -m pytidal examples/dark_phonk.py --render phonk.wav --cycles 28
#   same song again: PYTIDAL_SEED=12345 python -m pytidal examples/dark_phonk.py --gui
#   (PowerShell:     $env:PYTIDAL_SEED=12345; python -m pytidal examples/dark_phonk.py --gui)
#
# The seed is printed when the song loads, so you can keep one you like. Run it again for a new one.
import os
import random

SEED = int(os.environ.get("PYTIDAL_SEED") or random.randrange(1, 10**6))
rng = random.Random(SEED)

NAMES = ["c", "c#", "d", "d#", "e", "f", "f#", "g", "g#", "a", "a#", "b"]


def nn(m):
    """MIDI number -> note name the pattern language understands (60 = c4)."""
    return f"{NAMES[m % 12]}{m // 12 - 1}"


root = rng.choice([0, 1, 2, 3, 5, 6, 7, 8, 10])          # key: C, C#, D, D#, F, F#, G, G#, A#
bpm = rng.choice([128, 132, 136, 140, 144, 150])          # felt in half time: the snare lands on beat 3
setcps(bpm / 240)
KEY = NAMES[root]
print(f"[dark_phonk] seed {SEED}  key {KEY} minor  {bpm} bpm   (PYTIDAL_SEED={SEED} to hear it again)")

# chords: one chord every two bars, from a few moody minor-key loops (degrees as semitones above the root)
MINOR, MAJOR = (0, 3, 7), (0, 4, 7)
CHORDS = {"i": (0, MINOR), "iv": (5, MINOR), "v": (7, MINOR), "III": (3, MAJOR), "VI": (8, MAJOR), "VII": (10, MAJOR)}
loop = rng.choice([["i", "VI", "III", "VII"], ["i", "VII", "VI", "VII"], ["i", "iv", "VII", "III"],
                   ["i", "VI", "iv", "v"], ["i", "III", "VII", "VI"]])
voicings = []
for name in loop:
    shift, shape = CHORDS[name]
    base = 48 + root + shift                                  # chords around c3..c4
    voicings.append([base + i for i in shape] + [base + 12])
roots = [48 + root + CHORDS[name][0] for name in loop]       # chord roots, for the bass and the melody

pad_prog = "<" + " ".join("[" + ",".join(nn(m) for m in v) + "]" for v in voicings for _ in range(2)) + ">"
bass_notes = "<" + " ".join(nn(r - 24) for r in roots for _ in range(2)) + ">"        # two octaves down for the 808

# the melody: a two-bar motif per chord. Strong steps use chord tones, the rest the minor pentatonic scale.
PENTA = [0, 3, 5, 7, 10]


def motif(chord_root, chord):
    steps = []
    density = rng.choice([0.35, 0.45, 0.55])
    for step in range(16):
        if rng.random() > density and step not in (0, 8):
            steps.append("~")
            continue
        tones = [n for n in chord] if step % 4 == 0 else [chord_root + 12 + p for p in PENTA]
        m = rng.choice(tones)
        while m < 67:
            m += 12                                           # keep the bell high and bright (g4 and up)
        while m > 84:
            m -= 12
        steps.append(nn(m))
    return " ".join(steps)


melody = []
for v, r in zip(voicings, roots):
    a = motif(r, v)
    b = motif(r, v) if rng.random() < 0.6 else a              # sometimes the second bar repeats the first
    melody += [f"[{a}]", f"[{b}]"]
lead_notes = "<" + " ".join(melody) + ">"

# drums: kick on the one with a few random hits, snare + clap on beat 3 (half time), rolling hats, a cowbell groove
kick_steps = {0} | {s for s in (3, 6, 7, 10, 11, 14, 15) if rng.random() < 0.35}
kick_pat = " ".join("bd" if i in kick_steps else "~" for i in range(16))
cow_steps = {s for s in range(16) if rng.random() < 0.3} | {2, 10}
cow_pat = " ".join("x" if i in cow_steps else "~" for i in range(16))
bass_pat = " ".join("x" if (i in kick_steps or (i % 4 == 0 and rng.random() < 0.3)) else "~" for i in range(16))

kick = s(kick_pat).gain(1.0).duck(0.8).duckrelease(0.18)
snare = stack(s("~ ~ ~ ~ ~ ~ ~ ~ sn ~ ~ ~ ~ ~ ~ ~").gain(.8),
              s("~ ~ ~ ~ ~ ~ ~ ~ cp ~ ~ ~ ~ ~ ~ ~").gain(.6)).room(.25)
hats = (s("hh*16").gain(sine.range(.25, .6).fast(4)).hpf(6000).degrade_by(.15)
        .sometimes_by(.25, lambda p: p.fast(2)).pan(sine.range(.35, .65).slow(4)))
open_hat = s("~ ~ ~ ~ ~ ~ oh ~ ~ ~ ~ ~ ~ ~ ~ ~").gain(.25).hpf(5000)
# cowbell: two square waves at about 560 Hz and 830 Hz, very short, a bit gritty
cowbell = (stack(note("c#5").s("square"), note("g#5").s("square").gain(.7))
           .struct(cow_pat).decay(.1).sustain(0).release(.05).hpf(500).shape(.2).gain(.16).room(.15))

# 808: a sine with a long tail and some drive; it dips with the kick
bass = (note(bass_notes).s("sine").struct(bass_pat).legato(.9).attack(.005).release(.35)
        .shape(.35).gain(.9).ducked(.9))
# a second, grittier layer one octave up
bass_grit = (note(bass_notes).add(note(12)).s("saw").struct(bass_pat).lpf(500).legato(.8).gain(.12).ducked(.9))

pad = (stack(note(pad_prog).s("saw").lpf(sine.range(450, 1400).slow(16)).gain(.1),
             note(pad_prog).s("triangle").gain(.14))
       .attack(.25).release(1.2).room(.7).size(.7).ducked(.6).pan(sine.range(.4, .6).slow(7)))

# the bell lead: a glockenspiel with a long echo, and a quieter octave-up shadow
bell = (note(lead_notes).s("gm_glockenspiel").gain(.35).room(.55).delay(.35).delaytime(.375).delayfeedback(.45)
        .pan(sine.range(.3, .7).slow(8)))
bell_fm = (note(lead_notes).s("sine").fm(1.2).fmh(3).attack(.005).decay(.35).sustain(0).release(.2)
           .lpf(4000).gain(.07))

# arrangement: intro, drop, break, drop again (a little busier), outro
d1(arrange(
    ("intro", 4, stack(pad, bell.gain(.22), bell_fm.mask("<0 1>"), hats.gain(.3).mask("<0 0 1 1>"))),
    ("drop", 8, stack(kick, snare, hats, open_hat, cowbell, bass, bass_grit, pad.gain(.7), bell, bell_fm)),
    ("break", 4, stack(pad.gain(1.1), bell.delay(.5), bell_fm, bass.mask("<0 0 0 1>"))),
    ("drop2", 8, stack(kick, snare, hats, hats.fast(2).gain(.2).degrade_by(.5), open_hat, cowbell, bass, bass_grit,
                       pad.gain(.7), bell, bell_fm, bell.add(note(12)).gain(.12).late(.25))),
    ("outro", 4, stack(pad, bell.gain(.25), bass.mask("<1 0>"), kick.mask("<1 0 0 0>"))),
))
