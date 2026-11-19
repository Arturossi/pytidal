# The ballad with bars 24-32 played backwards (notes in reverse order, each note's sound reversed too).
# Run from the project folder:
#   python -m pytidal examples/ballad_rev.py --render ballad_rev.wav --cycles 40
#   python -m pytidal examples/ballad_rev.py --watch --sink audio

from pathlib import Path
exec(Path("examples/ballad.py").read_text(encoding="utf-8"))

song = scheduler.patterns["d1"]
d1(song.rev_range(24, 32, sound=True, every=40))   # every=40: also on each loop of the 40-bar song
