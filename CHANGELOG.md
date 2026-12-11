# Changelog

All notable changes, newest first. The version number lives in `pytidal/__init__.py`.

## Unreleased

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
