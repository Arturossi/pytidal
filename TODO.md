# TODO

Ideas for pytidal, grouped by what they give you. `[x]` = done, `[ ]` = not started.
Effort: S = an hour or two, M = half a day, L = a day or more.

Everything planned so far is built (the soundfont, MIDI and the pictures included). What is open is listed under
each item as "Not done", and in part 4; the list below is yours to reorder as your songs demand.

## 1. Better sound

- [x] **1a. Real instrument sounds (L). Built and checked on the real FluidR3 GM, not yet listened to:** a pure-numpy
      SoundFont (`.sf2`) reader and sample player, opt-in with `soundfont(...)` / `--soundfont` / `PYTIDAL_SOUNDFONT`,
      falling back to the synthesised sounds. **Still to do with you:** listen to `listen/compare_*.wav` and
      `listen/ballad_*.ogg` and say what sounds wrong (loops that click, releases, levels, the strings). True stereo is
      done (`listen/ballad_soundfont.ogg` against `ballad_soundfont_mono.ogg`). Phase 4, **done**: the font's LFOs,
      modulation envelope and filter resonance, `.sf3` compressed fonts, drum kits with hi-hat choke, `program(n)` /
      `bank(n)`, loudness balanced per key. Not done: the SoundFont *modulator* table (mod-wheel and controller
      routings), a kit's own reverb, the exclusive class of non-drum notes.
- [x] **1b. Reverb and delay controls (M). Done.** `size` / `roomsize` (reverb length), `delaytime` and
      `delayfeedback` now work per track; render tails are sized automatically. `damp` (darker reverb) and
      `pingpong` echo are done. Not done: a `dry`/`wet` split, a frequency-dependent reverb decay.
- [x] **1c. More effects (M each). Done:** `chorus`, `phaser`, `vowel` formant filter, and sidechain ducking
      (`duck` on the trigger, `ducked` on what dips). Also done: a per-track compressor and brick-wall
      limiter (`compressor`, `limiter`), `flanger` and `ring`. Not done: a look-ahead limiter, a side-chained
      compressor, a multiband compressor, a duck that also dips reverb that is already ringing.
- [x] **1d. Modulation (M). Done:** filter envelope (`lpenv` + `lpattack/lpdecay/lpsustain/lprelease`), cutoff LFO
      (`lplfo`), `tremolo`, `vibrato`, auto-pan (`panlfo`), pitch envelope (`penv`/`pdecay`). Not done: LFOs that
      keep running across notes **(done: `lfosync(1)`)**, LFO shapes other than sine, envelopes for other
      parameters (resonance, volume curves), a resonance (`lpq`) control on the swept filter.

## 2. Easier to compose

- [x] **2a. Mute / solo per track while playing (S). Done:** `mute`, `unmute`, `solo`, `unsolo`, `tracks()` in the
      REPL and watch mode (instant, click-free), plus `--mute` / `--solo` for renders and stems. Not done: mute
      and solo for named groups of tracks, a fade time longer than one block, keeping a muted track's sidechain
      ducking while silencing its sound.
- [x] **2b. Scene / section jumper (S). Done:** named sections in `arrange`, `goto(name | next | prev | again |
      start | cycle, when="bar" | "section" | "now")`, `loop` / `unloop`, `where()`, `sections()`, and
      `--section NAME` for exports. Not done: jumping with a crossfade or a fill, jumping per track (only the
      whole song moves), queuing several jumps in a row, a "follow actions" chain (play section X, then Y).
- [x] **2e. Browser view (L). Done:** `--gui`: a code editor (completion, live lint, help), a live piano roll, a player
      with pause/seek/stop, mute/solo, meter, scope and spectrum, all in the browser with no extra package. Not done:
      editing several files, a visual editor for patterns (drag notes), per-track level meters, light/dark switch (it
      follows the system), touch use, a theme chooser, collaborative editing.
- [x] **2c. Visualizer (M). Done:** a text and PNG piano roll (`--piano-roll`), waveform (`--waveform`) and
      spectrogram (`--spectrogram`), no extra package. Not done: anything live (a moving scope or spectrum), a roll that
      follows the playing song, drawing effects such as filter sweeps.
- [x] **2d. MIDI in and out (M). Done:** `--midi song.mid` (a Standard MIDI File, one track per `dN`),
      `--sink midi` for live output (Windows API built in, `mido` elsewhere), `record_notes` + `notes_to_pattern` for
      a keyboard. Live output is tested with a fake port and the Windows device list, not against real hardware;
      keyboard recording is untested without `mido`. Not done: MIDI clock sync, program-change patterns, pitch bend
      and pressure, MIDI input as live control. Importing a `.mid` file as patterns is done (`load_midi`).

## 3. Useful for the game

- [x] **3a. Stems (S). Done:** `--stems DIR` writes one file per track; sidechain ducking from other tracks is
      kept; stems add up to the full mix; `--float` for 32-bit float WAVs. Not done: stems for named groups of
      tracks (e.g. "drums" = d1 + d3), per-stem loudness normalisation.
- [x] **3b. Seamless loops (M). Done:** `--loop` renders exactly N cycles with the end's tails wrapped over the
      start (works for the mix and for stems). Also `fade_in`, `fade_out` and `crossfade_loop(length, fade)` pattern
      modifiers, the fade lengths can be patterns, and `arrange(..., loop_from="verse")` plays an intro once, then
      loops the body. Not done: crossfading a one-shot intro into the loop automatically.
- [x] **3c. Game-friendly export formats (S). Done:** `.ogg`, `.flac` and `.mp3` through `soundfile`
      (or `ffmpeg` if that is not installed), with `--format` and `--quality`. The ffmpeg path is only tested with
      a mock, not against a real ffmpeg. Not done: Opus.
- [x] **3d. Loop points and sample rate. Done:** `--loop` stores loop points in wav (`smpl` chunk), ogg and flac
      (`LOOPSTART`/`LOOPLENGTH`); `--samplerate 48000` renders natively at any rate. Not done: a one-shot intro
      followed by a looping body (needs two files or a loop start inside the file), tags for mp3, other tag
      conventions (`LOOP_START`/`LOOP_END`, Wwise/FMOD markers).

## 4. More pattern functions

Add as your songs need them. Each Strudel song you port will show the real gaps.

- [x] `arp` modes: 13 now (up, down, updown, downup, up&down, down&up, converge, diverge, disconverge, pinkyup,
      pinkyupdown, thumbup, thumbupdown). Also `random` (any note each step) and `shuffle` (each note once, a new order each cycle).
- [x] Your own samples, `slice`, `splice`, `bank`, `cut`, `begin`/`end`. `chop`, `striate` and `loopAt` are done
      (`loopAt` fits the sample to its event with the splice flag, so there is no `unit("c")`). `accelerate` slides the pitch of
      samples, drums and synth sounds. `samples("github:user/repo")` and `samples("https://.../strudel.json")` download a pack to a cache (none is bundled).
- [x] `nrpn`, `stutWith`, `chooseCycles` (also `echoWith`). `--midi-clock` sends MIDI clock, start, stop and song position.

## Known limits already documented (see README)

- Live audio has been tested to run, but nobody has listened to the timing by ear.
- No bundled samples: sounds are the synth, a soundfont, your own folders, or a pack you choose to download.

## Licensing reminders

- See `docs/PROVENANCE.md` before publishing. The parts closest to Tidal/Strudel (`fast_gap`, `slowcat`, the
  `rand` mapping) should be redesigned first if the engine is ever released under a permissive license.
- New features should keep following the same rule: write from the documented behavior, do not read upstream source.
