# pytidal guide: how to make music with it

This guide teaches the whole library from the first sound to exporting a looping soundtrack. Read it
top to bottom once, then use the reference tables (parts 5, 6 and 11) as a cheat sheet.

Every `python` example in this guide is run by `tests/test_docs.py`, so they work as written. Examples
marked `# no-run` need a sound device or a soundfont file, or only make sense while music is playing.

**Contents**

1. [Quick start](#1-quick-start)
2. [The ideas you need: cycles, patterns, tempo](#2-the-ideas-you-need)
3. [Mini-notation: writing rhythms as text](#3-mini-notation)
4. [Sounds, notes, chords and scales](#4-sounds-notes-chords-and-scales)
5. [Controls: everything you can set on a sound](#5-controls)
6. [Changing patterns: the function reference](#6-changing-patterns)
7. [Writing a whole song: tracks, sections, arrangement](#7-writing-a-song)
8. [Playing live: REPL, watch mode, mute, solo, jumps](#8-playing-live)
9. [Effects and modulation recipes](#9-effects-and-modulation-recipes)
10. [Soundfonts and drum kits](#10-soundfonts-and-drum-kits)
11. [Exporting: WAV, stems, seamless loops for games](#11-exporting)
12. [MIDI: files, live output, playing in from a keyboard](#12-midi)
13. [Seeing the music: piano roll, waveform, spectrogram](#13-seeing-the-music)
14. [The browser view: editor, piano roll and player](#14-the-browser-view-editor-piano-roll-and-player)
15. [Using it as a Python library](#15-using-it-as-a-python-library)
16. [SuperDirt output](#16-superdirt-output)
17. [Coming from Strudel or TidalCycles](#17-coming-from-strudel-or-tidalcycles)
18. [Troubleshooting](#18-troubleshooting)

---

## 1. Quick start

You need Python 3.10 or newer and numpy. For live sound in the terminal you also want `sounddevice`
(or PulseAudio in WSL); for ogg/flac/mp3 export you want `soundfile`.

```bash
cd pytidal
python -m pytidal                          # a REPL that prints what would play
python -m pytidal mysong.py --watch --sink audio   # play mysong.py, re-run it every time you save
python -m pytidal mysong.py --render out.wav --cycles 16   # no sound device needed: write a file
```

The smallest song, saved as `mysong.py`:

```python
# no-run
setcps(0.5)                                   # tempo, see part 2
d1(s("bd*2 [~ bd] bd, ~ sn, hh*8").gain(0.8)) # track 1: a drum beat
d2(note("c2 [~ c2] eb2 g1").s("saw").cutoff(500).gain(0.6))   # track 2: a bass line
```

Inside a file run by `python -m pytidal`, everything in this guide (`s`, `note`, `stack`, `d1`,
`hush`, ...) is already available. In a stand-alone Python script, import it yourself:

```python
# no-run
from pytidal import *
from pytidal.audio import play

play(s("bd sn bd sn").gain(0.8), cycles=2, cps=0.5)   # renders to a temp WAV and plays it
```

`play` uses the OS player (`winsound` on Windows, `afplay` on macOS, `aplay` on Linux). In WSL
use `--sink audio` instead.

**Output sinks** (`--sink`):

| sink | what it does |
|---|---|
| `print` (default) | prints each event: good for learning and debugging |
| `audio` | the built-in numpy synth, in real time (`pip install sounddevice`; in WSL2 it falls back to PulseAudio) |
| `pulse` | the same synth through PulseAudio's `pacat` |
| `osc` | sends the events to SuperDirt, like TidalCycles does (part 16) |
| `midi` | plays the notes on a MIDI output: a hardware or software synth (part 12) |

---

## 2. The ideas you need

### Cycles

Time in pytidal is counted in **cycles**. A cycle is "one bar": whatever you write in a plain
pattern is squeezed into one cycle.

```python
s("bd sn")          # two events per cycle: bd for the first half, sn for the second
s("bd sn hh cp")    # four events per cycle, each a quarter long
s("bd sn").fast(2)  # twice as fast: bd sn bd sn in one cycle
s("bd sn").slow(2)  # twice as slow: bd in cycle 0, sn in cycle 1
```

### Tempo

Tempo is `cps`, **c**ycles **p**er **s**econd. The default `0.5` means one cycle every two seconds. If a
cycle is a 4-beat bar, then `bpm = cps * 240`.

```python
setcps(0.5)             # 120 bpm
setcps(135 / 240)       # 135 bpm  (cps = bpm / 240)
```

`setcps(...)` and `cps(...)` are the same thing. When rendering a file, the `cps` your file sets is used.

### A pattern is a function of time

`s("bd sn")` is not a list of two sounds. It is a *function*: ask it "what happens between time 3 and
time 4?" and it answers with events. That is why you can do things like `.fast(2)`, `.rev()` or
`.every(4, ...)` to any pattern, however it was made: they just rearrange the question.

You can ask a pattern yourself:

```python
p = s("bd [sn cp]")
for e in p.query_arc(0, 1):            # all events between cycle 0 and cycle 1
    print(e.whole.begin, e.whole.end, e.value)
p.show()                               # shorter: print the first cycle
```

Each event has a `whole` (the full span of the note, as exact fractions) and a `value` (a dict of
controls such as `{"s": "bd", "gain": 0.8}`).

### Building by chaining

Every method returns a new pattern, so you chain them left to right:

```python
s("bd*2 sn").fast(2).gain(0.9).room(0.2).every(4, lambda p: p.rev())
```

`every(4, lambda p: p.rev())` means: "every 4th cycle, apply this function to the pattern". Functions
that take another function (`every`, `sometimes`, `off`, `jux`, ...) want a `lambda p: ...` where `p`
is the pattern so far.

### Names to avoid

`s`, `n`, `note`, `gain`, `pan`, `room`, `delay`, `size`, `speed`, `shape`, `sine`, `saw`, `tri`,
`square`, `rand`, `loop`, `play`, `render`, `samples` and `cps` are all library names. Do not use them as
variable names in your songs; `bass = ...`, `drums = ...`, `lead = ...` are safe.

### camelCase aliases

Every snake_case method also exists in camelCase (`degrade_by` = `degradeBy`, `fade_in` = `fadeIn`), so
Strudel code pastes in directly.

---

## 3. Mini-notation

Mini-notation is a tiny language inside strings for writing rhythms fast. It works in `s("...")`,
`n("...")`, `note("...")`, and in the argument of most controls and methods (`.gain("1 0.5")`,
`.fast("<1 2>")`).

### The basics

| write | means | example |
|---|---|---|
| space | steps in sequence, sharing one cycle equally | `"bd sn hh"` = three thirds |
| `~` | a rest (silence) | `"bd ~ sn ~"` |
| `[ ]` | group: the contents share one step | `"bd [sn cp] hh"` |
| `*n` | repeat n times, faster | `"bd*2 sn"`, `"[bd sn]*2"` |
| `/n` | stretch over n steps: slower | `"[bd sn]/2"` plays one half per cycle |
| `< >` | alternate: one thing per cycle | `"<bd sn cp>"`: bd, sn, cp, bd, ... |
| `!n` | repeat n times, same speed | `"bd!3 sn"` = bd bd bd sn |
| `@n` | weight: this step lasts n times longer | `"bd@3 sn"`: bd gets three quarters |
| `_` | hold the previous step (same as `@`) | `"bd _ _ sn"` = `"bd@3 sn"` |
| `,` | play at the same time (a chord or layers) | `"bd*2, hh*3"`, `"c3,e3,g3"` |
| `(k,n)` | euclidean rhythm: k hits spread over n steps | `"bd(3,8)"` |
| `(k,n,r)` | the same rotated by r steps | `"bd(3,8,2)"` |
| `:n` | sample number, `s("bd:3")` gives `{"s": "bd", "n": 3}` | `"bd:3 sn:1"` |
| `a .. b` | a range of numbers | `n("0 .. 7")` |
| `?` | drop this step at random, half the time | `"hh*8?"` |
| `?0.3` | drop it with that probability (0.3 = 30%) | `"hh*8?0.3"` |
| `a \| b \| c` | pick one at random each cycle | `"bd \| sn \| cp"` |
| `{a b c}%4` | polymeter: a 3-step pattern squeezed into 4 steps per cycle | `"{bd sn hh}%4"` |
| `{a b, c d e}` | polymeter without `%`: layers whose steps line up on the first layer's step count | |
| `.` | feet: groups separated by dots | `"bd sn . hh hh hh"` |

The random choices are deterministic: the same pattern at the same time always gives the same
answer, so renders are reproducible.

### Combining them

Everything nests, and numbers can themselves be patterns:

```python
s("bd*<2 3> [~ sn]")        # the repeat count alternates every cycle
s("bd(<3 5>,8)")            # euclidean rhythm that changes every cycle
s("<bd [sn cp]>!2 hh")      # alternate, repeat the result, then a hh
s("bd? sn? hh*4?0.2")       # random dropouts
```

### Euclidean rhythms

`(3,8)` places 3 hits as evenly as possible in 8 steps: `x . . x . . x .`. This one rule gives you the
core of a lot of the world's rhythms. Try `(5,8)`, `(7,16)`, `(3,4)`; add a third number to rotate it.

```python
s("bd(3,8)")                # x..x..x.
s("bd(3,8,2)")              # the same, starting 2 steps later
s("bd").euclid(3, 8)        # the same as a method
s("bd").euclid_inv(3, 8)    # the gaps instead of the hits
s("bd").euclid_legato(3, 8) # each hit lasts until the next one (for held notes)
```

### Note names

In `note("...")`, write note names: `c3`, `e3`, `f#3` or `fs3`, `eb3` or `ef3`. The number is the octave;
**`c3` is MIDI note 48** and `a4` is 69 (440 Hz). With no number, octave 3 is assumed. Numbers are also
accepted (`note("48 52 55")`), including decimals for microtones (`note("48.5")`).

---

## 4. Sounds, notes, chords and scales

### Choosing a sound: `s("...")`

`s` (also `sound`) picks what plays. With the built-in synth you have:

| name | what it is |
|---|---|
| `bd` `sn` `hh` `oh` `cp` `rim` | synthesised drums: kick, snare, closed hat, open hat, clap, rim shot (aliases: `kick`, `sd`/`snare`, `ch`/`hat`, `openhat`, `clap`) |
| `sine` `saw` `square` `tri` `noise` | oscillators (long names work too: `sawtooth`, `triangle`, `white`) |
| `gm_celesta` `gm_glockenspiel` `gm_vibraphone` `gm_acoustic_bass` `gm_cello` `gm_violin` `gm_choir_aahs` | synthesised instruments; any other `gm_*` name is a soft organ tone |

With a soundfont loaded (part 10) all 128 General MIDI instruments (`gm_acoustic_grand_piano`, ...)
play as real recordings, plus drum kits.

```python
s("bd sn hh cp")                    # drums
s("saw").note("c3 e3 g3")           # an oscillator playing notes
s("gm_violin").note("c4 d4 e4 g4")  # an instrument
note("c3 e3 g3").s("sine")          # the same idea, other order: both work
```

### Your own samples

Point pytidal at a folder of audio files and play them by name. A subfolder is a sound, the files inside are its
numbered takes, and a loose file is a sound of its own.

```
my_samples/
    kick/       0_soft.wav  1_hard.wav        s("kick")   s("kick:1")
    snare/      a.wav  b.wav                  s("snare:1")
    808_kick/   a.wav                         s("kick").bank("808")
    vocal.wav                                 s("vocal")
```

```python
# no-run
samples("my_samples")                      # in a song file; or --samples my_samples, or PYTIDAL_SAMPLES=my_samples
s("kick(3,8) ~ snare:1")                   # a beat from your own sounds
s("vocal").begin(0.25).end(0.5).speed(-1)  # the middle quarter, backwards
s("pad").note("c3 e3 g3").root(60)         # pitched: a note plays the sample at its own pitch when it equals `root`
```

### Downloading a sample pack

pytidal ships no samples, but `samples()` can fetch a pack from the internet once and keep it in a cache folder:

```python
# no-run
samples("github:user/their-pack")                         # a public GitHub repository: a folder per sound
samples("github:user/their-pack/main", only=["bd", "sn"])  # just some of the sounds, from a named branch
samples("https://example.com/pack/strudel.json")          # or a Strudel-style list: {"_base": "...", "bd": ["bd/1.wav"]}
```

- The layout in the repository is the same as for your own folders: each top-level folder is a sound and the audio
  files in it are its numbered takes. Only audio files are downloaded, and nothing downloaded is ever run.
- Files that are already in the cache are not fetched again, and with no network the earlier download is used. The
  cache is `%LOCALAPPDATA%\pytidal\samples` on Windows and `~/.cache/pytidal/samples` elsewhere (set `PYTIDAL_CACHE` to
  change it); delete the folder to start over.
- It refuses to fetch more than 300 MB at once (`max_mb=` changes that), so `only=[...]` is the way to take a part of a big
  pack. Only `https://` addresses are used.
- **Licences:** the pack's licence is between you and its author. pytidal does not check it, so make sure you may use
  the sounds the way you intend to, especially before sharing a song or a recording that contains them.

WAV files need nothing extra; flac, ogg and mp3 need `pip install soundfile`. Samples are cached, converted to the
song's sample rate once, and override a built-in drum with the same name (a `bd` folder replaces the synth kick).

| control | on a sample |
|---|---|
| `n(i)` / `"name:i"` | which take (wraps round if you ask for more than there are) |
| `bank("808")` | a name prefix: `s("kick").bank("808")` plays the sound `808_kick` if you have one, else plain `kick` |
| `speed(x)` | faster or slower and higher or lower; negative plays it backwards |
| `begin(x)` `end(x)` | the part of the sample to play, as fractions (0..1). `end` smaller than `begin` plays that part backwards |
| `note(n)` `root(n)` | pitch relative to the sample: `note` equal to `root` (default 60 = c4) plays it as recorded |
| `legato(x)` | clip the sample to the note's length (times `x`), with `release` (default 5 ms) as the fade |
| `nrpn("n:v")` `nrpnn(n)` `nrpv(v)` | a MIDI NRPN message, number and value each 0..16383; MIDI output only (see part 12) |
| `attack(s)` | fade in |
| `cut(n)` | a group: a new sound with the same `cut` on the same track cancels the previous one (open and closed hat, a monophonic bass) |
| `gain` `pan` `cutoff` `hcutoff` and every effect | as for any sound; a stereo sample keeps its image and `pan` balances it |

Slicing a long sample (a drum break, a vocal) is a pattern job:

```python
# no-run
s("break").slice(4, "0 2 1 3")             # four quarters of the sample, in that order: the rhythm comes from the indices
s("break").slice(8, "0 [1 2] 3*2 7")       # eight slices; patterns inside the indices work
s("break").splice(4, "0 1 2 3")            # the same, but each slice is stretched to fit its event exactly
```

### Pitch: `note`, `n`, `freq`

- `note("c3 e3")` takes note names or MIDI numbers.
- `freq(440)` sets the frequency in Hz directly.
- `n(...)` sets a number. **With the built-in synth, a bare `n("0 2 4")` is treated as MIDI note 0, 2, 4**
  (inaudibly low). Use `n` together with `.scale(...)` to get proper pitches.

### Scales

`n("0 2 4").scale("C:minor")` turns scale degrees into notes. The text is `root:scale`.

```python
n("0 2 4 7").scale("C:minor").s("saw")      # C minor, from octave 3
n("0 .. 7").scale("D:dorian").s("tri")      # a whole scale upward
n("<0 3 5>").scale("A:minor_pentatonic").s("sine")
```

Degrees past the end of the scale climb octaves, negative degrees go down. Scales available:
`major` (`ionian`), `minor` (`aeolian`), `dorian`, `phrygian`, `lydian`, `mixolydian`, `locrian`,
`harmonic_minor`, `melodic_minor`, `pentatonic` (`major_pentatonic`), `minor_pentatonic`, `blues`,
`whole`, `chromatic`. The root is a note name without octave (`C`, `F#`, `Bb`...).

### Chords

Use commas inside one step:

```python
note("c3,e3,g3")                       # a C major chord, held a whole cycle
note("<c3,e3,g3 f3,a3,c4>")            # two chords, one per cycle
note("[c3,e3,g3] [d3,f3,a3]").s("saw").gain(0.4)
```

Chords can also be built by stacking offsets: `note("c3").add(note("0,4,7"))` (see `add` in part 6).

### Arpeggios

`.arp(mode)` plays a chord's notes one after another within the step the chord occupies:

```python
note("c3,e3,g3").arp("up")                  # c3 e3 g3
note("c3,e3,g3").arp("updown")              # up then down (modes: up, down, updown, downup)
note("c3,e3,g3,b3").arp("0 2 1 3 2")        # or your own pattern of chord positions
note("<[d3,f#3,a3,c#4] [b2,d3,f#3,a3]>").arp("<[0 1 2 3 2 1] [0 2 1 3]>")
```

All the modes, for the chord `c3 e3 g3 b3 d4` (written as 1 2 3 4 5 from the bottom):

| mode | order |
|---|---|
| `up` / `down` | 1 2 3 4 5 / 5 4 3 2 1 |
| `updown` / `downup` | 1 2 3 4 5 4 3 2 / 5 4 3 2 1 2 3 4 (the turning notes are not repeated) |
| `up&down` / `down&up` | 1 2 3 4 5 5 4 3 2 1 / 5 4 3 2 1 1 2 3 4 5 (the ends are repeated) |
| `converge` | 1 5 2 4 3: from both ends towards the middle |
| `diverge` | 3 4 2 5 1: from the middle outwards |
| `disconverge` | 1 5 2 4 3 4 2 5 1: in, then out again |
| `pinkyup` | 1 5 2 5 3 5 4 5: the top note between each |
| `pinkyupdown` | 1 5 2 5 3 5 4 5 4 5 3 5 2 5 1 5 |
| `thumbup` | 1 2 1 3 1 4 1 5: the bottom note between each |
| `thumbupdown` | 1 2 1 3 1 4 1 5 1 4 1 3 1 2 |
| `random` | every step picks any note of the chord, so notes can repeat; new every cycle |
| `shuffle` | each note once, in a new random order every cycle |

`.rolled()` (strum) staggers the chord's notes so they start one after another but still all ring:

```python
note("c3,e3,g3,c4").rolled()           # a gentle strum; rolled_by(0.5) for a wider one
```

---

## 5. Controls

A control is something you set on a pattern: `.gain(0.5)`, `.cutoff(800)`. Each takes a number, a
mini-notation string (`.gain("1 0.5 0.7")`), or a pattern (`.cutoff(sine.range(300, 3000))`). You can
also start a pattern from one: `gain(0.5)` alone is a pattern with a single control.

Controls the **built-in synth** uses are marked ✔; others are passed through to SuperDirt only.

### Level and position

| control | what it does |
|---|---|
| `gain(x)` ✔ | volume. Squared curve (like Strudel): `0.5` is a quarter of the power. Default 1 |
| `velocity(x)` ✔ | note strength 0..1, default 0.8. Only soundfont instruments use it |
| `pan(x)` ✔ | 0 = left, 0.5 = centre (default), 1 = right |

### Pitch and speed

| control | what it does |
|---|---|
| `speed(x)` ✔ | playback speed of **drums**: `2` = an octave up and half as long, `-1` = backwards. Pitched sounds ignore it (use `note`) |
| `freq(hz)` ✔ | pitch in Hz |
| `accelerate(x)` ✔ | a pitch slide: the speed changes in a straight line from 1 to `1 + x` over the note (`1` ends an octave up, `-0.5` an octave down); the sound gets shorter or longer with it |
| `detune` | SuperDirt only |

### Envelope (the shape of one note)

| control | what it does |
|---|---|
| `attack(s)` ✔ | seconds to fade in. Alias `att` |
| `decay(s)` ✔ | seconds to fall from the peak to the sustain level. Alias `dec` |
| `sustain(x)` ✔ | level held while the note lasts, 0..1. Alias `sus` |
| `release(s)` ✔ | seconds to fade out after the note ends. Alias `rel` |
| `legato(x)` ✔ | how long the key is held, as a multiple of the event's length (default 1). `legato(0.5)` = staccato, `legato(2)` = overlapping |

Oscillators default to attack 0.001 / decay 0.05 / sustain 0.6 / release 0.01. `gm_*` instruments
default to a fast attack and a 0.3 s release. If you set only some of the four, the others take
neutral values (instant attack/decay, sustain 1 unless you set a decay, release 0.01). With a
soundfont, the font's own envelope is used until you set one of these.

```python
note("c3 e3 g3").s("saw").attack(0.05).release(0.4)       # soft, ringing
note("c3*8").s("square").decay(0.1).sustain(0).gain(0.5)  # plucky
```

### Filters

| control | what it does |
|---|---|
| `cutoff(hz)` ✔ | low-pass filter: removes highs above that frequency. Alias `lpf` |
| `hcutoff(hz)` ✔ | high-pass filter: removes lows. Alias `hpf` |
| `resonance(x)` | SuperDirt only. Alias `lpq` |
| `vowel("a" "e" "i" "o" "u")` ✔ | shape the sound like a spoken vowel |

Filters are 12 dB per octave. Patterns work: `.cutoff("<400 800 1600>")`.

### Space: reverb and echo

| control | what it does |
|---|---|
| `room(x)` ✔ | how much of the sound goes to the reverb, 0..1 |
| `size(x)` ✔ | reverb size 0..1, default 0.5 (fades out in about 1.2 s / 2 s / 6 s at 0 / 0.5 / 1). Aliases `sz`, `roomsize` |
| `delay(x)` ✔ | how much goes to the echo, 0..1 |
| `delaytime(s)` ✔ | seconds between echoes, default 0.25. Aliases `delayt` |
| `delayfeedback(x)` ✔ | how many repeats, 0..0.95, default 0.5. Alias `delayfb` |

| `damp(x)` ✔ | darker reverb: 0 = bright (default), 1 = a dull tail (a low-pass from about 13 kHz down to 1 kHz) |
| `pingpong(1)` ✔ | echoes that bounce left, right, left... instead of staying put |

Sounds with different `size`, `damp` or echo settings get their own reverb or echo (at most 8 of each at
once). `orbit` selects an effect bus in SuperDirt and is not used by the built-in synth.

### Dirt and lo-fi

| control | what it does |
|---|---|
| `shape(x)` ✔ | soft distortion, 0..<1 |
| `crush(bits)` ✔ | bit crusher: fewer bits = crunchier (try 4 to 8) |
| `coarse(n)` ✔ | sample-rate reduction: keeps every nth sample |
| `reverse(1)` ✔ | plays the sound backwards |

### Movement (modulation)

| control | what it does |
|---|---|
| `lpenv(octaves)` ✔ | filter envelope: `cutoff` (default 500 Hz) opens by that many octaves when the note starts. Negative = starts dark, opens. Shape it with `lpattack` (0.005), `lpdecay` (0.2), `lpsustain` (0), `lprelease` (0.1) |
| `lplfo(hz)` ✔ | wobbling cutoff; `lplfodepth` in octaves (default 1) |
| `tremolo(hz)` ✔ | volume wobble; `tremolodepth` 0..1 (0.5) |
| `vibrato(hz)` ✔ | pitch wobble; `vibratodepth` in cents (30) |
| `panlfo(hz)` ✔ | auto-pan around `pan`; `pandepth` 0..1 (0.5) |
| `penv(semitones)` ✔ | pitch envelope: starts that far away and settles; `pdecay` seconds (0.12). Good for kick "zaps" |
| `chorus(x)` ✔ | thicker, wider sound; `chorusrate` (Hz, 0.8), `chorusdepth` (0..1, 0.5) |
| `phaser(hz)` ✔ | sweeping notches; `phaserdepth` (0.75), `phasercenter` (Hz, 1000), `phasersweep` (Hz, 1500) |
| `flanger(hz)` ✔ | a short delay swept by an LFO: the jet-plane sweep. `flangerdepth` 0..1 (0.8), `flangerdelay` in ms (2), `flangerfeedback` 0..0.95 (0.4) |
| `ring(hz)` ✔ | ring modulation: multiplies the sound by a sine, giving bell-like, metallic or robotic tones; `ringdepth` 0..1 (1) |
| `lfosync(1)` ✔ | let the LFOs run on the song clock instead of restarting with every note (see below) |
| `fm(index)` ✔ | FM synthesis on oscillators; `fmh` is the harmonic ratio (default 1) |

**What is an LFO?** A *low-frequency oscillator*: a slow wave, a fraction of a hertz up to about 20 Hz, that
nudges some other control up and down. Too slow to hear as a note, it is heard as movement: an LFO on the
volume is a tremolo, on the pitch a vibrato, on a filter's cutoff a wobble or wah, on the pan an auto-pan.

By default each note starts its LFOs from the beginning, so every note wobbles the same way. Add `lfosync(1)`
and the LFOs run on the song clock instead: a 1 Hz tremolo is at its trough once a second, whichever notes
happen to be playing, which is how a hardware synth's free-running LFO behaves. It applies to `tremolo`,
`vibrato`, `panlfo`, `lplfo`, `flanger` and `ring`. For a wobble you want to shape yourself, drive a control with
a signal: `.cutoff(sine.range(300, 3000).slow(4))`.

```python
note("c3*4").s("saw").cutoff(600).lplfo(1).lplfodepth(2).lfosync(1)    # one slow wobble across the four notes
```

### Dynamics: compressor and limiter

A compressor turns down what gets too loud, so a drum bus or a bass sits steady in the mix; a limiter is a wall
nothing passes. Both work on the **whole track** the notes are on (the sum of everything `d1` plays), not on each
note, and the latest note that sets them decides the settings:

| control | what it does |
|---|---|
| `compressor(db)` | the threshold in dB (try -18): above it the level is reduced. Turns the compressor on |
| `compressorratio(x)` | how hard: 4 means every 4 dB over the threshold comes out as 1 dB (default 4) |
| `compressorattack(s)` | how quickly it clamps down (default 0.01) |
| `compressorrelease(s)` | how quickly it lets go (default 0.15) |
| `compressorgain(db)` | make-up gain after compression (default 0) |
| `limiter(db)` | the ceiling in dB (try -1): reacts at once, so no sample passes it. Turns the limiter on |

```python
d1(s("bd*4 sn*2 hh*8").gain(1.2).compressor(-20).compressorratio(4).compressorgain(3).limiter(-1))
d2(note("c2*8").s("saw").cutoff(400).compressor(-24).compressorratio(8))     # a steady bass
```

When you render the whole mix (`--render`) or stems, each track is compressed on its own. If you build the mix
yourself in Python with `render(stack(...))`, everything is one track; pass a dict (`render({"d1": a, "d2": b})`)
to keep them apart. The limiter on the master output is separate and always on: it turns the level down when the mix would pass -1 dBFS (it never
bends the waveform), and a rendered file is turned down as a whole instead.

### Sidechain ducking

A loud hit on one track can dip another, the classic "pumping" of dance music:

| control | what it does |
|---|---|
| `duck(depth)` | on the trigger (usually the kick): how deep to dip, 0..1. The trigger can be silent (`.gain(0)`) |
| `ducked(amount)` | on what should dip: how much it follows the trigger, 0..1 |
| `tailducked(amount)` | on a sound with `room` or `delay`: also dip its ringing reverb and echo tail, 0..1 (`ducked` only quiets what goes *into* the reverb, so the tail keeps ringing through the kick) |
| `duckattack(s)` / `duckrelease(s)` | how fast the dip starts (0.005) and recovers (0.25) |

```python
d1(s("bd*4").duck(0.8))                                      # the kick triggers the dip
d2(note("c3 e3 g3 e3").s("saw").ducked(1).gain(0.5))         # the bass pumps with it
d3(s("bd*4").gain(0).duck(0.8).duckrelease(0.2))             # a silent "ghost" kick that only pumps
```

### Fades (per note gain ramps)

`fadefrom(x)` and `fadeto(x)` set a gain ramp across each note: `fadefrom` at its start, `fadeto` at its end,
held afterwards. You normally get them from `fade_in`, `fade_out` and `crossfade_loop` (part 6), but you can set
them by hand: `s("hh*4").fadefrom(0).fadeto(1)`.

### Other

| control | what it does |
|---|---|
| `kit(name)` ✔ | play drum names from a soundfont drum kit (part 10) |
| `program(n)` ✔ | play any preset of the loaded soundfont by number, whatever `s` says (part 10) |
| `bank(n)` ✔ | with `program`, the soundfont bank (default 0). A text bank name is ignored, so songs written for SuperDirt still play |
| `begin`, `end`, `cut`, `root` ✔ | for your own samples (part 4) |
| `unit`, `channel`, `squiz`, `orbit` | passed to SuperDirt; the built-in synth ignores them |

---

## 6. Changing patterns

Every method here takes a pattern and returns a new one. Arguments marked *patternable* also take a
mini-notation string: `.fast("<1 2 4>")`.

### Combining patterns

| function | what it does |
|---|---|
| `stack(a, b, ...)` | play them at the same time |
| `cat(a, b, ...)` (`slowcat`) | one pattern per cycle, in turn |
| `seq(a, b, ...)` (`fastcat`, `sequence`) | squeeze them all into one cycle |
| `timecat((3, a), (1, b))` | like `seq` but with weights |
| `polymeter(steps, [a, b], [c, d, e])` | each list is a sequence played at `steps` steps per cycle |
| `arrange((4, a), (8, b))` | a song: `a` for 4 cycles, then `b` for 8, then loop (part 7) |
| `silence` | nothing |
| `pure(x)` | one event per cycle holding `x` |

```python
stack(s("bd*2"), s("hh*8").gain(0.5))
cat(s("bd sn"), s("bd bd sn"))                  # alternates every cycle
seq(s("bd"), s("sn sn"))                        # same as s("bd [sn sn]")
timecat((3, s("bd")), (1, s("sn")))            # bd for 3/4 of the cycle, then sn
polymeter(3, [s("bd"), s("sn")], [s("hh"), s("cp"), s("oh"), s("rim")])
```

Methods do the same on an existing pattern: `p.stack(q)`, `p.cat(q)`, `p.superimpose(f)`,
`p.layer(f1, f2)`.

### Time

| method | what it does |
|---|---|
| `fast(n)` / `slow(n)` | *patternable.* Speed up or slow down |
| `early(t)` / `late(t)` | *patternable.* Shift earlier or later by t cycles |
| `rev()` | play each cycle backwards |
| `iter(n)` / `iter_back(n)` | shift the start by one n-th each cycle (forwards or backwards) |
| `palindrome()` | forwards, then backwards, alternating cycles |
| `compress(b, e)` | squeeze each cycle into the part between b and e of the cycle |
| `fast_gap(n)` | speed up n times but leave a gap, so it plays once at the start of the cycle |
| `zoom(b, e)` | play only the part of each cycle between b and e, stretched to fill it |
| `linger(t)` | repeat the first fraction t of each cycle to fill it (negative: the last part) |
| `ribbon(start, length)` | loop `length` cycles starting at cycle `start` |
| `swing(n)` / `swing_by(amount, n)` | delay every second event of n slices (a shuffle feel) |
| `rot(n)` | shift the *values* n steps along, keeping the rhythm |
| `hurry(n)` | `fast(n)` and raise the speed by the same factor |
| `inside(n, f)` / `outside(n, f)` | apply `f` as if the pattern were n times slower / faster |

```python
n("0 1 2 3").fast(2)
n("0 1 2 3").iter(4)               # cycle 0: 0 1 2 3, cycle 1: 1 2 3 0, cycle 2: 2 3 0 1 ...
n("0 1 2 3").rot(1)                # 1 2 3 0
n("0 1 2 3").linger(0.25)          # 0 0 0 0
s("bd sn").compress(0.25, 0.75)    # both hits in the middle half of the cycle
s("hh*8").swing(4)
```

### Rhythm and structure

| method | what it does |
|---|---|
| `euclid(k, n, rot=0)` | euclidean rhythm from any pattern |
| `euclid_inv(k, n)` / `euclid_legato(k, n)` | the gaps / hits that last until the next hit |
| `struct("t f t t")` | impose a rhythm on a pattern: `t`/`1` = hit, `f`/`0` = rest |
| `mask("1 0 1 1")` | keep only the parts where the mask is true |
| `segment(n)` | sample a pattern (or signal) n times per cycle |
| `ply(n)` | repeat each event n times within its own length |
| `ply_with(n, f)` | like `ply` but repetition k has `f` applied k times |
| `degrade()` / `degrade_by(x)` | randomly drop events (x = chance to drop) |
| `undegrade_by(x)` | keep exactly the events `degrade_by(x)` would drop |
| `press()` / `press_by(t)` | start each event partway through (a push-off-the-beat feel) |
| `brak()` | every other cycle squashed into half a cycle and pushed back a quarter |
| `bite(n, indices)` | cut each cycle in n parts and play them in the order of `indices` |
| `chunk(n, f)` | each cycle apply `f` to a different n-th of the pattern, in turn |
| `collect()` | group events starting together into one event holding a list |
| `slice(n, indices)` / `splice(n, indices)` | play parts of a sample in the order of `indices` (part 4) |
| `chop(n)` | cut each event into `n` pieces that play the sample from start to finish (within an existing `begin`/`end`) |
| `striate(n)` | `n` copies of the pattern, copy `i` playing piece `i` of every sample, so the samples are interlaced |
| `loop_at(n)` (`loopAt`) | stretch each sample to fill `n` cycles, played once per `n` cycles |

```python
n("5").struct("t f t t")                     # n 5 on steps 1, 3 and 4
n("0 1 2 3").mask("1 0 1 1")                 # step 2 removed
sine.range(0, 1).segment(4)                  # four sampled values per cycle
n("0 1").ply(2)                              # 0 0 1 1
n("0 1 2 3").bite(4, "0 2")                  # first quarter, then third quarter
n("0 1 2 3").chunk(4, lambda p: p.add(n(10)))   # +10 on a different step each cycle
```

### Conditions: do something sometimes

| method | what it does |
|---|---|
| `every(n, f)` | apply `f` on cycles 0, n, 2n... (`first_of` is the same) |
| `last_of(n, f)` | apply `f` on the last of every n cycles |
| `when_cycle(test, f)` | apply `f` on cycles where `test(cycle_number)` is true |
| `within(b, e, f)` | apply `f` only to the part of each cycle between b and e |
| `sometimes(f)` | apply `f` to a random half of the events |
| `sometimes_by(x, f)` | apply `f` to each event with probability x |
| `often` / `rarely` / `almost_always` / `almost_never` | probability 0.75 / 0.25 / 0.9 / 0.1 |
| `always(f)` / `never(f)` | always / never apply it |
| `somecycles(f)` / `somecycles_by(x, f)` | apply `f` to a random set of whole cycles |

```python
s("bd sn").every(4, lambda p: p.fast(2))                 # busier every 4th bar
s("hh*8").sometimes(lambda p: p.speed(2))                # some hats an octave up
s("bd sn").within(0.5, 1, lambda p: p.fast(2))           # speed up only the second half
s("bd*4").when_cycle(lambda c: c % 3 == 2, lambda p: p.rev())
```

### Layering and stereo

| method | what it does |
|---|---|
| `superimpose(f)` | stack the pattern with `f(pattern)` |
| `layer(f1, f2, ...)` | stack the results of several functions |
| `off(t, f)` | stack the pattern with `f(pattern)` shifted t cycles later (the classic echo-harmony) |
| `echo(times, time, feedback)` | repeat each event, `time` cycles apart, getting quieter |
| `cc(number, channel=None)` | a MIDI knob or slider as a signal from 0 to 1; needs `--midi-in` (part 12) |
| `op(symbol, other)` | Tidal's operators as a string: `"#"`, `"\|+\|"`, `"\|+"`, `"+\|"`, `"\|<"`, `"\|>"`, with `+ - * / % ++ < >` in the middle. Bars say where the rhythm comes from: both bars, only where the two overlap; left bar, this pattern's; right bar, `other`'s. `<` keeps this pattern's values, `>` takes `other`'s |
| `a >> b`, `a << b`, `a.set(b)` | short for `#` (`a.op("#", b)`: a's rhythm, b's controls win), `\|<` (a's rhythm, a's controls win), and `#` again |
| `stut_with(n, time, f)` (`stutWith`, `echo_with`) | n copies, `time` cycles apart; each copy is the one before, moved later, with `f` applied once more (Tidal's `stutWith`) |
| `choose_cycles(a, b, ...)` (`chooseCycles`) | one of the arguments for each whole cycle, picked at random but the same on every play |
| `jux(f)` | the original on the left, `f(pattern)` on the right |
| `jux_by(amount, f)` | like `jux` but with a narrower stereo spread (1 = full) |
| `mul_gain(x)` | multiply the gain of every event |

```python
note("c3 e3 g3").off(0.125, lambda p: p.add(note(12)).gain(0.5))   # an octave-up echo
s("hh*4").echo(3, 0.125, 0.5)
s("bd sn").jux(lambda p: p.rev())
```

### Numbers and values

| method | what it does |
|---|---|
| `add(x)` `sub(x)` `mul(x)` `div(x)` `mod(x)` | arithmetic with another pattern. `n("0 1") + 2` also works |
| `range(lo, hi)` | scale a 0..1 signal to lo..hi |
| `fmap(f)` / `with_value(f)` | change every value with a Python function |
| `filter_values(f)` | keep only events whose value passes the test |
| `scale(name)` | turn degrees into notes (part 4) |

`add` takes its **structure from the left**: `n("0 1") + n("10 20 30")` still has two events per cycle.
`add(x, how="both")` takes structure from both sides.

```python
n("0 1 2") + 12                                  # shorthand for .add(...)
note("c3 e3").add(note("<0 7>"))                 # transpose up a fifth every other cycle
s("hh*4").gain(sine.range(0.3, 1))               # gain follows a sine
```

### Signals and randomness

Signals are continuous patterns, numbers from 0 to 1. Turn them into steps with `.segment(n)` or let a
control sample them (`.cutoff(sine.range(...))`).

| name | what it is |
|---|---|
| `sine` `cosine` `saw` `isaw` `tri` `square` | smooth or stepped waves over one cycle (`isaw` falls) |
| `rand` | random 0..1, new value at each moment |
| `irand(n)` | random whole numbers 0..n-1 |
| `perlin` | smooth random |
| `choose("a", "b", "c")` | a random pick; combine with `.segment(n)` |
| `wchoose((a, 1), (b, 3))` | weighted random pick |
| `randcat(p1, p2, ...)` | one random pattern per cycle |
| `run(n)` | the numbers 0..n-1 in a cycle (`n(run(8))`) |
| `steady(x)` | a constant |
| `signal(f)` | your own: `signal(lambda t: t % 1)` |

```python
s("hh*8").gain(rand.range(0.4, 1))                 # human-ish hats
n(irand(8).segment(8)).scale("C:minor").s("tri")  # a random melody in C minor
s("bd*4").cutoff(perlin.range(300, 2000))
n(run(8)).scale("C:major").s("saw")                # a scale run
```

### Sections of a pattern in time: fades and loops

| method | what it does |
|---|---|
| `fade_in(cycles, start=0, curve="linear", every=None)` | silent before `start`, full volume `cycles` later |
| `fade_out(cycles, end, curve="linear", every=None)` | full volume until `cycles` before `end`, silent after |
| `crossfade_loop(length, fade, curve="equal_power")` | make the first `length` cycles loop with a crossfaded seam |
| `rev_range(begin, end, sound=False, every=None)` | play the stretch between two cycles backwards (`sound=True` reverses each note's audio too) |

Each note gets a straight ramp across its own length, so even a long pad fades smoothly, and chained fades
multiply. Curves: `linear`, `equal_power`, `smooth`, `exponential`. `every=N` repeats the effect on each N-cycle
loop of a song. `crossfade_loop` needs `fade` cycles of material after `length`: each pass plays the middle
untouched, the start fading in, and what follows the end fading out underneath, so the loop tail runs into what
would really have come next.

```python
pad = note("<c3,e3,g3 f3,a3,c4>").s("saw").cutoff(900).release(1)
pad.fade_in(4)                                   # swell in over 4 bars
pad.fade_out(4, end=16)                          # die away over bars 12..16
pad.fade_in(2, every=16).fade_out(2, end=16, every=16)     # on every loop of a 16-bar song
pad.crossfade_loop(8, 2)                         # an 8-bar loop whose seam is 2 bars of crossfade
```

Position arguments count from the start of the pattern *as it is when you apply the function*, so put fades
**after** any `fast`/`slow`.

The lengths and positions can be patterns too (`cycles`, `start`, `end`, `length`, `fade`): the value in
force at each moment is used.

```python
pad.fade_in("<4 8>")                              # a 4-bar fade, then an 8-bar one, then 4 again...
pad.fade_out("<2 4>", end="<16 32>")
```

---

## 7. Writing a song

### Tracks

`d1(...)` to `d12(...)` are 12 tracks. Each plays one pattern, forever. Calling `d1` again replaces
what track 1 plays (live, on the next bar). `hush()` silences everything.

```python
d1(s("bd*2 [~ bd] bd").gain(0.8))
d2(s("~ sn").gain(0.6))
d3(s("hh*8").gain(0.4).pan(sine.range(0.2, 0.8)))
```

Separate tracks matter: they can be muted and soloed live (part 8), each renders to its own file as a
*stem* (part 11), and sidechain ducking works between them.

### Sections with `arrange`

`arrange((cycles, pattern), ...)` lays patterns end to end and loops the whole thing. Name the sections to
be able to jump between them:

```python
drums_a = s("bd*2 [~ bd] bd, ~ sn").gain(0.8)
drums_b = stack(drums_a, s("hh*8").gain(0.4))
bass_a = note("c2 [~ c2] eb2 g1").s("saw").cutoff(500).gain(0.6)

d1(arrange(("intro", 4, drums_a), ("verse", 8, drums_b), ("outro", 4, drums_a)))
d2(arrange(("intro", 4, silence), ("verse", 8, bass_a), ("outro", 4, silence)))
```

- Each section starts at *its own* cycle 0, so `<a b>` inside a section always starts with `a`.
- Give every track's `arrange` the same section lengths so they stay aligned.
- Chaining a method onto the result (`arrange(...).gain(0.5)`) works, but **drops the section names**. Pass
  the `arrange(...)` result straight to `dN` for `goto`/`loop`/`--section`, and apply effects to the section
  patterns.
- The song's length is the total of its sections; `--cycles` should match it for exports.
- **An intro that plays once, then a body that loops:** `arrange(..., loop_from="verse")` plays the whole song
  one time, then repeats from that section for ever (`loop_from` takes a section name or a cycle number).
  `where()`, `sections()`, `goto` and `loop` follow it, and `--cycles` longer than the song renders the repeats.

```python
song = arrange(("intro", 4, drums_a), ("verse", 8, drums_b), ("outro", 4, drums_a), loop_from="verse")
d1(song)                                  # intro, verse, outro, then verse, outro, verse, outro, ...
```

### A full song, step by step

This is `examples/tutorial_song.py`. Read it as a recipe: rhythm first, then bass, harmony, melody, then
structure and polish.

```python
setcps(124 / 240)                                   # 124 bpm

# 1. The drums
kick = s("bd*4").gain(0.9).duck(0.7)               # four on the floor; the kick triggers the pump
snare = s("~ sn").gain(0.7).room(0.15)
hats = s("hh*8").gain(rand.range(0.25, 0.55)).pan(0.6)
offbeat = s("~ oh").gain(0.35)
perc = s("rim(3,8,2)").gain(0.4)

# 2. The bass: a saw through a filter that opens on every note
bass = (note("<c2 c2 ab1 bb1>*4").s("saw")
        .lpenv(3).cutoff(250).lpdecay(0.15).gain(0.55).ducked(0.9))

# 3. The harmony: chords, one per bar, with a slow filter sweep and reverb
chords = (note("<[c3,eb3,g3] [c3,eb3,g3] [ab2,c3,eb3] [bb2,d3,f3]>").s("saw")
          .attack(0.05).release(0.6).gain(0.28)
          .cutoff(sine.range(600, 2500).slow(8)).room(0.35).size(0.7).ducked(0.7))

# 4. The melody: random notes from a scale, with echo
melody = (n("<0 3 5 7>*2 [2 4] ~").scale("C:minor").add(note(12)).s("tri")
          .off(0.25, lambda p: p.gain(0.5)).gain(0.35).delay(0.35).delaytime(0.1875).room(0.2))

# 5. A riser into the chorus: noise that gets louder and brighter
riser = s("noise").note(0).cutoff(sine.range(300, 6000).slow(4)).gain(0.3).fade_in(4)

# 6. Structure: 4-bar intro, 8-bar verse, 8-bar chorus, 4-bar outro
d1(arrange(("intro", 4, stack(hats, offbeat)),
           ("verse", 8, stack(kick, snare, hats)),
           ("chorus", 8, stack(kick, snare, hats, offbeat, perc)),
           ("outro", 4, stack(kick, hats))))
d2(arrange(("intro", 4, silence), ("verse", 8, bass), ("chorus", 8, bass), ("outro", 4, silence)))
d3(arrange(("intro", 4, chords), ("verse", 8, silence), ("chorus", 8, chords), ("outro", 4, chords.fade_out(4, end=4))))
d4(arrange(("intro", 4, silence), ("verse", 8, silence), ("chorus", 8, melody), ("outro", 4, silence)))
d5(arrange(("intro", 4, silence), ("verse", 8, riser.slow(1)), ("chorus", 8, silence), ("outro", 4, silence)))
```

Try it: `python -m pytidal examples/tutorial_song.py --watch --sink audio`, then change a number and save.
Render it: `python -m pytidal examples/tutorial_song.py --render tutorial.ogg --cycles 24` (24 = 4 + 8 + 8 + 4,
the length of the arrangement). It is a one-shot song with an intro and an outro; if you add `--loop --check-loop`
the check will rightly report a level jump, because the quiet ending does not match the busy start (part 11 shows
how to make something loop instead).

Habits that make songs sound good:

- **Gain-stage as you go.** Layers add up. Keep each part around `gain(0.3)` to `0.8` and leave room.
- **Give every part its own space:** different `pan`, different `cutoff`, `room` on pads, dry bass and kick.
- **Vary slowly.** `every(4, ...)`, `<a b c d>` and slow signals (`.slow(8)`) make a loop breathe.
- **Randomness with a seed:** `rand`, `?` and `sometimes` repeat the same way every time, so a piece you like
  stays the same.

---

## 8. Playing live

### The REPL and watch mode

```bash
python -m pytidal                                # REPL with the print sink
python -m pytidal --sink audio                   # REPL with sound
python -m pytidal song.py --watch --sink audio   # run song.py and re-run it every time you save
python -m pytidal song.py --cps 0.6 --sink audio # start tempo; setcps in the file overrides it
```

In `--watch` mode the whole file re-runs on save. Calling `d1(...)` replaces that track on the next
cycle boundary; the clock never stops, so everything stays in time. Remove a track's line and it keeps
playing until you `hush()` or replace it: use `d1(silence)` to stop one track.

Commands available in the REPL and in files:

| command | what it does |
|---|---|
| `d1(p)` ... `d12(p)` | set a track |
| `hush()` | silence everything |
| `setcps(x)` / `cps(x)` | tempo in cycles per second |
| `mute("d3")` `unmute("d3")` | silence / restore tracks (also `mute("d3", "d4")`, `mute(3)`, `mute(["d3", "d4"])`; `unmute()` restores all) |
| `solo("d1")` `unsolo()` | play only the soloed tracks (`solo("d1", "d2")` for two) |
| `tracks()` | list tracks and whether they play |
| `goto(where, when="bar")` | jump to another place in the song |
| `loop(name=None, when="bar")` `unloop()` | repeat a section |
| `where()` `sections()` | print the position / the section table |
| `play(p, cycles, cps)` | render a pattern to a temp file and play it |
| `render(p, cycles, cps)` | render to a numpy array |

### Mute and solo

```python
# no-run
mute("d3")           # the drums keep going, the pad is silent (faded out over ~12 ms)
solo("d2")           # only the bass
unsolo()
unmute()             # everything back
```

Mute and solo survive saving the file and even `hush()` and rewriting a track, so you can mute the drums
while you rewrite them. If something is both muted and soloed, mute wins. A muted track's reverb send and
sidechain stop too. `mute("d4")` also works as a line in a song file.

### Jumping around the song

`goto` needs sections named in `arrange`:

```python
# no-run
goto("chorus")                    # jump at the next bar line (the default)
goto("chorus", when="section")    # ...or when the current section ends
goto("chorus", when="now")        # ...as soon as possible
goto("next")   goto("prev")   goto("again")   goto("start")   goto(24)    # relative moves, or a cycle number
loop("chorus")                    # keep repeating one section (loop() = the one you are in)
unloop()
sections()                        # table of sections with an arrow at the current one
where()                           # "cycle 21.37  section 'verse' bar 2 of 8  | looping this section"
```

The clock never stops, so the rhythm stays in time: only the position in the song jumps, exact to the
sample. Notes are queued a moment ahead (0.6 s with the audio sinks), so a jump lands after what is already
queued, and a note already sounding rings out.

---

## 9. Effects and modulation recipes

Short patterns to copy and change.

```python
# Wobble bass: a filter that swings twice a bar
note("<c2 eb2>").s("saw").cutoff(300).lplfo(2).lplfodepth(2).gain(0.6)

# Plucky filter envelope on every note
note("c3*8").s("saw").cutoff(300).lpenv(3).lpdecay(0.12).gain(0.5)

# A kick with a pitch drop
s("bd*4").s("sine").note(36).penv(12).pdecay(0.08).decay(0.3).sustain(0).gain(0.9)

# Auto-pan on a pad
note("c3,e3,g3").s("tri").panlfo(0.25).pandepth(1).gain(0.3)

# Tremolo strings
note("c3,g3").s("gm_violin").tremolo(6).tremolodepth(0.6)

# Vibrato lead
note("<c4 e4 g4 e4>").s("sine").vibrato(5).vibratodepth(40).release(0.2)

# Thick detuned-feeling pad with chorus and phaser
note("c3,e3,g3").s("saw").chorus(0.7).phaser(0.3).cutoff(1800).room(0.4).gain(0.3)

# Talking synth: change the vowel each cycle
note("c3 e3 g3 e3").s("saw").vowel("<a e i o u>").gain(0.5)

# Lo-fi drums
s("bd sn hh*4").crush(6).coarse(4).gain(0.6)

# Echoing hats
s("hh*2").delay(0.5).delaytime(0.1875).delayfeedback(0.6).gain(0.5)

# Sidechain pump: bass ducked by a silent kick
stack(s("bd*4").gain(0).duck(0.9), note("c2*8").s("saw").cutoff(500).ducked(1).gain(0.5))

# A fade in and out over 16 bars
note("c3 e3 g3 e3").s("tri").gain(0.5).fade_in(4).fade_out(4, end=16)

# A reverse-cymbal swell using reversed sound
s("oh").reverse(1).room(0.3)
```

---

## 10. Soundfonts and drum kits

A SoundFont (`.sf2`) is a file of recorded instruments. With one loaded, the `gm_*` names play real
recordings. **Nothing changes unless you load a font.** The reader is written from the public SoundFont 2.04
specification. Soundfonts are not part of this repository: keep them out of git and keep each font's licence
with it (FluidR3 GM is MIT-licensed; `sudo apt install fluid-soundfont-gm` puts it at
`/usr/share/sounds/sf2/FluidR3_GM.sf2`).

```python
# no-run
soundfont("/usr/share/sounds/sf2/FluidR3_GM.sf2")      # in a song file or the REPL; soundfont(None) turns it off
note("c3 e3 g3").s("gm_violin")                       # now a real violin
n("0 2 4").scale("C:minor").s("gm_acoustic_grand_piano").velocity(0.7)
```

Or from the command line: `python -m pytidal song.py --soundfont FluidR3_GM.sf2` (also `--soundfont-mono`),
or set the environment variable `PYTIDAL_SOUNDFONT=path` once.

- **Names:** all 128 General MIDI instruments, `gm_acoustic_grand_piano` ... `gm_gunshot`. Short forms work
  too: `gm_piano`, `gm_epiano1`, `gm_strings`, `gm_organ`, `gm_guitar`, `gm_bass`, `gm_flute`...
  A name the font lacks falls back to the synth, so songs never go silent.
- **What still works:** `gain`, `pan`, `legato`, `velocity`, `cutoff`, `hcutoff` and every effect. The font's own
  envelope is used until you set `attack`/`decay`/`sustain`/`release`.
- **Stereo:** stereo-sampled instruments keep their image; `pan` acts as a balance. `soundfont(path, stereo=False)`
  mixes to mono.
- **Loudness** is balanced once per instrument so your `gain` values mean about the same as with the synth
  (`soundfont(path, normalize=False)` turns that off).
- **Inspect a font:** `python -m pytidal.sf2 FluidR3_GM.sf2 violin` lists matching instruments.

### Drum kits

General MIDI keeps drums in a separate bank, one drum per key. `kit(...)` makes the six core drum names play
from a kit instead of the synth:

```python
# no-run
soundfont("/usr/share/sounds/sf2/FluidR3_GM.sf2")
s("bd ~ sn hh*4").kit("808")
s("bd(3,8) hh*8 ~ sn").kit("jazz")
s("lt mt ht cr")                      # extra drum names: toms, crash. No kit() needed, they use the font
s("gm_drums").note(40)                # any General MIDI percussion key (35..81)
```

Kits: `standard`, `room`, `power`, `electronic`, `808`, `jazz`, `brush`, `orchestra`, `sfx` (or a program number).
If the font lacks a kit it falls back to the standard kit; if the kit lacks a drum, the six core names fall
back to the built-in one. Extra names: `lt mt ht` toms, `cr` crash, `rd` ride, `cb` cowbell, `ph` pedal hat,
`tamb`, `shaker`, `clave`. Without `kit(...)`, `bd` stays the synth kick. Hi-hats choke: a closed hat cuts
off an open hat still ringing (per track). `examples/drum_kits.py` plays one beat on every kit.

### Any preset by number: `program` and `bank`

```python
# no-run
note("c3 e3 g3").program(40)               # preset 40 of bank 0, whatever the sound name is
note("c3 e3 g3").program(8).bank(1)        # bank 1, program 8: the variations some fonts carry
note("c3 e3").program("<0 4 11>")          # patterns work
```

Use `python -m pytidal.sf2 FILE` to list a font's presets with their bank and program numbers. A preset the
font does not have falls back to the sound named by `s`, so songs never go silent. Drum names ignore `program`
(use `kit`).

### What the font's own sound design does

The player reads the generators of a SoundFont that shape a note over time, so the instruments sound as their
authors made them: the **vibrato and modulation LFOs** (pitch wobble on strings, tremolo), the **modulation
envelope** (pitch and filter moving as the note starts), and the **filter resonance** (the bite of synth
pads and basses). FluidR3 GM uses these in 63 of its 128 instruments. The **loudness** is balanced on the
key you play, not just on middle C, because some instruments (harp, contrabass, pan flute) differ by up to
20 dB across their range; `soundfont(path, normalize="instrument")` goes back to one measurement per
instrument and `normalize=False` leaves the font's own levels.

### Compressed fonts (`.sf3`)

A `.sf3` file is a SoundFont whose samples are stored as small Ogg Vorbis files, so it is a fraction of the
size (MuseScore's General font, for example). It loads like any other font (`soundfont("MuseScore_General.sf3")`),
needs `pip install soundfile` to decode, and each sample is decoded the first time a note uses it.

Not supported yet: the SoundFont *modulator* table (mod-wheel and controller routings; the fixed LFO and
envelope generators above are supported) and the kit's own reverb.

---

## 11. Exporting

### Render a file

No sound device is needed:

```bash
python -m pytidal song.py --render song.wav --cycles 32
python -m pytidal song.py --render song.ogg --cycles 32 --quality 8
```

`--cycles` is how many cycles to render (default 8). The file type comes from the name: `wav`, `ogg`, `flac`
or `mp3`. ogg, flac and mp3 need `pip install soundfile` (or `ffmpeg` on your PATH). Renders are
bit-identical every time (the noise is seeded by note and time), so a re-export only changes what you changed.

| flag | what it does |
|---|---|
| `--cycles N` | length to render |
| `--render FILE` | write the full mix |
| `--stems DIR` | one file per track (`d1.wav`, `d2.wav`...) |
| `--format wav\|ogg\|flac\|mp3` | file type for stems |
| `--quality 0..10` | ogg/mp3 quality (default 6) |
| `--float` | 32-bit float WAV (no clipping); 24-bit FLAC |
| `--samplerate HZ` | e.g. `48000`; generated at that rate, not converted afterwards |
| `--loop` | render a seamless loop (see below) |
| `--check-loop` | with `--loop`: report clicks or level jumps at the seam |
| `--no-loop-tags` | leave loop points out of the files |
| `--mute d3,d4` / `--solo d1` | leave tracks out of the render |
| `--section NAME` | render one named section of the song |
| `--soundfont FILE` / `--soundfont-mono` | use a soundfont (`.sf2` or `.sf3`) |
| `--samples DIR` | a folder of your own sounds (can be given more than once) |
| `--midi OUT.mid` | write the song as a MIDI file (part 12) |
| `--piano-roll OUT.png\|.txt` | draw the notes (part 13) |
| `--waveform OUT.png` / `--spectrogram OUT.png` | draw the rendered mix (part 13) |
| `--cps X` | starting tempo (a `setcps` in the file wins) |

### Seamless loops for games

A loop must end exactly where it starts, with reverb tails and held notes carrying over the seam.

```bash
python -m pytidal song.py --render loop.ogg --cycles 32 --loop --check-loop
```

`--loop` renders exactly `--cycles` cycles; the tails from the end wrap round over the start, as they would
when the file repeats. Set `--cycles` to the length of one pass of your song (for `arrange`, the total of its
sections). With `--loop`, wav files get a standard `smpl` loop chunk and ogg/flac files get `LOOPSTART=0` and
`LOOPLENGTH=<samples>` tags (engines differ in what they read; Godot reads the WAV `smpl` chunk, and for OGG you
switch looping on in the import settings). **Use ogg for game loops:** it is sample-accurate, so the loop
comes back with exactly the number of samples you asked for.

`--check-loop` prints, per file, either `seam ok` or `seam problem` with the reason: a **click** (the step from
the last sample to the first is much larger than the steps around it) or a **level jump** (more than 6 dB
between the last and first 50 ms). To fix them:

- A level jump: fade the music so both ends match, e.g. `pattern.crossfade_loop(length, fade)`, or make sure
  the ending section is as loud as the opening.
- A click: let notes finish naturally (a `release` long enough), or crossfade the seam.

### Stems for adaptive music

```bash
python -m pytidal song.py --stems stems --cycles 32 --loop --format ogg
python -m pytidal song.py --render mix.ogg --stems stems --cycles 32 --loop
```

Each `dN(...)` becomes its own file, with its own reverb and echo, and sidechain ducking from other tracks
still shapes it, so the stems add up to the full mix. A game can then fade layers in and out: add the drums when
combat starts, strip them in a quiet scene. Stems are not limited, so use `--float` (or ogg/flac with
reasonable gains) to avoid clipping: the command warns when a 16-bit stem clips.

### Rendering one section

```bash
python -m pytidal song.py --stems stems --section chorus --loop --format ogg
```

Needs sections named in `arrange`. Use it to export each part of a song as its own loop.

Any other stretch, named or not, is `--from` and `--to` (in cycles; the browser's Export tab has the same as "the looped
stretch"):

```bash
python -m pytidal song.py --render bars.wav --from 8 --to 12.5 --loop
python -m pytidal song.py --render tail.wav --from 16 --cycles 4      # from cycle 16, four cycles long
```

`--to` must come after `--from`, and `--section` cannot be combined with them.

### Fading and crossfading in the pattern

If a loop has no natural ending, build the fix into the music (part 6):

```python
# no-run
song = arrange((16, verse), (16, chorus))
d1(song.crossfade_loop(32, 4))        # a loop in which the last 4 bars melt into the first 4
d1(song.fade_out(4, end=32))          # or: a one-shot version that fades away at the end
```

Render with `--cycles 32 --loop`.

Every track is crossfaded on its own, so each stem can have a different seam: a short one for the drums, a long
one for the pad.

```python
drums = s("bd*4").gain(0.8)
pad = note("<c3,e3,g3 f3,a3,c4>").s("saw").cutoff(900).release(1)
d1(drums.crossfade_loop(16, 1, curve="linear"))
d2(pad.crossfade_loop(16, 4))
```

---

## 12. MIDI

pytidal can write a song as a Standard MIDI File, play live into a MIDI synth, and record a keyboard into a
pattern. It needs no package for files; live output uses the Windows MIDI API on Windows and the optional
`mido` package (`pip install mido python-rtmidi`) elsewhere.

### A MIDI file

```bash
python -m pytidal song.py --midi song.mid --cycles 32
```

```python
from pytidal import note, s, stack
from pytidal.midi import write_midi

tracks = {"drums": s("bd sn bd sn"), "lead": note("c4 e4 g4 e4").s("gm_flute").velocity(0.9)}
count = write_midi("song.mid", tracks, cycles=8, cps=0.5)       # returns the number of notes written
```

Open it in any DAW, notation program or hardware sequencer. What it contains:

| in pytidal | in the file |
|---|---|
| each track `d1`, `d2`, ... | its own MIDI track, named after it, plus a tempo track |
| `cps` | the tempo: a cycle is one 4/4 bar, `bpm = cps * 240` (480 ticks per quarter note) |
| `note` / `n` / `freq` | the key, rounded to the nearest semitone |
| drums: `bd sn hh oh cp rim lt mt ht cr rd cb ph tamb shaker clave`, `gm_drums` | channel 10, with the General MIDI percussion key (`bd` = 36, `sn` = 38, ...) |
| `gm_*` sound names | a program change to that General MIDI instrument, on a channel of its own |
| `program(n)` | overrides the program |
| `saw` `square` `sine` `tri` `noise` | a similar synth program (81, 80, 80, 73, 122) |
| `velocity` times `gain` | the note velocity (gain acts as a square, like in a soundfont voice) |
| `pan` | controller 10 |
| `legato` | scales the note length |

Effects (reverb, filters, vowel...) belong to pytidal's own synth and are not written; set them on the
receiving instrument instead.

### Reading a MIDI file

```python
# no-run
song = load_midi("song.mid")           # a path, or the bytes of a file
setcps(song.cps)                       # the file's tempo
d1(song["lead"].rev())                 # each track (and channel) is a pattern: bend it like any other
d2(song["drums"])                      # channel 10 comes back as bd, sn, hh, ...
print(song)                            # MidiSong(lead, drums; 16 cycles at 0.5167 cps)
```

Every (track, channel) pair becomes a pattern with `note`, `velocity` and a `gm_*` sound taken from the file's program
changes; drums become drum names (or `gm_drums` with the key for the ones pytidal has no name for). Times are exact
cycles (a cycle is a 4/4 bar), so the patterns line up with the original. A file that has several channels in one
track gives `trackname_ch1`, `trackname_ch2`. `load_midi(source, loop=False)` plays the file once instead of repeating
it every `length` bars, and `grid=1/16` snaps the timing. Format 0 and 1 files with any ticks-per-quarter are read;
SMPTE-timed files are refused. The reverse is `write_midi`; a file written by pytidal reads back to the same notes.

### Live MIDI output

```bash
python -m pytidal song.py --watch --sink midi                      # the first MIDI output
python -m pytidal song.py --watch --sink midi --midi-port "loopMIDI"   # one picked by (part of) its name
```

On Windows this uses the built-in multimedia API, so "Microsoft GS Wavetable Synth" works with nothing
installed, and virtual cables such as loopMIDI reach other programs. Drums go to channel 10, instruments get a
program change when they first play. `hush()` sends all-notes-off on every channel.

**MIDI clock.** Add `--midi-clock` and pytidal also sends the clock (24 pulses per beat, so 96 per cycle) with Start, Stop and
Song Position messages, so a drum machine or another program follows the tempo. Pausing sends Stop; resuming or jumping
sends the new position and Continue. The pulses follow the song, so tempo changes carry over.

```bash
python -m pytidal song.py --watch --sink midi --midi-clock
```

```python
# no-run
from pytidal.midi import output_names
print(output_names())                    # the MIDI outputs this computer offers
```

### NRPN messages

`nrpn("number:value")` sends a MIDI NRPN message (a 14-bit parameter, each part 0 to 16383) to the MIDI output and the MIDI
file. On its own it makes no sound and does not show in the piano roll; with a note it goes out just before the note.

```python
d1(nrpn("<10:64 10:100>"))                         # one message per cycle, alone
d2(note("c3 e3").s("gm_flute").nrpn("5:20"))       # with notes
```

### Playing in time with Ableton Link

[Ableton Link](https://www.ableton.com/en/link/) keeps programs on the same network (Ableton Live, Traktor, Max, other
pytidal sessions, many phone apps) at one tempo and on one beat grid, with nobody in charge. Install the wrapper once, then
add `--link`:

```bash
pip install LinkPython-extern
python -m pytidal song.py --watch --link
```

pytidal joins the session: the song waits for the next bar of the shared grid and starts there, its tempo follows the
shared tempo, and a tempo you set here (`cps(0.6)`, the tempo box, Tap) is shared with everyone else. One cycle is one bar
of 4 beats. The clock is pulled gently back in line if it drifts, never with a jump. Pressing Play after a pause also waits
for the next bar.

Start and stop are not shared (Link's optional start/stop sync), so each program starts on a bar of its own accord.

### Following another device's clock

`--midi-clock-in` makes pytidal follow the tempo and the Start / Stop buttons of other gear (a drum machine, a DAW, a
hardware sequencer), the opposite of `--midi-clock`:

```bash
python -m pytidal song.py --watch --midi-clock-in "My Drum Machine"
```

The tempo is averaged over one beat of clock pulses (24 per beat, 96 per cycle). **Start** rewinds the song and plays,
**Stop** pauses it and **Continue** resumes. Only the tempo and the transport follow; the beat itself is not phase-locked,
so start the other device on the song's first beat. Tempo changes you make by hand are overwritten while the clock runs.

### Knobs and sliders: `cc`

`cc(number)` is a MIDI knob or slider as a continuous pattern from 0 to 1, so a controller can play your sounds while the
music runs. Start pytidal with `--midi-in` (add part of the device's name to pick one; the first is used otherwise), put
the song file first, and turn a knob:

```bash
python -m pytidal song.py --watch --midi-in "nanoKONTROL"
```

```python
d1(s("hh*8").lpf(cc(74).range(300, 6000)).gain(cc(7)))     # knob 74 is the filter, slider 7 the volume
d2(note("c3 e3 g3").s("saw").lpf(cc(1, channel=0).range(200, 3000)))   # only from MIDI channel 1
```

The value is read each time the music asks for it, a little ahead of the sound, and is 0 until the knob has moved. In the
guide's examples (and tests) `pytidal.midi.set_cc(74, 100)` stands in for a turned knob.

### Recording a keyboard

```python
# no-run
from pytidal.midi import record_notes, notes_to_pattern

played = record_notes(seconds=8)                       # play something on the keyboard (needs mido)
d1(notes_to_pattern(played, cycles=4, cps=0.5, grid=1/16).s("gm_piano"))
```

`notes_to_pattern(notes, cycles, cps, grid)` turns `[(start seconds, length seconds, key, velocity)]` into a
pattern that repeats every `cycles` cycles. `grid=1/16` snaps starts and ends to sixteenth notes of a bar. The
result is an ordinary pattern, so everything in part 6 applies to what you played:

```python
from pytidal.midi import notes_to_pattern

phrase = notes_to_pattern([(0.0, 0.4, 60, 100), (0.5, 0.4, 64, 90), (1.0, 0.8, 67, 110)], cycles=1, cps=0.5)
phrase.s("gm_piano").rev().off(0.25, lambda p: p.add(note(12)))
```

**Into the code, from the browser.** The **Rec** button at the top of the browser view does this for you: put the cursor
where the phrase should go, press **Rec**, and play for the number of cycles set in the small menu next to it, the **▾** button (two by default, at the
song's tempo). Four clicks count you in first (untick **count in** in that menu to start at once), and its **snap** list says how
finely the notes are snapped: 1/8, 1/16 (the default) or 1/32 of a cycle. If there is no `mido` package or no keyboard the
button says so straight away, before the count-in. The notes are written at the cursor as a line of code you can read and change, for example

```python
# no-run
note("c3@2 ~@2 e3@2 ~@2 [g3,c4]@4 ~@4").slow(2)
```

The notes are snapped to the grid you chose (sixteenths by default). A note lasts until it ends or the next one starts (`@2` is a step twice as
long), a gap is a rest `~`, notes that start together are a chord in brackets, and several cycles are fitted with `.slow(n)`.
In Python the same conversion is `pytidal.midi.notes_to_mini(played, cycles, cps, steps=16)`. Recording needs the `mido`
package (`pip install mido python-rtmidi`) and a keyboard; without them the button says so and nothing is written.

---

## 13. Seeing the music

Three pictures help you check what you wrote, and they need no extra package.

```bash
python -m pytidal song.py --cycles 16 --piano-roll roll.png --waveform wave.png --spectrogram spec.png
python -m pytidal song.py --cycles 4 --piano-roll roll.txt          # text, readable in the terminal
```

- **Piano roll** (`--piano-roll`): time to the right, pitch up, one colour per track (d1 blue, d2 orange, ...),
  drums in their own band at the bottom, a bar line at every cycle. Use it to spot a clash between tracks or a
  bar that is empty. `roll.txt` writes the same thing as text.
- **Waveform** (`--waveform`): the outline of the rendered mix. Clipped stretches are painted red.
- **Spectrogram** (`--spectrogram`): which frequencies are present when, on a logarithmic axis with low sounds at
  the bottom and brighter meaning louder. A bass that is too loud shows as a bright band along the bottom; a
  pad that sweeps shows as a moving line.

From Python:

```python
from pytidal import note, s
from pytidal.audio import render
from pytidal.viz import piano_roll_text, piano_roll_image, waveform_image, spectrogram_image, write_png

tracks = {"keys": note("c3 e3 g3 c4").s("gm_piano"), "drums": s("bd*2 sn")}
print(piano_roll_text(tracks, cycles=2))             # a text piano roll
write_png("roll.png", piano_roll_image(tracks, cycles=4))
audio = render(s("bd sn hh*4"), cycles=2, cps=0.5)
write_png("wave.png", waveform_image(audio))
write_png("spec.png", spectrogram_image(audio, 44100))
```

The text piano roll marks each note with its track number (1 for `d1`) and holds it with `-`; `+` marks two
notes in the same place:

```
       |...............|...............
    c4             1---            1---
    g3         1---            1---
    e3     1---            1---
    c3 1---            1---
    sn         2-------        2-------
    bd 2---2---        2---2---
```

These are pictures of a render. For the live view, with a scrolling piano roll, a scope and a spectrum, see part 14.

---

## 14. The browser view: editor, piano roll and player

```bash
python -m pytidal song.py --gui                 # plays through your sound device and opens the browser
python -m pytidal song.py --gui --no-browser    # just print the link
python -m pytidal --gui                         # no file: start with a small starter song
python -m pytidal song.py --gui --play          # start playing at once
```

The song is loaded and **waits at the start**: press play (or `Space`) when you want to hear it. Running code from
the page (`Ctrl+Enter`, Run all) starts the music if it is waiting. The **New** button asks for a name and starts a new song
from a small starter (it never overwrites a song). Closing the browser window does not stop the program, so the music
pauses 5 seconds after the last window goes away (add `--keep-playing` to let it play on). The **Open** button lists the `.py` files in the
song's folder (and the folders directly below it) and loads the one you click: the old song is silenced, the new one
is run and waits, paused, at the start. **Browse this computer...** loads any `.py` file from anywhere into the
editor; Run all plays it, and Save writes it as a new file next to the other songs (it never overwrites an existing
file).

pytidal prints a link such as `http://127.0.0.1:8765/?t=...` and opens it. The page has four parts:

- **A code editor** with syntax highlighting, completion, live checking and help, described below.
- **A piano roll** that scrolls with the song: one colour per track, drums and unpitched sounds in rows at the bottom,
  section names along the top, a white playhead. Muted tracks are dimmed.
- **A player**: stop, play/pause, previous and next section, a timeline with the sections above a ruler (a number at every cycle, ticks at the halves) and a pin you
  can drag, the time, the section and bar, and the tempo box.
- **A mixer strip**: for every track a mute (M) and solo (S) button, a **volume fader** and a **level meter**; plus a
  master volume next to the tempo, a scope and a spectrum of the output.

### The editor

| keys | what they do |
|---|---|
| `Ctrl+Enter` | run the **block** under the cursor (a block is the lines around it up to the blank lines), or the selection |
| `Ctrl+Shift+Enter` | run the whole file |
| `Ctrl+.` | hush: silence everything at once; press again and it all comes back (nothing is cleared, the song keeps running, unheard). The code's `hush()` is the one that removes the tracks |
| `Space` | play / pause, when the cursor is not in the editor (`Esc` leaves the editor; clicking the roll does too) |
| `Ctrl+Shift+Space` | play / pause from inside the editor |
| `Ctrl+Space` | show completions (they also appear as you type) |
| `F1` | help for the word under the cursor (it also follows you into a call) |
| `Ctrl+/` | comment or uncomment the lines |
| `Tab` / `Shift+Tab` | indent / unindent |
| `Ctrl+S` | save to the song file (and run it, with "run on save" ticked) |

- **Completion** knows the whole library. After a dot it offers pattern methods; elsewhere the names, your own
  variables and, inside a call, the parameter names (`curve=`). Inside a string it knows what belongs there: the
  sounds in `s("...")` (including your registered samples), note names in `note("...")`, scales after
  `scale("C:`, arp modes, kits, vowels and fade curves. Arrow keys choose, Enter or Tab accepts.
- **Live checking** runs as you type, from the same linter as `pytidal.lint`: a wavy underline on the exact spot, a
  marker in the gutter, the message at the bottom and in the Problems tab. It finds syntax errors, broken
  mini-notation (`s("bd*2 [sn")`), unknown sounds with a suggestion (`bdd` → `bd`), misspelt methods
  (`.fats` → `fast`), the wrong number of arguments, undefined names, names that hide the library's own (`s = 3`),
  and notes about common slips (a bare `n("0 2 4")` is MIDI notes 0, 2, 4). It never runs your code to do this.
- **Help**: the Help tab shows the signature and description of the thing under the cursor, with the current
  argument highlighted while you type a call, or search all commands and controls by name or by what they do.
  The descriptions come from this guide. The Guide tab is this document with a search box, and the Examples tab
  loads the example songs.
- **A preview of the string under the cursor.** Put the cursor inside a pattern string such as `s("bd*2 [~ sn]")` and a strip
  appears under the editor showing what that string plays: one box per event, chords stacked, and four cycles instead of one
  when the string uses `<a b>` or `/`. If the notation is wrong it shows the parser's message, so a mistake is seen as you type
  it and not when you run. The string is only parsed, never run, so this is safe while you are still typing.
- **Errors when you run** appear in the Console and as a red marker on the line that failed.
- **What is playing is lit in the code.** While the song plays, the characters that make the notes sounding right now
  are highlighted in yellow: in `s("bd sn hh")` the `bd` lights up when the kick plays, then `sn`, and so on, and
  so do the strings that shape them (a `gain("1 .5")` lights its `1` or `.5`). It follows the notes through
  `fast`, `every`, `off`, `stack`, `arrange` and the rest, because each note remembers where it came from. The
  name of the section that is playing (`"verse"`) is shaded blue wherever it appears. The highlight stays on the
  right characters while you edit, and disappears when you pause. It works for code run from the page (the song
  file is run that way when the page opens), for strings written directly in the call; a string with an escape
  (`	`), a multi-line string, or a variable holding a string is not traced, and notes made by signals such as
  `irand(8).segment(4)` have no text to light.

### Playing, pausing and jumping

The player controls the same clock the music runs on: **pause** holds the song where it is (everything goes quiet at
once, reverb and echo tails included, with a 30 ms fade so it does not click) and **play** continues from that exact cycle, **stop** goes back to the start, and
the **pin on the timeline can be dragged** to scrub through the song (it jumps when you let go), clicking the bar or the piano roll jumps there too. It also works while paused, so you can park the song on the
chorus, edit, and press play. For code, the same moves exist on the scheduler: `scheduler.pause()`, `.resume()`,
`.seek(cycle)`, `.rewind()`.

### Tempo and tapping

Type a tempo in the box next to the clock (in cycles per second; the box beside it shows beats per minute), or press **Tap**
on the beat: a few taps on the quarter notes set the tempo from the average gap (a pause of two seconds starts a new run).
A whole run of taps is one undo step.

### Looping a stretch

Hold `Shift` and drag along the timeline to pick a stretch (it snaps to sixteenths of a cycle): it is shaded on the
timeline and on the piano roll and repeats until you `Shift`+click the timeline, or jump somewhere outside it. This works
for any part of the song, named or not, which makes it a good way to work on one bar while the rest waits. A held song
waits at the start of the loop. From code the same thing is `scheduler.loop_region(start, end)` and `unloop()`; for a named
section `loop("chorus")` does it.

### Volume and the level of every track

- The **master volume** (the slider at the top) and a **fader on every track** scale what you hear, from 0 to 150 %.
  Double-click a fader to return it to 100 %. Changes are smooth (no clicks).
- Next to each fader a **bar shows how loud that track is right now** (green, yellow near the top, red when it
  clips) and its percentage; the master has its own meter. Click a track's name chip to make it the **armed** track
  (click again to release): double-clicking an empty place on the roll puts the new note there.
- This is for listening. The faders do **not** change your code and are ignored by the export, which renders the
  song as written. Put the level you want in the code with `.gain(...)` and it is heard and exported.
- The master volume, the faders and which tracks are **muted or soloed** are remembered for each song in a small
  `song.mix.json` next to the song file, and come back when you start pytidal with it or open it from the **Open** list.
  When everything is back to the defaults the file is removed again.

### Editing on the piano roll

Click a note: its characters light up in purple in the code (the pitch, and the sound it plays). Then:

| on the roll | what happens in the code |
|---|---|
| drag the note **up or down** | the pitch changes: `note("c3 e3 ~ g3")` becomes `note("c3 f3 ~ g3")`; with `n(...).scale(...)` it moves by scale degrees |
| drag it **left or right** | it swaps places with the step next to it (plain sequences like `"c3 e3 ~ g3"` only) |
| drag its **top edge** up or down | its volume: the number in its `gain(...)` is rewritten (`.gain(0.8)` becomes `.gain(0.57)`, or one step of `.gain("1 .5")`). The cursor turns into two arrows on the edge, and the new value shows above the note while you drag. With several notes selected the same drag changes all their volumes by the same amount. A note whose `gain` is not written as a plain number (a variable, a `.mul`) says so; add `.gain(1)` first |
| `Shift`+click more notes | **select several**: they are all outlined and their code is lit. Drag any one of them up or down to move them all, or press `Delete`; `Esc` unselects. Moving steps and adding notes work on one note at a time |
| `Delete` or `Backspace` | the note becomes a rest: `~` |
| double-click an **empty step** | a note is written into that `~` (the row you click decides the pitch, or the drum name on drum rows) |
| `Esc` | unselect |

**You hear what you edit.** Selecting a note plays it once, dragging it up or down plays each row it passes, and dragging its top edge plays it at
each tenth of volume, so a melody and its dynamics can be shaped by ear; the notes are played outside the song, so nothing is added to it. The **hear** button above the
roll switches this off (it is remembered by the browser).

Every edit is real text in the editor, so `Ctrl+Z` undoes it, and the block is run again at once. Edits only touch
the characters that change. When a note cannot be edited the roll says why and leaves the code alone: the rhythm
comes from a variable or a signal (`irand(8).segment(4)`), the sequence uses brackets, `*`, `/` or `< >` (pitch and
delete still work there, moving steps does not), the pattern is changed by `every`, `rev` or `off` so its steps cannot
be told apart, or the step is taken. Playback is not interrupted by the edit; follow can be turned off to keep the
view still while you work.

### Undo and redo

In the editor, `Ctrl+Z` and `Ctrl+Y` undo and redo text, including the edits made from the piano roll. Everywhere else on the
page they undo and redo the other things you do with the mouse: moving the master volume or a fader (a whole drag is one
step), double-clicking a fader back to 100 %, mute and solo, and changing the tempo (typed, or tapped), and setting or stopping a loop on the timeline. Each step is
named in the Console ("undone: volume of d1 100% to 40%"). The history is kept while the page is open; reloading starts it
afresh.

### Exporting from the page

The **Export** tab does everything the command line renders, with the same code behind it: the whole song, one
section, **the stretch you are looping** (Shift+drag on the timeline), or a number of cycles; the **mix**, **one file per track** (stems), a **MIDI** file, a **piano roll**
picture, a **waveform** and a **spectrogram**; wav, flac, ogg or mp3 where the machine can write them; sample rate,
32-bit float, a **seamless loop** (with the check for clicks at the seam and the loop points written into the files),
and which tracks to include. The render runs in the background with a progress bar and a log, and each finished file
has a download link. Files are written into an `exports/<name>/` folder next to the song; an export with the same
name replaces the earlier one. The command line gives the same files: `python -m pytidal song.py --render out.wav`
and its companions (see part 11).

### Safety

The page talks to a small server inside pytidal. It listens only on `127.0.0.1`, refuses requests whose host name is
not local, and needs the secret token in the link for everything, because the editor can run Python on your
computer. Keep the link to yourself, and close pytidal (Ctrl+C) when you are done.

### From Python

```python
# no-run
from pytidal.web import Gui

gui = Gui(scheduler, namespace, path="song.py", port=8765)      # the Scheduler and the names your code runs in
print(gui.start())                                              # the link; gui.stop() closes it
```

---

## 15. Using it as a Python library

You can use pytidal without the command line:

```python
from pytidal import s, note, stack
from pytidal.audio import render, write_audio, write_wav, iter_tracks
from pytidal.loopcheck import check_loop

song = stack(s("bd*2 sn").gain(0.8), note("c3 e3 g3").s("tri").gain(0.4))
audio = render(song, cycles=4, cps=0.5)            # float32 array, shape (frames, 2)
write_wav("preview.wav", audio)                    # 16-bit WAV; bits=32 for float
write_audio("preview.flac", audio, 44100)          # any of wav, ogg, flac, mp3

loop = render(song, cycles=4, cps=0.5, loop=True)  # exactly 4 cycles, tails wrapped over the start
print(check_loop(loop, 44100).describe())          # "seam ok (...)" or "seam problem: ..."

for name, wav in iter_tracks({"drums": s("bd sn"), "keys": note("c3 e3")}, cycles=4, cps=0.5, loop=True):
    print(name, wav.shape)                         # one stem at a time
```

The main functions:

| function | what it does |
|---|---|
| `render(pattern, cycles, cps, sr=44100, begin=0, tail=None, loop=False, limit=True)` | pattern to a stereo array. `tail` seconds of silence at the end (default: enough for the longest reverb/echo) |
| `render_tracks(dict, ...)` / `iter_tracks(dict, ...)` | one array per track (all at once / one at a time) |
| `write_wav(path, audio, sr=44100, bits=16)` | write a WAV |
| `write_audio(path, audio, sr, bits=16, quality=6, loop=None)` | write wav/ogg/flac/mp3; `loop=(start, length)` writes loop points |
| `play(pattern, cycles, cps)` | render and play with the OS player |
| `check_loop(audio, sr)` | measure a loop's seam: `.ok`, `.click`, `.level_jump`, `.describe()` |
| `soundfont(path, normalize=True, stereo=True)` | load a `.sf2` or `.sf3` soundfont (`None` unloads) |
| `samples(folder)` | register your own sounds, or download a pack with `"github:user/repo"` (`None` forgets them) |
| `load_midi(path_or_bytes, loop=True, grid=None)` | a MIDI file as patterns: `.tracks`, `.cps`, `.length` |
| `write_midi(path, tracks, cycles, cps)` | write a MIDI file; returns the note count (`pytidal.midi`) |
| `notes_to_pattern(notes, cycles, cps, grid)` | played notes to a pattern (`pytidal.midi`) |
| `piano_roll_text` / `piano_roll_image` / `waveform_image` / `spectrogram_image` / `write_png` | pictures (`pytidal.viz`) |

Live playback from Python:

```python
# no-run
from pytidal import Scheduler, s
from pytidal.audio import LiveAudioSink

sched = Scheduler(LiveAudioSink(), cps=0.5)
sched.start()
sched.set("d1", s("bd sn").gain(0.8))
# ... later: sched.hush(); sched.stop()
```

---

## 16. SuperDirt output

pytidal can drive SuperDirt (the sound engine of TidalCycles) with `--sink osc`. It sends `/dirt/play` to
`127.0.0.1:57120`. Start SuperDirt first, then:

```bash
python -m pytidal song.py --sink osc --watch
```

With SuperDirt you get its samples (`s("bd:3")` picks sample number 3 of the folder `bd`) and the controls
the built-in synth ignores: `unit`, `squiz`, `detune`, `resonance`,
`orbit`, `channel`. This path is tested against a local UDP socket, not a running SuperDirt.

---

## 17. Coming from Strudel or TidalCycles

| Strudel / Tidal | pytidal |
|---|---|
| `s("bd sn").fast(2)` | identical |
| `.every(4, x => x.rev())` | `.every(4, lambda p: p.rev())` |
| `note("c3 e3").s("sawtooth")` | identical (`s("saw")` also works) |
| `.degradeBy(0.3)` | `.degradeBy(0.3)` or `.degrade_by(0.3)` |
| `$` and `#` in Tidal: `d1 $ s "bd" # gain 0.8` | `d1(s("bd").gain(0.8))`: chain methods |
| `#`, `\|+\|`, `\|+`, `\|<` operators | `a >> b` is `#`, `a << b` is `\|<`, and `a.op("\|+\|", b)` writes any of them as a string (see part 6) |
| `stack(a, b)` / `cat(a, b)` | identical |
| `arrange([4, a], [8, b])` | `arrange((4, a), (8, b))` |
| `.room(.3).size(4)` | `.room(0.3).size(0.4)`: size here is 0..1 |
| `.lpf(800)` | `.lpf(800)` or `.cutoff(800)` |
| `.pianoroll()`, `.scope()` | not available |
| `samples(...)` and sample banks | your own folders, or a pack downloaded with `samples("github:user/repo")`; none is bundled |

Strudel's `rand` algorithm is followed but not compared value-by-value with Strudel's output, so random
patterns will not match theirs exactly.

---

## 18. Troubleshooting

**First, run the doctor.** `python -m pytidal --doctor` looks at your machine and says, line by line, what is installed and
what is not (the audio output, `sounddevice`/`pacat`, `soundfile`/`ffmpeg`, `mido` and your MIDI keyboard, the soundfont, your
sample folders, the port of the browser view), with the command that fixes each missing piece, and then what you can do now: play
live, write ogg/flac/mp3 files, record a keyboard. It only looks; it installs and changes nothing. A `warn` is something optional
or worth knowing, `MISSING` is something pytidal needs. In the browser view the same report is the **Setup** tab, with one more
line: what this session plays through. If you started it with `--sink print` the notes are only printed, and the Console says
so as soon as the page opens.

**I hear nothing with `--sink audio`.** Install `sounddevice` (`pip install sounddevice`). In WSL2 it falls back
to PulseAudio through `pacat` (`sudo apt install pulseaudio-utils`). With `--sink print` you should at least
see events. To rule out the sink, render a file with `--render`.

**`PortAudio library not found` in WSL.** WSL has no PortAudio device; use `--sink pulse` or `--sink audio`
(it falls back by itself).

**`n("0 2 4")` is silent or a rumble.** Bare `n` numbers are MIDI notes 0, 2, 4. Add `.scale("C:minor")` or use
`note(...)`.

**My `d1` line change does not play.** In `--watch` mode, save the file. In the REPL, change takes effect on the
next cycle. If a track seems stuck, `hush()` and re-run, or `d1(silence)`.

**`goto("chorus")` says no such section.** Name the sections with `arrange(("chorus", 8, p), ...)` and pass that
result straight to `dN`. Chaining a method after `arrange(...)` drops the names. Check with `sections()`.

**The rendered file is quiet.** A render that would pass -1 dBFS is turned down as a whole, so one very loud
moment lowers all of it. Lower the `gain` of the loudest
tracks for headroom. For stems, use `--float`.

**A 16-bit stem warns "CLIPPED".** A single stem exceeded 1.0. Use `--float`, ogg or flac, or lower the gains.

**ogg/flac/mp3 export says it needs soundfile.** `pip install soundfile` in the same Python you run pytidal
with, or put `ffmpeg` on your PATH.

**`--check-loop` says "level jump".** The end of the loop is louder or quieter than the start. Fade, or use
`crossfade_loop`; see part 11.

**A soundfont instrument is quiet or silent.** Check the name: `python -m pytidal.sf2 FILE name`. Notes far
outside an instrument's range are silent, and a missing name falls back to the synth.

**My sample is not found.** `sample_names()` lists what is registered. A subfolder must contain audio files
(`.wav .flac .ogg .aif .aiff .mp3 .opus`); names are lower-cased; `s("kick:1")` picks the second file in alphabetical order.

**Sample files other than WAV fail.** Reading flac, ogg and mp3 needs `pip install soundfile`.

**The browser page says "missing or wrong token".** Open the exact link pytidal printed; the token changes every
time pytidal starts.

**The browser view shows no sound levels.** Levels, scope and spectrum come from the audio sinks (`--sink audio` or
`pulse`); with `--sink print` the piano roll and player still work.

**"could not open a port".** Something else uses ports 8765 and up; pass `--port 9000` (or any free port).

**A short sound loses its echo.** (Fixed: an old version switched the echo or reverb off one block after a short
sound ended, before the first echo had come out.) Update to the current version.

**The compressor does nothing.** Put it on the track's pattern (`d1(p.compressor(-20))`), not on a different track,
and lower the threshold until the gain reduction is audible; a threshold above the track's level leaves it alone.

**Live MIDI says it needs `mido`.** On Windows the built-in MIDI API is used and nothing is needed. Elsewhere
`pip install mido python-rtmidi`. `output_names()` shows what is available.

**A `.sf3` font says it needs soundfile.** `pip install soundfile` in the same Python you run pytidal with.

**A soundfont `program(n)` does nothing.** The font may not have that preset in that bank; list them with
`python -m pytidal.sf2 FILE`. Without a loaded font, `program` has no effect on the built-in synth.

**Two notes at once sound too loud.** Layers add. Lower gains, or use a bigger `size`/`room` less often.

**Where is the full list of methods?** Parts 5 and 6 list every control and method; `docs/PROVENANCE.md` says how
each was derived.

---

Happy patterning. If you add something to the library, add its example to this guide: the guide's examples are
run by the test suite, so they stay correct.


