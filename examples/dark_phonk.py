# A random dark phonk / moody synth-pop track, new every time you run it.
# Inspired by the mood of slowed phonk and dark synth-pop (bell hook, deep 808, cowbell, minor keys).
# Everything is generated from a seed; nothing is copied from any song.
#
#   play:    python -m pytidal examples/dark_phonk.py --gui
#   render:  python -m pytidal examples/dark_phonk.py --render phonk.wav --cycles 28
#   same song again: PYTIDAL_SEED=12345 python -m pytidal examples/dark_phonk.py --gui
#   (PowerShell:     $env:PYTIDAL_SEED=12345; python -m pytidal examples/dark_phonk.py --gui)
#
# The seed is printed when the song loads, so you can keep one you like. Run it again for a new one.
# The levels are kept low on purpose (the loudest part peaks around -2 dB); turn it up with the volume slider.
import os
import random

SEED = int(os.environ.get("PYTIDAL_SEED") or random.randrange(1, 10**6))
rng = random.Random(SEED)

NAMES = ["c", "c#", "d", "d#", "e", "f", "f#", "g", "g#", "a", "a#", "b"]


def nn(m):
    """MIDI number -> note name the pattern language understands (60 = c4)."""
    return f"{NAMES[m % 12]}{m // 12 - 1}"


tonic = rng.choice([0, 2, 3, 5, 7, 8, 10])               # the key: C, D, D#, F, G, G#, A# minor
bpm = rng.choice([130, 136, 140, 146])                    # felt in half time: the snare lands on beat 3
setcps(bpm / 240)
print(f"[dark_phonk] seed {SEED}  {NAMES[tonic]} minor  {bpm} bpm   (PYTIDAL_SEED={SEED} to hear it again)")

# chords: one every two bars, from a few moody minor-key loops (degrees as semitones above the tonic)
MINOR, MAJOR = (0, 3, 7), (0, 4, 7)
DEGREES = {"i": (0, MINOR), "iv": (5, MINOR), "v": (7, MINOR), "III": (3, MAJOR), "VI": (8, MAJOR), "VII": (10, MAJOR)}
chord_loop = rng.choice([["i", "VI", "III", "VII"], ["i", "VII", "VI", "VII"], ["i", "iv", "VII", "III"],
                         ["i", "VI", "iv", "v"], ["i", "III", "VII", "VI"]])
voicings, bass_roots = [], []
for degree in chord_loop:
    offset, quality = DEGREES[degree]
    base = 48 + tonic + offset                            # chords sit around c3..b3
    voicings.append([base + i for i in quality])
    bass_roots.append(36 + tonic + offset)                # the bass an octave and a half below (c2 area)

pad_chords = "<" + " ".join("[" + ",".join(nn(m) for m in v) + "]" for v in voicings for _ in range(2)) + ">"
bass_line = "<" + " ".join(nn(r) for r in bass_roots for _ in range(2)) + ">"

# the hook: a short phrase of 4-5 notes that comes back every bar. Most notes are tones of the chord under it, so it sounds
# consonant; the others are passing notes from the minor pentatonic scale, a step away.
PENTA = [0, 3, 5, 7, 10]


def phrase(chord):
    """Eight eighth-note steps; the first note is a chord tone, the others stay close to the one before."""
    bell_range = range(70, 87)                                           # about a#4 to d6
    tones = sorted(m + 12 * o for m in chord for o in range(-1, 5) if m + 12 * o in bell_range)
    passing = sorted(tonic + 12 * o + p for p in PENTA for o in range(0, 8) if tonic + 12 * o + p in bell_range)
    pitch = min(tones, key=lambda m: abs(m - (chord[1] + 24)))           # start near the chord's third, two octaves up
    out = ["~"] * 8
    out[0] = nn(pitch)
    for spot in sorted(rng.sample(range(1, 8), rng.choice([3, 4]))):
        if rng.random() < .7:
            near = sorted((m for m in tones if m != pitch and abs(m - pitch) <= 5), key=lambda m: abs(m - pitch))
        else:
            near = sorted((m for m in passing if m != pitch and abs(m - pitch) <= 3), key=lambda m: abs(m - pitch))
        if near:
            pitch = rng.choice(near[:2])
        out[spot] = nn(pitch)
    return " ".join(out)


