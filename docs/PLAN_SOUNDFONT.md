# Plan: real instrument sounds from a soundfont (TODO 1a)

Status: **phases 1-3 are built and checked on the real FluidR3 GM** (348 tests, all passing; the font loads in 0.7 s
using 48 MB). What the real font changed: notes just outside an instrument's range now stretch the nearest sample
(contrabass); one-shot samples end with the sample (a xylophone note was 8 s long because of a 12 s release); the
low-pass filter is 4x faster (pads were 0.4 s a note); the loudness balancing looks at the loudest quarter-second and the
peak, with a target chosen to match the synthesised instruments. **True stereo (the first item of phase 4) is also
built:** notes stay two-channel through the whole voice pipeline, `pan` becomes a balance, and loudness is balanced on
total power (so a stereo note is as loud as its mono mix). Not done: listening to it (yours to do, see the README), and
the rest of phase 4 (modulators, drums, `.sf3`). See the README section "Real instrument sounds from a soundfont".

## 1. Goal

When a General MIDI soundfont (`.sf2`) is configured, the `gm_*` sounds (`gm_cello`, `gm_violin`, `gm_celesta`, ...)
play the real recorded instruments instead of the current synthesised approximations. Without one, everything
works exactly as it does today.

Everything else keeps working because a soundfont note is just another source of audio at the start of the
voice pipeline: attack/release/legato, filters, vowel, phaser, chorus, reverb, delay, sidechain ducking, mute and
solo, `goto`, stems, loops, loop tags, 48 kHz and OGG export all apply to it unchanged.

Not a goal: matching a sample-library orchestra. A General MIDI soundfont is a modest set of small samples; the
violin and cello will be clearly better than my synthesis, not studio quality.

## 2. Which soundfont (licences checked at their sources)

