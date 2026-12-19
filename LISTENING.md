# Listening check

Tests catch the causes of harshness that were found before (`tests/test_comfort.py`): distortion from the limiter, a
reverb that rings bright or boosts single tones, aliasing on `saw` and `square`, and instruments silently replaced by a
plain tone. They cannot say that something is comfortable. **Before a release, a person listens.**

Do it on headphones, at the volume you use for commercial music, after playing one commercial track for comparison.

1. `python scripts/listening_set.py after` renders the set (a sustained pad with reverb, sparse piano, music box, saw with violin,
   drums with square). `listen/` is not committed; keep an earlier folder to compare.
2. Listen to each file for at least a minute. Note anything gritty or sandy, metallic ringing, a tone that stands out,
   fatigue or discomfort, and when it happens.
3. Play one of your own songs live in the app and turn the volume and track faders up and down while it plays.
4. If something hurts, stop, and report the file, the time and the words for it. Do not release until it is understood.

Result of the last check (date, who, what was heard): 2026-12-19, the project owner, by ear on headphones. The five files in `listen/after` were comfortable after the level, reverb and brightness fixes.
