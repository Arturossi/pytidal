# Changelog

All notable changes, newest first. The version number lives in `pytidal/__init__.py`.

## Unreleased

**Harsh, fatiguing sound (please listen: this was checked by measurement, not yet by ear)**

- Loudness leveling: loud, dense, sustained music (many overlapping notes) is held to an average of about -20 dBFS, in renders and in live playing, so a swelling pad is no longer overpowering. Quiet music is untouched.
- Less shrill: hi-hat, snare and clap noise is band-limited (it sat almost entirely above 10 kHz), and the built-in voices (saw, square, violin and the rest) roll off above 4.5 kHz unless you set `lpf` yourself.
- The master limiter no longer bends the waveform. Loud chords were being driven far past full scale (the reported pad
  reached 4.9x) and squashed by a `tanh` curve, adding tones that belong to no note. A render is now turned down as a
  whole when it would pass -1 dBFS, and live playing uses a limiter that rides the level.
- The default level is lower (`MASTER` 3.0 to 1.5), so songs that never clipped come out about 6 dB quieter. Raise the
  `gain` or the volume if you want it louder.
- Reverb: high frequencies now die away faster than low ones, the longest tail is shorter (`size(1)` feedback 0.96 to
  0.93), the wet sound sits under the dry one, and single tones are boosted far less. Songs using reverb sound drier.
- `saw` and `square` no longer alias. `gm_violin` and `gm_cello` are less bright; bowed and choir sounds have less noise.
- A `gm_*` name with no built-in approximation now says so (in the terminal and in the editor's console) and plays a
  softer stand-in tone with a gentler start.
- Stems get the same gain as the full mix when it is turned down.

- `samples("github:user/repo")` and `samples("https://.../strudel.json")` download a sample pack you choose into a cache
  (audio files only, `https` only, 300 MB limit, works offline from the cache). No samples are bundled.
- `tailducked(amount)`: the reverb and echo tails of a sound can dip with the sidechain trigger too, not just what goes
  into the reverb.
- Arpeggio modes `random` (every step picks any note) and `shuffle` (each note once, in a new order each cycle).
- `dark_phonk.py` uses `tailducked` so its reverb does not ring through the kick.

## 0.1.0 (2026-12-10)

First tagged version.

- **Desktop app for Windows and macOS:** the browser view in a window of its own, no Python needed; a Windows installer
  (per user, Start menu, uninstaller); built and launch-checked on GitHub for every change.
- **Patterns and sound:** TidalCycles/Strudel-style patterns and mini-notation, a built-in synth with effects, soundfont
  and sample playback, offline export (wav, ogg, flac, stems, seamless loops).
- **Browser view:** editor with completion and lint, piano roll, mixer, player, recording from a MIDI keyboard, a New
  song button, and a pause shortly after the last window closes.
- **Connections:** MIDI output with NRPN and clock, MIDI clock and controller input, Ableton Link (optional install),
  SuperDirt over OSC.
- **Functions added late in this version:** `nrpn`, `stutWith`, `chooseCycles`, `chop`, `striate`, `loopAt`,
  `accelerate`, Tidal-style operators (`op("|+|", ...)`, `>>`, `<<`), `cc(n)`.
- **Licence:** all rights reserved (see `LICENSE`); builds list third-party licences in `THIRD_PARTY_NOTICES.txt`.
- Known gaps: sound and real MIDI/Link/SuperDirt gear were only tested with fakes; the apps are not signed; no Linux app
  (run from the sources there).
