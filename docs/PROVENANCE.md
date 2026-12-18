# Provenance notes

Purpose: record where each part of pytidal comes from, so a licensing decision can be made later with facts.
This is a working log, not legal advice.

## Rule used for new features (`pytidal/more.py`, controls in `audio.py`)

1. The *behaviour* of a function is taken from how it is described and used: its name, what it does to a
   pattern, and examples. Behaviour is not copyrightable.
2. The *implementation* is designed from that description without opening any other project's source code.
   Where a simple definition exists in terms of other pytidal functions (e.g. `inside`), that is used;
   otherwise an event-level approach is written directly (e.g. `swing_by`, `rolled_by`, `rot`, `zoom`).
3. Each function has tests that state the behaviour in plain examples (`tests/test_more.py`).
4. Limit of this method: the author of the code is an AI model that has seen Tidal and Strudel during
   training, and cannot prove it did not reproduce anything from memory. The method lowers risk; it does not
   make the code a certified clean-room implementation.

## New functions and what they are based on

| Function | Behaviour taken from | Implementation |
|---|---|---|
| `run(n)` | "the sequence 0 .. n-1" | fastcat of constants |
| `swing_by(x, n)`, `swing(n)` | "delay events in the second half of each 1/n slice by x of a slice" | shift events whose start lies in the second half of a slice |
| `rolled_by(t)`, `rolled()` | "stagger the notes of a chord across the fraction t of its length" | group events sharing a whole, delay the k-th start |
| `press_by(t)`, `press()` | "start each event t of the way through itself" | shrink each whole from the left |
| `linger(t)` | "repeat the first fraction t of each cycle" (negative: the last part) | per-cycle query, copies of the window shifted in time |
| `rot(n)` | "shift values n steps along the events of a cycle, keeping the rhythm" | rotate values among onset events of a cycle |
| `zoom(b, e)` | "show only b..e of each cycle, stretched" | per-cycle linear time mapping |
| `bite(n, idx)` | "cut a cycle into n parts, play them in the order of the index pattern" | zoom + squeeze_join |
| `stut_with(n, t, f)` / `echo_with`, `choose_cycles` | Tidal's documented `stutWith` (f applied to the whole stack so far, each copy `t` later) and Strudel's documented `chooseCycles` (one random pick per cycle) | a recursive stack of `late` and `f`; `choose_in_with(rand.segment(1), xs)` |
| `op`, `>>`, `<<`, `set` | Tidal's documented operator family (`#`, `|+|`, `|+`, `+|`, `|<`, `|>` ...: the bars say whose structure is kept, the symbol how values meet) | strings parsed with a regex and mapped onto the existing `app_left` / `app_right` / `app_both`; `>>` and `<<` chosen because Python cannot spell `#` or `|+|` |
| `--midi-clock` | the MIDI specification: clock 0xF8 at 24 pulses per quarter note, Start 0xFA, Continue 0xFB, Stop 0xFC, Song Position 0xF2 in sixteenths (6 pulses) | 96 pulses per cycle (a cycle is 4 beats here, bpm = cps x 240); pulses counted on the song's own grid |
| `nrpn("n:v")`, `nrpnn`, `nrpv` | the MIDI specification: NRPN = controllers 99/98 (number) then 6/38 (value), 14 bits | my own splitting into the four messages; events with `nrpn` and no sound are sent only to MIDI and skipped by the synth, SuperDirt and the roll |
| `ply_with(n, f)` | "like ply, applying f cumulatively to each repetition" | per-event expansion + squeeze_join |
| `brak()` | "every other cycle squashed into half a cycle and shifted by a quarter" | when_cycle + fastcat + late |
| `iter_back`, `layer`, `inside`, `outside`, `ribbon`, `euclid_legato`, `hurry`, `jux_by`, `somecycles(_by)` | their documented one-line behaviour | small compositions of existing functions or direct per-cycle queries |
| `rev_range(b, e, sound, every)` | requested by the user: "play a part of a track backwards, from its end to its start" | mirror time inside [b, e) (t -> b+e-t); `sound` flips each note's audio buffer; `every` repeats per loop. No equivalent taken from other projects |
| `fade_in`, `fade_out`, `fade` controls `fadefrom`/`fadeto` | requested by the user: "fade in, fade out" modifiers | linear/sine/cosine/60 dB-exponential shape of progress; each note's gain ramps from the value at its start to the value at its end. No equivalent taken from other projects |
| `crossfade_loop(length, fade, curve)` | requested by the user: a modifier that helps make seamless sound loops | standard crossfade-loop technique from audio editing: the material after the loop end fades out while the loop start fades in (equal-power or linear) |
| `loopcheck.check_loop`, `--check-loop` | my own design for the user's request for loop help | plain sample measurements: seam step vs the RMS of neighbouring steps, and RMS level of the 50 ms either side |
| `kit(...)`, drum names `lt mt ht cr rd cb ph tamb shaker clave`, `gm_drums` | General MIDI specification: percussion in bank 128, kit programs (0 Standard, 8 Room, 16 Power, 24 Electronic, 25 TR-808, 32 Jazz, 40 Brush, 48 Orchestra, 56 SFX), percussion key map 35-81 | reads the font's bank-128 presets with the existing SoundFont reader; no code taken from other projects |
| hi-hat choke (exclusive class) | SoundFont 2.04 specification, generator 57 (exclusiveClass): sounds of one class cut each other off | voices carry their class; a later start of the same class and track fades them out over 8 ms |
| `program(n)`, `bank(n)` | SoundFont 2.04 specification (preset = bank + program) and General MIDI | selects a preset of the loaded font by number; a text `bank` (a SuperDirt sample bank) is ignored |
| per-key loudness balancing | my own design | the existing loudness measurement (loudest quarter-second of a 2 s note) is made on the key played instead of middle C, cached per key |
| font modulation: LFOs, modulation envelope, filter resonance | SoundFont 2.04 specification, generators 5-11, 13, 21-30 and initialFilterQ | triangle LFOs with delay and frequency in absolute cents, a delay/attack/hold/decay/sustain/release envelope, pitch by reading the sample at a varying speed, a time-varying low-pass through the existing STFT filter, resonance as the standard 2nd-order low-pass magnitude |
| `.sf3` (compressed fonts) | the SF3 format as MuseScore documents it: Ogg Vorbis samples in the `smpl` chunk, byte offsets in the sample headers, loop points relative to the sample | decoded one sample at a time with the `soundfile` package (libsndfile) and cached |
| `write_midi`, `MidiSink`, `read_midi` | Standard MIDI Files 1.0 and General MIDI (percussion on channel 10, program numbers, controller 10 pan) | own writer and a small reader used to check it; live output through the Windows winmm API (`midiOutShortMsg`) or the optional `mido` package |
| `notes_to_pattern`, `record_notes` | my own design | played notes become events at their (optionally grid-snapped) cycle positions, repeating every N cycles |
| `viz`: piano roll, waveform, spectrogram, PNG writer | my own design; PNG file format specification (IHDR/IDAT/IEND, zlib, CRC-32) | min/max per pixel column, a log-frequency STFT with a heat map, rectangles for notes |
| `arrange(..., loop_from=)` | my own design | the song's query is mapped back into its body after the first pass |
| arp modes `random`, `shuffle` | my own idea (no reference used) | `random` picks `irand` per step; `shuffle` sorts the chord's notes by the library's own `rand` sampled per cycle, so it is deterministic |
| arp modes `up&down down&up converge diverge disconverge pinkyup pinkyupdown thumbup thumbupdown` | the arpeggio mode names listed in Tidal's documentation (the names and the idea of each: from both ends inward, the top or bottom note between each) | index orders computed from the chord size; `pinkyupdown` and `thumbupdown` are my reading of "up then down with the pinky/thumb note between each", not a copy of any implementation |
| `flanger*`, `ring*` | standard audio-effect definitions (a swept short delay mixed with the dry sound; multiplication by a sine) | a sum of up to three delayed taps read at fractional positions; a sine multiplier with a depth blend |
| `compressor*`, `limiter` | the textbook feed-forward peak compressor (threshold, ratio, attack, release, make-up) and a brick-wall limiter | a peak follower on 32-sample slices with exponential smoothing and linear gain ramps; the limiter takes the exact reduction needed and releases over 50 ms |
| `lfosync` | my own design | the voice is told where on the clock it starts, and each LFO adds that offset to its phase |
| `damp`, `pingpong` | the usual reverb damping and ping-pong delay ideas | a one-pole low-pass on the reverb output; the echo feedback swaps the two channels with the input only on the left |
| `--link`, `LinkSync` | Ableton Link's public documentation: a shared tempo and beat grid, a quantum (4 beats here) for bar alignment | a small polling wrapper over the optional `LinkPython-extern` package (a separate install; it bundles Ableton's Link library, which is GPL-2.0-or-later, so it is never vendored here); the clock is steered with a proportional nudge to the tempo, the song starts on the next bar |
| `--midi-clock-in` | the MIDI specification: 24 clock pulses per quarter note, Start / Continue / Stop real-time messages | tempo = pulses per second / 96 averaged over 24 pulses; no phase lock or song-position following |
| `cc(n)`, `--midi-in` | the MIDI specification: control change messages carry a controller number and a 7-bit value; Tidal and Strudel have a `cc` style signal | a module-level table of the latest values read by a small `signal`; a polling thread over `mido` input |
| `accelerate` | Tidal / SuperDirt documentation: "speed up (or slow down) samples while they play" | my reading of the amount: speed rises linearly from 1 to 1 + accelerate over the note (SuperDirt's exact curve is not copied); applied by resampling the finished sound, so the envelope is compressed with it |
| `chop`, `striate`, `loop_at` | the behaviour in Tidal's documentation: chop cuts each event into n parts, striate interlaces n parts of every sample, loopAt fits a sample to n cycles | `begin`/`end` arithmetic per event; `loop_at` is `slow(n)` plus the existing splice flag instead of `unit("c")` |
| `samples("github:...")`, `samples("https://.../strudel.json")`, `pytidal.library` | the public GitHub REST API (repository, git tree and raw file addresses) and the Strudel documentation of the sample list format (`_base`, sound name to file or list of files) | my own downloader: audio extensions only, safe names, https only, a size limit, a cache; no sample pack is included or named as recommended |
| `samples`, `slice`, `splice`, `bank`, `cut`, `begin`/`end` | the behaviour described in Tidal / SuperDirt documentation: a folder per sound, files indexed by `n`, `begin`/`end` as fractions, `cut` groups, `slice` into n parts, `bank` as a name prefix | my own folder scan, WAV reader (standard `wave` module) and resampler; slices are begin/end values; no code or sample library taken from any project |
| `load_midi` | the Standard MIDI File format | the reader written for checking `write_midi`, extended to pair notes and map channels to patterns |
| `--gui` browser view (`web.py`, `webui/`), `lint.py`, `Scheduler.pause/resume/seek/rewind` | my own design | a standard-library HTTP server with a token and a host check; a hand-written editor (highlight layer under a textarea), completion and help from introspection of the library and the guide's tables, a linter that parses the code with Python's `ast` and never runs it; the transport shifts the scheduler's pattern-time offset so a held song resumes at the same cycle |
| volume knob and per-track faders, level meters (`Mixer.set_volume/set_track_volume/levels/track_levels`), `/api/volume` | requested by the user ("a volume ... a visual cue about how high the volume for each element is"); a mixing-desk fader and peak meter, nothing taken from another project | a smoothed gain ramp in the mixer's output stage and per-track gains merged with mute/solo; peaks measured on the mixed blocks; monitoring only, the export ignores it; own design |
| `pytidal/export.py`, the Export tab, `/api/export` | requested by the user ("export interface must exist and support all features"); no outside source | one `export_song()` used by both the command line and the page, with the page running it as a background job and serving finished files from a per-job whitelist; own design |
| piano-roll editing (`pytidal/rolledit.py`, `Gui.plan_edit`, `Event.context` markers incl. `UNTRACED`) | requested by the user ("edition in piano roll must reflect in code"); no outside source | each sounding note remembers the text positions it came from, the server plans whole-string replacements (pitch by semitone or scale degree, delete to `~`, move by swapping steps, insert into a `~`), the page applies them as editor edits so undo works; refuses with a reason when the note's rhythm is not plain text; own design |
| numpy-style docstrings, `docs/conf.py`, `docs/api/`, `tests/test_docstrings.py` | requested by the user ("docstrings in numpy style, sphinx and all these stuff"); the numpy docstring convention and Sphinx's autodoc/napoleon are public tools and documentation | every public item documented by hand from reading its own code; `CONTROL_DOCS` in `controls.py` takes its wording from the guide's control tables; the examples are doctests; a test fails when a public item has no docstring |
| `vowel` | published average formant frequencies of spoken vowels (acoustic phonetics: first three formants of a, e, i, o, u) | three Gaussian resonances in the spectrum, loudness matched |
| `phaser`, `phaserdepth`, `phasercenter`, `phasersweep` | standard phaser effect: all-pass-shifted copy mixed with the dry signal, corner frequency swept by an LFO (control names follow common usage) | frame-by-frame FFT with sqrt-Hann overlap-add; own design |
| `chorus`, `chorusrate`, `chorusdepth` | standard chorus: wobbling short delay mixed in | interpolated delay line, opposite LFO phase per ear; own design |
| `duck`, `duckattack`, `duckrelease`, `ducked`, `tailducked` | standard sidechain ducking idea; the control names and the trigger/target split are my own | gain curves from trigger voices applied in the mixer before the reverb/echo sends; `tailducked` applies the same curve to the reverb or echo bus output (a bus per amount, in tenths) |
| `size`, `delaytime`, `delayfeedback` (per-track buses) | common effect parameter names | one reverb/echo bus per distinct setting, capped at 8 each |
| `lpenv`, `lpattack`, `lpdecay`, `lpsustain`, `lprelease`, `lplfo`, `lplfodepth` | standard "filter envelope" and "filter LFO" ideas; the octave-based depth and the control names are my own choices | per-frame lowpass response `1/sqrt(1+(f/fc)^4)` with `fc = base * 2^(env*depth + lfo)`, via `_stft_apply` |
| `tremolo`, `vibrato`, `panlfo`, `penv` (+ `*depth`, `pdecay`) | standard effects; my own parameter conventions (cents for vibrato, semitones for `penv`) | amplitude cosine, interpolated read positions (time warp), per-sample pan law |
| `--stems`, `--loop`, `--float`, `render_tracks`, `iter_tracks` | requested by the user for exporting game music; the techniques are generic (render each track alone, keep the sidechain triggers of the others; render earlier laps first so their tails ring into the loop) | own design in `pytidal/audio.py` |
| `write_audio`, `--format`, `--quality` | encoding is done by the `soundfile` package (libsndfile: Ogg Vorbis, FLAC, MP3) or by the `ffmpeg` program; pytidal only routes to them. The mapping of quality 0..10 to each encoder's setting is my own | `pytidal/audio.py` |
| `pytidal/tags.py` (loop points), `--samplerate` | the WAV `smpl` chunk, Ogg page layout, Vorbis comments and FLAC metadata blocks are public file-format specifications; `LOOPSTART`/`LOOPLENGTH` is a widely used convention. The code is written from those specs | own implementation; Ogg checksum is the standard CRC-32 (polynomial 0x04C11DB7) |
| `mute`, `unmute`, `solo`, `unsolo`, `tracks`, `--mute`, `--solo` | requested by the user ("mute / solo per track while playing"); the behaviour is the usual mixing-desk one, the names are my own choice | scheduler filter plus a per-track gain ramp in the mixer; own design |
| named sections in `arrange`, `goto`, `loop`, `unloop`, `where`, `sections`, `--section` | requested by the user ("scene jumper: goto('chorus') for live performance"); the names and the bar / section / now timing options are my own design | the scheduler keeps a pattern-time offset that changes at the jump; windows are cut exactly at each jump |
| `pytidal/sf2.py`, `soundfont()`, `--soundfont`, `tests/sf2_builder.py` | the SoundFont 2.04 technical specification (a public file-format document): RIFF layout, preset / instrument / sample tables, generator numbers and defaults, timecents and centibels, the volume envelope shape, the default velocity-to-attenuation curve (concave, as I read the spec). The General MIDI instrument list is the public GM1 sound set | own implementation from the spec; no code taken from FluidSynth, sf2utils or any other reader or player. Interpolation is Catmull-Rom (a textbook formula). The velocity curve and the default decay and release timings are the parts most worth checking against a real font |
| soundfont stereo (`pan` as balance, stereo loudness balancing) | the SoundFont spec's own pan generator for each zone (hard left / hard right samples form a stereo pair); the balance law (cosine fade of the opposite side) and the total-power loudness measure are my own choices | `pytidal/audio.py`, `pytidal/sf2.py` |
| reproducible renders | generic technique (seed noise from what is being played and when) | `zlib.crc32` of the note's parameters and start time |
| `randcat`, `wchoose`, `perlin` | "random pattern per cycle", "weighted random choice", "smooth noise" | own definitions; `perlin` is two random values joined by cosine interpolation |
| `crush`, `coarse`, `shape`, `speed` (synth) | standard DSP: bit-depth quantisation, sample-and-hold, soft waveshaper `(1+k)x/(1+k|x|)`, resampling | numpy, written directly |

## Parts written earlier that are closer to other projects (see the licensing discussion)

These were written from recollection of the Tidal/Strudel designs and are the ones to rewrite from a plain
specification if the engine is ever published under a permissive licence:

- `Pattern.fast_gap` (close translation of the idea and structure)
- `slowcat` (cycle-offset formula)
- `_xorwise` / `_time_to_rand` (xorshift32 shifts are standard; the `/300` and `2^29` scaling follow Strudel)
- overall architecture: `app_left` / `inner_join` / `squeeze_join`, mini-notation grammar

`bjorklund` implements a published algorithm (Bjorklund 2003, Toussaint 2005).

## Third-party components

- numpy (BSD-3), sounddevice (MIT, optional), soundfile (BSD-3, optional; its wheels bundle libsndfile under
  LGPL, Ogg/Vorbis, FLAC and LAME/mpg123 libraries), PulseAudio `pacat` and `ffmpeg` (separate processes)
- No audio samples are included. All sounds are synthesised in `pytidal/audio.py`; `samples("github:...")` can download a pack the user names, and its licence is the user's to check.

## Harsh-audio fixes (limiter, reverb, oscillators)

Written from general signal-processing knowledge, with no other project's source: PolyBLEP correction of saw and square edges
(a published technique), a peak limiter with look-ahead inside a block and a hold before release, and damping inside the
reverb's comb loops as in the published description of Freeverb (here a two-sample average). Values were chosen from our own
measurements.
