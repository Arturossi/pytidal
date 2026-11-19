# The ballad split into one track per instrument, for stems.
#   python -m pytidal examples/ballad_tracks.py --stems stems --cycles 40 --loop
#   python -m pytidal examples/ballad_tracks.py --render ballad_loop.wav --stems stems --cycles 40 --loop --float
#   python -m pytidal examples/ballad_tracks.py --stems stems --section b --loop      # just the B section, as a loop
# Run from the project folder. Stems add up to the full mix (the soft limiter is only on the full mix).
# While it plays you can jump around: goto("b")   loop("a")   unloop()   sections()   where()

from pathlib import Path
exec(Path("examples/ballad.py").read_text(encoding="utf-8"))   # defines the parts (pad, arp, bass_a, ...)

# every track uses the same named sections as the ballad: intro 4, a 8, a2 8, b 8, return 8, outro 4
d1(arrange(                                       # pads
    ("intro", 4, stack(pad(prog_a, .5, 0, .6), prime)), ("a", 8, pad(prog_a)), ("a2", 8, pad(prog_c)),
    ("b", 8, pad(prog_b)), ("return", 8, pad(prog_a)), ("outro", 4, pad(prog_a, .4))))

d2(arrange(                                       # celesta arpeggios (+ the intro bell arp)
    ("intro", 4, stack(bell_arp(prog_a), arp(prog_a, 0, 0, .15))), ("a", 8, arp(prog_a)), ("a2", 8, arp(prog_c)),
    ("b", 8, arp(prog_b).slow(2)), ("return", 8, arp(prog_a)), ("outro", 4, arp(prog_a).slow(2).gain(.2))))

d3(arrange(                                       # bass
    ("intro", 4, silence), ("a", 8, bass_a), ("a2", 8, bass_c), ("b", 8, bass_b), ("return", 8, bass_a),
    ("outro", 4, silence)))

d4(arrange(                                       # cello
    ("intro", 4, silence), ("a", 8, cello_a), ("a2", 8, cello_c), ("b", 8, cello_b), ("return", 8, cello_a),
    ("outro", 4, cello_a.gain(.18))))

d5(arrange(                                       # violin
    ("intro", 4, silence), ("a", 8, violin_a.mask("<0 0 0 0 1 1 1 1>")), ("a2", 8, violin_c), ("b", 8, violin_b),
    ("return", 8, violin_a.gain(.34)), ("outro", 4, silence)))

d6(arrange(                                       # melody, stabs and shaker
    ("intro", 4, silence), ("a", 8, lead_a1), ("a2", 8, stack(lead_a2, stab(prog_c))),
    ("b", 8, stack(lead_b.gain(.18), stab(prog_b), shaker)), ("return", 8, lead_a1.degrade_by(.2)),
    ("outro", 4, silence)))

d7(arrange(                                       # choir
    ("intro", 4, silence), ("a", 8, silence), ("a2", 8, silence), ("b", 8, choir(prog_b)),
    ("return", 8, choir(prog_a).gain(.12)), ("outro", 4, silence)))
