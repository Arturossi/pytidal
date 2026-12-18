# pytidal

TidalCycles / Strudel-style pattern live coding in pure Python (only dependency: numpy).

Design follows Strudel's core, which is itself a port of Tidal: a **pattern is a function from a
time span to events**, time is exact (`fractions.Fraction`), and everything (`fast`, `every`,
`off`, mini-notation, ...) transforms that function.

**New here? Read [docs/GUIDE.md](docs/GUIDE.md):** a complete guide to making music with pytidal, from the first
beat to exporting seamless game loops, with every command explained and every example tested.

## Try it

```powershell
cd E:\Desktop\oka\pytidal
python -m unittest discover -s tests -t .      # 944 tests (the export tests need `soundfile`, the real-soundfont ones need a font; they skip without)
python scripts/check.py                       # tests in parallel (about 35 s), pyflakes and the docs build; --serial, --fast
python -m pytidal --doctor                     # what is installed and what is missing, with the fix for each
python -m pytidal                              # REPL, prints events
python -m pytidal examples/song.py --watch     # re-runs the file every time you save it
```

Hear something with no extra install (renders to a temp WAV and plays it with the OS player: `winsound` on
Windows, `afplay` on macOS, `aplay` on Linux/WSL, which WSL often lacks; there use `--sink audio` instead):

```python
from pytidal import *
from pytidal.audio import play
play(s("bd*2 [~ bd] bd(3,8), ~ sn, hh*8").gain(0.8), cycles=4, cps=0.5)
```

## Patterns

```python
s("bd sn")                       # sound pattern, one event per step
s("bd*2 [sn cp]")                # mini-notation: * fast, / slow, [] group, ~ rest
s("bd(3,8)")                     # euclid; also bd(3,8,2) rotation
s("<bd sn cp>")                  # one per cycle
s("hh*8?")                       # random drop (deterministic per event)
s("a | b | c")                   # random choice per cycle
n("0 .. 7").scale("C:minor")     # scales
note("c3 e3 g3").s("saw").cutoff(800)

p.fast(2).every(4, lambda p: p.rev())
p.off(0.125, lambda p: p.add(note(7)))
p.sometimes(lambda p: p.fast(2))
sine.range(200, 2000).segment(8) # signals: sine saw tri square rand irand(n)
stack(p, q)   cat(p, q)   seq(p, q)   timecat((3, p), (1, q))
```

Methods are snake_case (`degrade_by`) with Strudel-style camelCase aliases (`degradeBy`).
`pattern.show()` prints the events of the first cycle.

Numbers add/sub/mul/div with structure from the left (`n("0 1") + 2`, `.add(n(2))`, `.add(x, how="both")`).

## Output

| `--sink` | what |
|---|---|
| `print` | prints events (default, good for debugging) |
| `osc` | sends `/dirt/play` bundles to SuperDirt on 127.0.0.1:57120, same as Tidal |
| `audio` | built-in numpy synth, real time (needs `pip install sounddevice`). In WSL2 with no PortAudio device it falls back to `pulse` automatically |
| `pulse` | same synth through PulseAudio's `pacat` (`sudo apt install pulseaudio-utils`); works in WSL2 via WSLg |
| `midi` | plays the notes on a MIDI output (Windows: built in; elsewhere `pip install mido python-rtmidi`); `--midi-port NAME` picks the device |

Built-in sounds: `bd sn hh oh cp rim`, `sine saw(tooth) square tri(angle) noise/white` (pitch from
`note`/`n`/`freq`), and approximations of General-MIDI instruments built with additive/FM synthesis (not
soundfont samples): `gm_celesta gm_glockenspiel gm_vibraphone gm_acoustic_bass gm_cello gm_violin gm_choir_aahs`
(other `gm_*` names fall back to a soft organ tone).

