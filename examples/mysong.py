# python -m pytidal examples/mysong.py --watch --sink audio
# Edit and save while it plays.

cps(0.55)

drums  = s("bd*2 [~ bd] bd(3,8), ~ sn, hh*8").gain(0.9)
bass   = note("<c2 c2 ef2 g1>").s("saw").cutoff(500).legato(0.8)
melody = n("0 [2 4] 7 <9 11>").scale("C:minor").s("tri").gain(0.5)


def arrange(*sections):
    """(cycles, pattern) pairs played one after another, then looping."""
    return cat(*[p for n_cycles, p in sections for _ in range(n_cycles)])


d1(arrange((8, drums.degrade_by(0.3)), (8, drums), (4, silence)))
d2(arrange((4, silence), (12, bass)))
d3(arrange((8, silence), (8, melody.off(0.125, lambda p: p.add(7)))))