| soundfont | licence (as read from the source) | for a game |
|---|---|---|
| **FluidR3 GM** (`fluid-soundfont-gm` in Ubuntu, 129 MB download, 145 MB installed) | MIT, Frank Wen 2000-2002 | may use, sell and redistribute; the copyright and permission notice must stay with copies of the file. Easy to get: `sudo apt install fluid-soundfont-gm` |
| **MuseScore_General** (v0.2, 13 May 2020, from MuseScore's server) | MIT; credits Frank Wen, Michael Cowgill, S. Christian Collins and others, and says the notices "must be included in any derivative work" | same as above. Its per-instrument sample sources are listed in a separate CSV that I have **not** read, so I cannot vouch for each sample |
| **GeneralUser GS** v2.0.3 | custom licence: free for music, private or commercial; explicitly allows profit from recordings; no explicit statement about redistributing the bank; the author says he cannot be 100% sure where every sample came from and that this may matter for commercial software | fine for music you make; the provenance caveat is the author's own |
| **TimGM6mb** (6 MB) | GPL-2 | avoid shipping it: bundling the file brings GPL-2 duties. Fine for private tests, and its quality is low |

None of the four texts says anything about *audio rendered with* the soundfont (MIT does not restrict output).
For a commercial game, ask a lawyer once, with these texts in hand. I am not one.

**Recommendation:** FluidR3 GM. It is MIT, the file is one `apt install` away in your WSL, and Debian's own copyright
file (which I read) confirms the terms. Keep the soundfont **out of the repository** (`soundfonts/` in `.gitignore`)
and keep its notice with the file.

## 3. Design

New module `pytidal/sf2.py`, no new dependencies (numpy only), written from the public SoundFont 2.04 technical
specification, not from any other implementation (see PROVENANCE.md).

### 3.1 Reading the file
- RIFF container: `INFO` (name, version, **copyright text**, shown when a font is loaded), `sdta` (the 16-bit
  samples, plus the optional extra byte for 24-bit), `pdta` (presets, instruments, zones, generators, sample headers).
- The sample block is memory-mapped, so a 145 MB font does not cost 145 MB of RAM and loading takes milliseconds.
- `.sf3` (compressed samples) is refused with a clear message in the first version.

### 3.2 Choosing what to play
- Preset (bank, program) -> its zones -> the instruments they point to -> their zones. A note picks every zone whose
  key range and velocity range contain it (so one piano note can be several layered, stereo-paired samples).
- Generators honoured in version 1: key/velocity range, sample, root key and tuning (coarse, fine, scale),
  start/end/loop offsets, sample mode (looped, looped-until-release, one-shot), initial attenuation, pan, the
  volume envelope (delay, attack, hold, decay, sustain, release), and the low-pass filter (cutoff, resonance).
  Preset-level generators add to instrument-level ones, as the spec says.
- Default velocity-to-loudness curve; the existing `velocity` control (0..1, default 0.8) feeds it.
- **Left for later:** modulators (mod wheel / vibrato LFO, filter envelope), exclusive classes, key-number
  scaling of envelopes. Documented in the README as not supported.

### 3.3 Playing a note
- Pitch shift by reading the sample at fractional positions: ratio = 2^((key - root)/12 + tuning/1200) x
  (font rate / output rate). Cubic interpolation, vectorised in numpy.
- Looped samples wrap inside the loop for as long as the note is held; one-shots just end.
- Volume envelope from the font; if you set `attack` / `decay` / `sustain` / `release` yourself, yours win.
- Version 1 mixes the zones to **mono** (the pipeline before panning is mono), so stereo-sampled pianos lose some
  width; `pan`, chorus and reverb still make it stereo. True stereo is a phase-4 item.

### 3.4 Plugging it in
- A table of the 128 General MIDI program names (public GM1 sound set), written as `gm_<name>`:
  `gm_celesta` = program 8, `gm_glockenspiel` 9, `gm_vibraphone` 11, `gm_acoustic_bass` 32, `gm_violin` 40,
  `gm_cello` 42, `gm_choir_aahs` 52, and so on. Strudel-style names, so ported songs keep working.
- Turning it on, nothing by default:
  - `soundfont("soundfonts/FluidR3_GM.sf2")` in a song file or the REPL (`soundfont(None)` turns it off),
  - `--soundfont PATH` on the command line,
  - `PYTIDAL_SOUNDFONT=path` in the environment.
- Any `gm_*` name the font does not contain, or any run without a font, falls back to the current synthesis.
- The voice cache key includes the font, program and velocity, so repeats stay cheap and renders stay reproducible
  (a soundfont note contains no randomness).
- Optional later: `program(40)` / `bank(0)` controls to pick presets by number, and GM drum kits for `bd sn hh`.

## 4. Phases, effort and how each is checked

| phase | what | effort | how I will know it works |
|---|---|---|---|
| P0 | you choose a font and put the file in `soundfonts/` | minutes (you) | `python -m pytidal.sf2 soundfonts/X.sf2` lists its presets, name and copyright |
| P1 | reader + `python -m pytidal.sf2` inspector | half a day | tests build a tiny synthetic `.sf2` (a sine sample, two zones, a stereo pair, a 24-bit sample) and check every field comes back right; **no real soundfont is needed to run the tests** |
| P2 | sample player | about a day | on the synthetic font: pitch within 2 cents at several keys, a short looped sample sustains for seconds, key and velocity zones pick the right sample, envelope times measured, tuning and attenuation exact, release stops cleanly |
| P3 | integration, GM name table, `soundfont()`, flag, env var, fallback, cache | half a day | the ballad renders with and without a font; stems still add up to the mix; loops stay exact; speed per note measured (target: well under the 600 ms look-ahead, even for a 4-second pad) |
| P4 | optional: stereo, vibrato LFO, drums, `.sf3` | as wanted | later |

Also: a real-font smoke test (skipped unless `PYTIDAL_SOUNDFONT` is set) that renders every GM program and checks
it is not silent, not clipped, and the pitch is right. And `examples/compare_soundfont.py`, which renders the same
phrase with the synth and with the font so **you** can listen and judge, since I cannot.

Total: about two days of work, doable in two or three sessions.

## 5. Loudness

Soundfont instruments differ a lot in level (a cello sample can be far quieter than a celesta). Plan: measure each
program's RMS against a reference tone once per font and apply a per-program trim, cached next to the font, so
existing `gain(...)` values in your songs still mean roughly the same thing. This is the most "ear" part of the
work; expect to adjust it after you listen.

## 6. Performance and memory

- Memory-mapped samples: no big allocation. A note reads only its own slice.
- Resampling and enveloping are numpy operations on the note's buffer: estimated a few ms for a short note, tens
  of ms for a long pad. Notes are built on worker threads ahead of time (0.6 s), as now, and cached.
- If a font turns out too slow for a dense song, the cache plus a smaller font (or fewer zones) are the levers.

## 7. Risks

1. **Expectations:** FluidR3's strings are modest; the biggest gains are bass, celesta, vibraphone, piano, brass.
2. **Loop artifacts:** a few presets have imperfect loop points and click or buzz when held long.
3. **Changed sound:** turning the font on changes your songs. That is why it is opt-in.
4. **Licence ambiguity:** see section 2; I read the licence texts, not the legal consequences.
5. **Provenance of samples:** FluidR3's Debian file says its source page is gone; MuseScore_General's per-sample
   sources are in a file I have not read; GeneralUser GS's author notes uncertainty.

## 8. Decisions

1. **Which soundfont? DECIDED: FluidR3 GM** (MIT, one apt install). Alternatives that were considered:
   MuseScore_General (MIT, manual download) and GeneralUser GS (custom licence, small).

Still open; unless you say otherwise I will assume my recommendations in 3-5:
2. **Who fetches it?** You place the file, or you allow me to run `sudo apt install fluid-soundfont-gm` in your
   WSL (129 MB download, needs your password, so you would run that line yourself).
3. **Off by default, or on when a font is found?** I recommend off by default (`--soundfont` / `soundfont()`).
4. **Mono first, stereo later?** I recommend mono first.
5. **Drums from the font now or later?** I recommend later.

## 9. Not changed by this plan

The synthesised sounds stay as the fallback and the default. Nothing existing is removed.