Controls: `gain` (squared curve like Strudel) `pan cutoff/lpf hcutoff/hpf attack decay sustain release legato fm fmh`,
plus sends per track: `room` (reverb amount) with `size`/`roomsize` (0..1, default 0.5; about 1.2 s / 2 s / 6 s
to fade out at 0 / 0.5 / 1), and `delay` (echo amount) with `delaytime` (seconds, default 0.25) and `delayfeedback`
(0..0.95, default 0.5). Tracks with different settings get separate reverbs/echoes (at most 8 of each kind at once).
`--render` adds enough silence at the end for the longest tail.

More effects (see `examples/effects_demo.py`):

| control | what it does |
|---|---|
| `chorus(amount)` with `chorusrate` (Hz, 0.8) and `chorusdepth` (0..1, 0.5) | thicker, wider sound (opposite wobble in each ear) |
| `phaser(rate_hz)` with `phaserdepth` (0..1, 0.75), `phasercenter` (Hz, 1000), `phasersweep` (Hz, 1500) | sweeping notches |
| `vowel("a" / "e" / "i" / "o" / "u")` | shapes the sound like a spoken vowel (patternable: `"<a o u>"`) |
| `duck(depth)` on a trigger, `ducked(amount)` on what should dip | sidechain pumping. The trigger can be silent (`.gain(0)`); `duckattack` (0.005 s) and `duckrelease` (0.25 s) shape the dip |

Envelopes and LFOs (see `examples/modulation_demo.py`):

| control | what it does |
|---|---|
| `lpenv(octaves)` with `lpattack` (0.005 s), `lpdecay` (0.2 s), `lpsustain` (0), `lprelease` (0.1 s) | filter envelope: the cutoff (`cutoff`, default 500 Hz) opens by that many octaves when the note starts and falls back. Negative values start dark and open |
| `lplfo(Hz)` with `lplfodepth` (octaves, 1) | wobbling cutoff (wobble bass) |
| `tremolo(Hz)` with `tremolodepth` (0..1, 0.5) | volume wobble |
| `vibrato(Hz)` with `vibratodepth` (cents, 30) | pitch wobble |
| `panlfo(Hz)` with `pandepth` (0..1, 0.5) | auto-pan around `pan` |
| `penv(semitones)` with `pdecay` (s, 0.12) | pitch envelope: starts that many semitones away and settles (kick "zaps") |

Every LFO starts from the same point at the beginning of each note. For a wobble that runs across notes,
drive a control with a signal instead, e.g. `.cutoff(sine.range(300, 3000).slow(4))`.

Ducking lowers the *new* sound reaching the speakers and the reverb/echo; reverb that is already ringing is not dipped.

Offline render to WAV (no sound device needed): `python -m pytidal examples/ballad.py --render out.wav --cycles 40`.

## Real instrument sounds from a soundfont (optional)

The `gm_*` sounds are synthesised approximations by default. With a General MIDI soundfont (`.sf2`) they play the
recorded instruments instead. Nothing changes unless you ask for it.

```python
soundfont("/usr/share/sounds/sf2/FluidR3_GM.sf2")      # in a song file or the REPL; soundfont(None) turns it off
note("c3 e3 g3").s("gm_violin")                       # now a real violin
n("0 2 4").scale("C:minor").s("gm_acoustic_grand_piano").velocity(.7)
```

```powershell
python -m pytidal examples/ballad.py --watch --sink audio --soundfont /usr/share/sounds/sf2/FluidR3_GM.sf2
python -m pytidal.sf2 FluidR3_GM.sf2 violin             # list the font's instruments, name and copyright
python examples/compare_soundfont.py FluidR3_GM.sf2 .   # the same phrase with and without the font, to listen
```

- **Getting FluidR3 GM** (MIT licence, 129 MB): `sudo apt install fluid-soundfont-gm` puts it at
  `/usr/share/sounds/sf2/FluidR3_GM.sf2`. Or set `PYTIDAL_SOUNDFONT=path` once instead of passing it every time.
  Keep soundfonts **out of the repository** (`soundfonts/` is in `.gitignore`) and keep each one's licence notice with
  the file. `docs/PLAN_SOUNDFONT.md` has what I found about the licences of FluidR3, MuseScore_General, GeneralUser GS
  and TimGM6mb.
