# Run live:   python -m pytidal examples/song.py --watch --sink audio     (needs: pip install sounddevice)
#             python -m pytidal examples/song.py --watch --sink osc       (SuperDirt running)
#             python -m pytidal examples/song.py                          (just print the events)
# Edit and save the file while it runs: the patterns are swapped in on the next cycle.

cps(0.5)

d1(s("bd*2 [~ bd] bd(3,8)").gain(0.9))
d2(s("~ sn").every(4, lambda p: p.fast(2)))
d3(s("hh*8").gain(sine.range(0.3, 0.8).segment(8)).degrade_by(0.2))
d4(note("<c2 c2 ef2 g1>").s("saw").cutoff(600).legato(0.8))
d5(n("0 [2 4] 7 <9 11>").scale("C:minor").s("tri").off(0.125, lambda p: p.add(note(7))).gain(0.5))