bars = []
for voicing in voicings:
    first = phrase(voicing)
    second = first if rng.random() < 0.5 else phrase(voicing)         # the second bar repeats or answers
    bars += [f"[{first}]", f"[{second}]"]
hook = "<" + " ".join(bars) + ">"

# drums: a kick on the one and a couple of off-beats, snare + clap on beat 3, light hats, a quiet cowbell groove
kick_steps = {0} | set(rng.sample([3, 6, 7, 10, 11, 14], rng.choice([1, 2, 2, 3])))
kick_pat = " ".join("bd" if i in kick_steps else "~" for i in range(16))
bass_steps = kick_steps | ({8} if rng.random() < 0.5 else set())
bass_pat = " ".join("x" if i in bass_steps else "~" for i in range(16))
cow_steps = {2, 10} | set(rng.sample([5, 6, 13, 14], 2))
cow_pat = " ".join("x" if i in cow_steps else "~" for i in range(16))

kick = s(kick_pat).gain(.5).duck(.7).duckrelease(.2)
snare = stack(s("~ ~ ~ ~ ~ ~ ~ ~ sn ~ ~ ~ ~ ~ ~ ~").gain(.45),
              s("~ ~ ~ ~ ~ ~ ~ ~ cp ~ ~ ~ ~ ~ ~ ~").gain(.3)).room(.2)
hats = (s("hh*8").gain(sine.range(.06, .15).fast(2)).hpf(7000).degrade_by(.2)
        .sometimes_by(.15, lambda p: p.fast(2)).pan(sine.range(.4, .6).slow(4)))
open_hat = s("~ ~ ~ ~ ~ ~ oh ~ ~ ~ ~ ~ ~ ~ ~ ~").gain(.05).hpf(6000)
# cowbell: two soft, filtered tones near 560 and 830 Hz, very short
cowbell = (stack(note("c#5").s("triangle"), note("g#5").s("triangle").gain(.7))
           .struct(cow_pat).decay(.08).sustain(0).release(.04).lpf(3000).hpf(400).gain(.1).room(.1))

# 808: a clean sine with a long tail, dipping with the kick
bass = (note(bass_line).s("sine").struct(bass_pat).legato(.9).attack(.005).release(.3).gain(.4).ducked(.8))

pad = (stack(note(pad_chords).s("saw").lpf(sine.range(400, 900).slow(16)).gain(.07),
             note(pad_chords).s("triangle").gain(.14))
       .attack(.3).release(1.2).room(.6).size(.7).ducked(.5).tailducked(.5).pan(sine.range(.4, .6).slow(7)))

# the bell hook: a glockenspiel with a soft echo, and a rounder sine bell under it
bell = (note(hook).s("gm_glockenspiel").gain(.34).room(.5).tailducked(.4).delay(.3).delaytime(.375).delayfeedback(.35)
        .pan(sine.range(.35, .65).slow(8)))
bell_soft = note(hook).s("sine").attack(.005).decay(.4).sustain(0).release(.2).lpf(3000).gain(.1)

# arrangement: intro, drop, break, drop again (a little fuller), outro
def vol(p, k):
    """Scale how loud a whole pattern is (.gain() would replace each layer's own level instead)."""
    return p.op("|*", gain(k))


SONG = (arrange(
    ("intro", 4, stack(pad, vol(bell, .8), vol(hats, .6).mask("<0 0 1 1>"))),
    ("drop", 8, stack(kick, snare, hats, open_hat, cowbell, bass, pad, bell, bell_soft)),
    ("break", 4, stack(vol(pad, 1.1), bell.delay(.45), bell_soft, bass.mask("<0 0 0 1>"))),
    ("drop2", 8, stack(kick, snare, hats, open_hat, cowbell, bass, pad, bell, bell_soft,
                       vol(bell.add(note(12)), .3).late(.25))),
    ("outro", 4, stack(pad, vol(bell, .8), bass.mask("<1 0>"), kick.mask("<1 0 0 0>"))),
))

# overall level: every note's gain is multiplied by this (gains are squared, so it is a strong knob)
LEVEL = float(os.environ.get('PYTIDAL_LEVEL') or 1.6)
d1(SONG.op('|*', gain(LEVEL)))