- **Names:** all 128 General MIDI instruments, `gm_acoustic_grand_piano` ... `gm_gunshot` (spelling variants such
  as `gm_honky_tonk_piano` and short ones like `gm_piano`, `gm_epiano1`, `gm_strings` work too). A name the font
  lacks falls back to the built-in synthesis, so songs never go silent.
- **What still works on them:** `gain`, `pan`, `legato`, `velocity` (0..1, default 0.8), `cutoff`/`hcutoff`, and
  every effect, send, stem, loop, mute/solo and `goto`. The font's own volume envelope is used unless you set
  `attack`, `decay`, `sustain` or `release` yourself, then yours replaces it.
- **Loudness:** each instrument is balanced once to a typical level (`soundfont(path, normalize=False)` turns that off),
  so your existing `gain(...)` values mean roughly the same as with the synthesised sounds. Measured against the
  synthesised `gm_*` instruments with FluidR3 GM: celesta, glockenspiel, vibraphone and choir are within about 2 dB,
  acoustic bass about 3 dB lower, cello and violin about 5 dB lower (the synthesised strings are unusually loud).
  Sharp sounds (woodblock, kalimba) are held back so their peaks do not run away.
- **Out-of-range notes:** a note up to an octave outside what an instrument was recorded for (a contrabass above its
  top sample) plays the nearest sample stretched, instead of dropping to the synthesised sound. Further out, nothing
  plays for that instrument, as on a hardware synth, and the built-in synthesis takes over.
- **Short samples:** a one-shot sample (xylophone, woodblock) ends with the sample, whatever release the font gives it.
- **Deterministic:** a soundfont note has no randomness, so exports stay bit-identical.
- **Drum kits:** General MIDI keeps its drums in a separate bank (128), one drum per key. `kit(...)` makes the six
  built-in drum names play from a kit of the font instead of the synth:
  `s("bd ~ sn hh*4").kit("808")`. Kits: `standard room power electronic 808 jazz brush orchestra sfx`, or a program
  number (`kit(25)`); a kit the font lacks falls back to its standard kit. Extra drum names that only exist in a font
  (`lt mt ht` toms, `cr` crash, `rd` ride, `cb` cowbell, `ph` pedal hat, `tamb`, `shaker`, `clave`) need no `kit(...)` and
  are silent without a font; `s("gm_drums").note(40)` plays any GM percussion key (35..81). A drum the chosen kit lacks
  falls back to the built-in one for the six core names. Without `kit(...)` nothing changes: `bd` stays the synth kick.
  Drums play out in full whatever the note length, and `gain`, `pan`, `speed`, `reverse`, filters and effects work.
  Hi-hat choke follows the font's exclusive classes: a closed or pedal hat fades the open hat that is still ringing
  out over 8 ms (per track, so `d1` and `d2` do not choke each other; the synth hats are never choked).
  Not done: the kit's own reverb. `examples/drum_kits.py` plays one
  beat on each kit (`listen/drum_kits.ogg`, FluidR3).
- **Stereo:** soundfont notes keep the left/right image of stereo-sampled instruments (in FluidR3: the pianos, string and
  choir ensembles, viola, oboe, bassoon and about 30 more have a clear image; most of the rest are mono samples and sound
  centred). Every effect (filters, vowel, phaser, tremolo, vibrato, pitch envelope, crush...) runs on both sides, and `pan`
  becomes a balance control for such notes: centre leaves both sides alone, hard left or right silences the other
  side. Loudness is balanced on the total power of both sides, so a note is equally loud in either mode.
  `soundfont(path, stereo=False)` or `--soundfont-mono` mixes each note to mono before panning, as before.
- **Any preset by number:** `note("c3").program(40)` and `.program(8).bank(1)` play a preset of the font by number
  (`python -m pytidal.sf2 FILE` lists them). A text `bank("RolandTR808")` is ignored.
- **The font's own sound design:** its LFOs (vibrato, tremolo), modulation envelope (pitch and filter moving as a
  note starts) and filter resonance are played (63 of FluidR3's 128 instruments use them).
- **Loudness per key:** the balancing is measured on the key you play, because some instruments differ by up to 25 dB
  across their range (`soundfont(path, normalize="instrument")` measures once on middle C, as before).
- **Compressed fonts:** a `.sf3` font loads like any other (needs `pip install soundfile`; samples are decoded on
  first use and kept).
- **Not supported yet:** the SoundFont *modulator* table (mod-wheel and controller routings; the fixed LFO and
  envelope generators are supported) and a kit's own reverb.
- It was written from the public SoundFont 2.04 specification, tested on small generated soundfonts, and checked
  against the real FluidR3 GM: all 128 programs make a sound; 287 melodic notes were measured in tune (within 5 cents,
  once octave and twelfth errors of the measuring method are set aside); the ballad runs in real time with no late notes.
  Those checks (`tests/test_soundfont.py`, `RealFontTests`) run automatically whenever a real font is installed, or set
  `PYTIDAL_TEST_SOUNDFONT=path`. **Nobody has listened to it yet:** `python examples/compare_soundfont.py` renders the
  same phrase both ways to compare by ear.

## Mute and solo while it plays

```python
mute("d3")            # silence a track (also mute("d3", "d4"), mute(3), mute(["d3", "d4"]))
unmute("d3")          # bring it back; unmute() with no names brings back everything
solo("d1")            # play only d1 (solo("d1", "d2") for two); a new solo replaces the old one
unsolo()
tracks()              # prints each track and whether it plays
```

- Works in the REPL and in `--watch` mode, and the state survives saving the file, so you can mute the drums
  while you rewrite them. It also survives `hush()` and rewriting the track.
- A track sounds when it is not muted and, if anything is soloed, it is one of the soloed tracks (mute wins over solo).
- Muting is instant: notes that are already queued or ringing (a long pad, say) fade out within about 12 ms,
  with no click. A muted track's reverb send stops too (the reverb already ringing dies away naturally) and so does
  its sidechain ducking: muting a silent "ghost kick" stops the pumping.
- You can write `mute("d4")` as a line in a song file. For renders, `--mute d3,d4` and `--solo d1` leave tracks out
  of `--render` and `--stems` (muting everything is an error, not a silent file).

## Jump around the song while it plays

Name the sections of your song in `arrange`, then move the music from the REPL (or from a `--watch` session):

```python
d1(arrange(("intro", 4, intro), ("verse", 8, verse), ("chorus", 8, chorus)))   # named sections

goto("chorus")                    # jump at the next bar line (the default)
goto("chorus", when="section")    # ...or when the current section ends
goto("chorus", when="now")        # ...or as soon as possible
goto("next")   goto("prev")   goto("again")   goto("start")   goto(24)   # relative moves, or a cycle number
loop("chorus")                    # keep repeating a section (loop() with no name repeats the one you are in)
unloop()
sections()                        # table of the sections, with an arrow at the current one
where()                           # "cycle 21.37  section 'b' bar 2 of 8  | looping this section"
```

- The clock never stops or stutters, so the rhythm stays in time; only the position in the song jumps. A jump is
  exact to the sample: notes before it come from the old position and notes after it from the new one.
- Notes are queued a moment ahead (0.6 s with the audio sinks), so a jump can only land after what is already
  queued. A note that is already sounding rings out.
- A jumped-to section starts from its own beginning (a `<a b c>` inside it starts at `a`). Jumping out of a
  looped section ends the loop. A second `goto` before the first has happened replaces it.
- `arrange` is what names the sections. If you build the song another way, `goto(cycle)` still works and
  `scheduler.add_marks({"verse": 4}, length=40)` names positions by hand.
- Mute and solo carry on working while you jump. Sections are forgotten and re-read every time a `--watch` file
  is saved, so renaming one does not leave the old name behind.
- For exports, `--section chorus` renders just that section (`--section chorus --loop` makes it a seamless loop):
  `python -m pytidal examples/ballad_tracks.py --stems stems --section b --loop --format ogg`.
  Any stretch: `--from 8 --to 12.5` (in cycles).

## Exporting for a game: stems and seamless loops

```powershell
# one WAV per track (d1.wav, d2.wav, ...) in a folder, as a seamless loop, in 32-bit float
python -m pytidal examples/ballad_tracks.py --stems stems --cycles 40 --loop --float
# the full mix too
python -m pytidal examples/ballad_tracks.py --render mix.wav --stems stems --cycles 40 --loop
```

- **Stems:** every `d1(...)`, `d2(...)` in your file becomes its own file, so the game can fade instruments in
  and out (add the drums when combat starts, strip them in a quiet scene). Each stem keeps its own reverb and
  echo, and sidechain ducking from other tracks, even a silent ghost kick, still shapes it. The stems add up
  to the full mix (checked on the ballad: difference about 5e-6). Stems are not limited. When the full mix has to be turned
  down to stay under -1 dBFS, the stems get the same gain, so they still add up to it; with 16-bit output, a stem above 1.0 is clipped and the command warns you. Use
  `--float` for exact, unclipped files.
- **Seamless loops (`--loop`):** renders exactly `--cycles` cycles. The reverb, echo and release tails from
  the end wrap round and ring over the start, as they would when the file repeats, so there is no click and
  no gap. Set `--cycles` to the length of one loop of your song (for `arrange`, the total of its sections).
- **Reproducible:** two renders of the same file are bit-identical (noise is seeded by note and time), so a
  re-export only changes what you changed.
- From Python: `render(pattern, cycles, cps, loop=True)`, `render_tracks({...}, ...)`, `iter_tracks(...)`
  (one stem at a time, to save memory), `write_wav(path, audio, bits=32)`.
- **File types:** `--stems DIR --format ogg|flac|mp3|wav` (default wav). `--render mix.ogg` takes the type from
  the file name. `--quality 0..10` (default 6, 10 = best) sets ogg and mp3 quality. Needs
  `pip install soundfile` (it bundles the encoders), or the `ffmpeg` program on your PATH as a fallback.
  - **ogg** is the one to use for game loops: it is sample-accurate, so a looping render comes back with exactly
    the same number of samples (checked on the ballad) and joins cleanly. The 7 ballad stems are about 9 MB as
    ogg against 323 MB as float WAV.
  - **flac** is lossless (24-bit with `--float`). **mp3** is smallest to decode everywhere but may add a short
    gap at the loop point in some players.
  - Lossy files and FLAC cannot hold values above 1.0; they are clipped, and the command warns you.
  - In WSL, install it in the same Python you run pytidal with: `pip install soundfile`.
- **Loop points in the file:** with `--loop`, wav files get a standard `smpl` chunk (loop from the first to the
  last sample) and ogg and flac files get the comments `LOOPSTART=0` and `LOOPLENGTH=<number of samples>` (the
  convention several players and engines use; mp3 has none). Whether your engine reads them depends on the
  engine. To my knowledge Godot reads the `smpl` chunk of a WAV ("Detect From WAV"), but it ignores tags in OGG, where you
  switch looping on in the import settings; check yours. Add `--no-loop-tags` to leave them out. The tags are written
  by pytidal itself (no extra package) and leave the audio untouched.
- **Sample rate:** `--samplerate 48000` (default 44100). The sound is generated at that rate, not converted
  afterwards, so there is no resampling loss. Pitch, timing, echoes and reverb lengths are the same at any rate
  (checked at 22.05, 44.1, 48 and 96 kHz).

## Arpeggios and arrangement

```python
note("<[d3,f#3,a3,c#4,e4] [b2,d3,f#3,a3,c#4]>").arp("<[0 1 2 3 2 1 2 1] [0 2 1 3]>")   # index pattern per chord
note("[c3,e3,g3]").arp("updown")                                                          # or up / down / downup
d1(arrange((4, intro), (8, verse), (8, chorus)))   # (cycles, pattern) sections, then loops
d1(arrange(("intro", 4, intro), ("verse", 8, verse), loop_from="verse"))   # intro once, then the verse for ever
d1(arrange(("intro", 4, intro), ("verse", 8, verse)))   # named sections: see "Jump around the song"
```

## More functions

`run`, `perlin`, `randcat`, `wchoose` (top level) and these methods: `swing_by`/`swing`, `rolled_by`/`rolled`,
`press_by`/`press`, `linger`, `rot`, `zoom`, `bite`, `ply_with`, `brak`, `iter_back`, `layer`, `inside`/`outside`,
`ribbon`, `euclid_legato`, `hurry`, `jux_by`, `somecycles_by`/`somecycles`. Synth controls: `crush`, `coarse`,
`shape`, `speed` (drums). How each was derived: `docs/PROVENANCE.md`.

### Play part of a track backwards

```python
track = arrange(...)
d1(track.rev_range(24, 32))                       # cycles 24..32 played from the end back to the start
d1(track.rev_range(24, 32, sound=True))           # ...and each note's own sound reversed (reverse-cymbal swell)
d1(track.rev_range(24, 32, sound=True, every=40)) # repeat on every loop of a 40-bar song
```

Positions are in cycles from the start of the track; fractions work (`rev_range(0.25, 0.75)`). Camel case: `revRange`.
`examples/ballad_rev.py` shows it on the ballad.

### Fades and seamless loops (the lengths can be patterns: `fade_in("<4 8>")`)

```python
track = arrange(...)                                   # a 40-bar song
d1(track.fade_in(4))                                   # silent at the start, full volume after 4 cycles
d1(track.fade_out(8, end=40))                          # the last 8 bars die away
d1(track.fade_in(2, every=40).fade_out(4, end=40, every=40))   # the same on every loop
d1(pad.fade_in(8, curve="smooth"))                     # curves: linear, equal_power, smooth, exponential
d1(track.crossfade_loop(32, 4))                        # a 32-bar loop whose seam is crossfaded over 4 bars
```

Each note gets a straight gain ramp across its own length (`fadefrom` and `fadeto` controls, also settable by hand),
so a long pad fades smoothly instead of in steps; chained fades multiply. `crossfade_loop(length, fade)` needs
material for `fade` cycles after `length`: each pass plays the middle untouched, the start fading in, and the music
that follows the end fading out underneath, so the loop's tail runs into what really comes next. Render with
`--cycles <length> --loop`. Camel case: `fadeIn`, `fadeOut`, `crossfadeLoop`.

Add `--check-loop` to a `--loop` render to measure the seam: it reports a click (the step from the last sample to
the first much bigger than the steps around it) or a level jump (more than 6 dB between the last and first 50 ms),
for the mix and for each stem. Library use: `from pytidal.loopcheck import check_loop`.

## The browser view

```powershell
python -m pytidal examples/tutorial_song.py --gui        # code editor, live piano roll and player in your browser
```

A code editor with completion, live checking (misspelt methods, broken mini-notation, unknown sounds, wrong
argument counts) and help; a piano roll that scrolls with the song; play, pause, stop, jump by clicking the
timeline; the notes that are sounding are lit in the code as they play; per-track mute, solo, volume fader and
level meter, a master volume, scope and spectrum; **edit on the piano roll** (drag a note to change its pitch, drag
sideways to move it, Delete, double-click to add) and the code is rewritten for you; an **Export** tab with every
option of the command line. It runs from your own machine only (standard
library, no packages), with a secret token in the link. See part 14 of [docs/GUIDE.md](docs/GUIDE.md).

## Your own samples, dynamics and more effects

```python
samples("my_samples")                                   # subfolders are sounds, files are takes: s("kick:1")
samples("github:user/their-pack", only=["bd", "sn"])    # or download a pack once (cached; check its licence)
s("break").slice(4, "0 2 1 3")                          # parts of a sample in any order (splice fits them to the event)
d1(s("bd*4 sn*2 hh*8").compressor(-20).compressorratio(4).limiter(-1))   # a per-track compressor and limiter
note("c3*4").s("saw").flanger(0.3).ring(80).pingpong(1).delay(0.4).damp(0.5).tremolo(2).lfosync(1)
note("c3,e3,g3,b3,d4").arp("converge")                  # 15 arpeggio modes, two of them random
song = load_midi("song.mid"); d1(song["lead"].rev())    # a MIDI file as patterns
```

## MIDI

```powershell
python -m pytidal examples/tutorial_song.py --midi song.mid --cycles 24      # a Standard MIDI File, one track per dN
python -m pytidal song.py --watch --sink midi --midi-port "loopMIDI"          # play live into a synth
```

```python
from pytidal.midi import write_midi, notes_to_pattern, record_notes
write_midi("song.mid", {"d1": pattern}, cycles=16, cps=0.5)          # drums on channel 10, gm_* as program changes
d1(notes_to_pattern(record_notes(seconds=8), cycles=4, cps=0.5, grid=1/16).s("gm_piano"))   # a keyboard take (needs mido)
```

## Pictures

`--piano-roll roll.png` (or `.txt`), `--waveform wave.png` and `--spectrogram spec.png` draw the notes and the
rendered mix; no imaging package needed (`pytidal/viz.py`).

`examples/ballad.py` is a full Strudel song ported to pytidal (arp, pads, bass, strings, choir, reverb/delay).

## Layout

- `pytidal/pattern.py` core algebra, signals, euclid, arp, arrange
- `pytidal/more.py` extra pattern functions (swing, rolled, linger, rot, zoom, bite, rev_range, ...)
- `pytidal/mini.py` mini-notation parser
- `pytidal/controls.py` controls, note names, scales
- `pytidal/scheduler.py` clock + look-ahead scheduler
- `pytidal/osc.py` OSC encoder + SuperDirt sink
- `pytidal/audio.py` synth, effects, mixer, offline rendering (stems, loops, file export), live sinks
- `pytidal/tags.py` loop-point tags for wav / ogg / flac files
- `pytidal/sf2.py` SoundFont (.sf2) reader and sample player, General MIDI names
- `pytidal/midi.py` MIDI files, live MIDI output, keyboard recording
- `pytidal/viz.py` piano roll, waveform, spectrogram, PNG writer
- `pytidal/web.py` + `pytidal/webui/` the browser view (server, editor, piano roll, player); `pytidal/lint.py` the song-file checker
- `pytidal/loopcheck.py` clicks and level jumps at a loop's seam
- `pytidal/repl.py` command line: REPL, watch mode, `--render`, `--stems`, `--midi`, pictures; `pytidal/doctor.py` the `--doctor` installation check
- `pytidal/export.py` one `export_song()` for the command line and the page; `pytidal/rolledit.py` the code edits behind the piano roll
- `docs/` the guide, the Sphinx project (`conf.py`, `index.rst`, `api/`) and `PROVENANCE.md`

## Documentation

Every public function, class and method has a numpy-style docstring (`Parameters`, `Returns`, `Raises`, `See Also`,
`Notes`, `Examples`), and the examples in them are run by the tests. The API reference is generated from them with
Sphinx, together with the guide and this README:

```bash
pip install -e ".[docs]"                          # sphinx, furo, myst-parser
python -m sphinx -b html docs docs/_build/html    # then open docs/_build/html/index.html
```

`help(pytidal.Pattern.every)` in a Python session shows the same text. The test `tests/test_docstrings.py` fails when
a new public item has no docstring or its parameters are not described.

## Desktop app

The browser view in a window of its own, with no Python needed to run it. Build it once:

```powershell
py -3.12 -m venv .venv-build
.venv-build\Scripts\python -m pip install pyinstaller pywebview numpy sounddevice soundfile mido python-rtmidi
.venv-build\Scripts\python scripts\build_app.py
```

The result is the folder `dist\pytidal` (about 62 MB); start `pytidal.exe` in it, and move or zip the whole folder to
take it elsewhere. Drop a song file on the exe to open it. Your songs live in `Documents\pytidal` (the examples are
copied there the first time, and nothing there is overwritten); messages go to `pytidal.log` in the same folder. Closing
the window stops the music and quits, and asks first if the code is not saved. From the sources,
`python -m pytidal.app` runs the same thing (needs `pip install pywebview`).

The window uses Microsoft Edge WebView2, which comes with Windows 11. Ableton Link is not in the build (it is GPL). The
app is not signed, so Windows may warn the first time you run a copy from another computer.

### Windows installer

`pytidal-setup-<version>.exe` installs for the current user (no administrator needed), adds a Start menu entry, an
optional desktop shortcut and an uninstaller, and updates an older install in place. Your songs stay in
`Documents\pytidal`, so uninstalling never touches them. GitHub builds it and tests it on every build: it installs it
quietly, starts the installed app once, and uninstalls it. To build it yourself, install
[Inno Setup 6](https://jrsoftware.org/isinfo.php), build the app, then run `python scripts/build_installer.py`. It is not
signed, so Windows SmartScreen may ask you to click *More info, Run anyway* the first time.

### Version and icon

The version lives in one place, `__version__` in `pytidal/__init__.py`. It shows in the page's top bar, the window title,
the exe's Properties (Windows) and `python -m pytidal --version`. For a release, change it there, commit, then push a tag
with the same number (`v0.2.0` for `0.2.0`); the build refuses a tag that does not match.

The icon (a sine wave with notes on it) is drawn by `scripts/make_icon.py` (needs `pip install Pillow`, only to change it);
the results are in `assets/` and `pytidal/webui/icon.png`.

### Builds for Windows and macOS

GitHub builds the app for both (`.github/workflows/app.yml`) when the app's files change, when you press *Run
workflow* on the Actions page, or when you push a version tag. Download them from the run's *Artifacts* (you need to be
signed in to GitHub). A tag such as `v0.1.0` also collects them in a **draft** release, which only you see until you
publish it.

Each build is started once to check that the window loads a song and plays through it; the sound itself is not checked.
The macOS build is for Apple Silicon and is not signed, so macOS blocks it until you allow it in *System Settings,
Privacy & Security*.
There is no Linux build for now: on Linux, run from the sources (`python -m pytidal ... --gui`).

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## License

Copyright (c) 2026 Arturossi. **All rights reserved**: using, changing or distributing pytidal needs written permission,
see [LICENSE](LICENSE). Third-party parts keep their own licenses; each build of the app lists them in
`THIRD_PARTY_NOTICES.txt`.

## Known limits

- Live playback (`--sink audio` / `pulse`) has run on a real output device and in WSL without errors, but nobody
  has listened to check the timing or the sound by ear yet. The same goes for recording a MIDI keyboard
  (`Rec` in the browser view): it is tested with a fake keyboard, not with hardware. `nrpn`, `--midi-clock`, `--midi-clock-in` and `--midi-in` (`cc`) are likewise tested with fakes, not with real gear. `--link` is tested with a fake session and with two Link instances in one process, not with other programs on a network.
- The `gm_*` instruments are synthesised approximations unless you load a soundfont (see above). Your own samples
  work (`samples("folder")`, see the guide), and `samples("github:user/repo")` downloads a pack you choose; none is bundled.
  Downloading is tested against a local web server; it was also tried once by hand against the real GitHub.
- SuperDirt output is tested against a local UDP socket, not a real SuperDirt. The ffmpeg export path is tested
  only with a mock.
- Tidal's operators are written differently, because Python cannot spell `#` or `|+|`: `a >> b` is `#`, `a << b` is `|<`,
  and `a.op("|+|", b)` takes any of them as a string.
- LFOs restart with every note unless you add `lfosync(1)`; a sidechain duck does not dip reverb that is already ringing.
- `rand` follows Strudel's algorithm but has not been compared value-by-value with Strudel's output.
