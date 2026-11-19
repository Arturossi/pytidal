"""The tutorial song from docs/GUIDE.md, part 7.

    python -m pytidal examples/tutorial_song.py --watch --sink audio
    python -m pytidal examples/tutorial_song.py --render tutorial.ogg --cycles 24
"""
setcps(124 / 240)                                   # 124 bpm

# 1. The drums
kick = s("bd*4").gain(0.9).duck(0.7)               # four on the floor; the kick triggers the pump
snare = s("~ sn").gain(0.7).room(0.15)
hats = s("hh*8").gain(rand.range(0.25, 0.55)).pan(0.6)
offbeat = s("~ oh").gain(0.35)
perc = s("rim(3,8,2)").gain(0.4)

# 2. The bass: a saw through a filter that opens on every note
bass = (note("<c2 c2 ab1 bb1>*4").s("saw")
        .lpenv(3).cutoff(250).lpdecay(0.15).gain(0.55).ducked(0.9))

# 3. The harmony: chords, one per bar, with a slow filter sweep and reverb
chords = (note("<[c3,eb3,g3] [c3,eb3,g3] [ab2,c3,eb3] [bb2,d3,f3]>").s("saw")
          .attack(0.05).release(0.6).gain(0.28)
          .cutoff(sine.range(600, 2500).slow(8)).room(0.35).size(0.7).ducked(0.7))

# 4. The melody: notes from a scale, with echo
melody = (n("<0 3 5 7>*2 [2 4] ~").scale("C:minor").add(note(12)).s("tri")
          .off(0.25, lambda p: p.gain(0.5)).gain(0.35).delay(0.35).delaytime(0.1875).room(0.2))

# 5. A riser into the chorus: noise that gets louder and brighter
riser = s("noise").note(0).cutoff(sine.range(300, 6000).slow(4)).gain(0.3).fade_in(4)

# 6. Structure: 4-bar intro, 8-bar verse, 8-bar chorus, 4-bar outro
d1(arrange(("intro", 4, stack(hats, offbeat)),
           ("verse", 8, stack(kick, snare, hats)),
           ("chorus", 8, stack(kick, snare, hats, offbeat, perc)),
           ("outro", 4, stack(kick, hats))))
d2(arrange(("intro", 4, silence), ("verse", 8, bass), ("chorus", 8, bass), ("outro", 4, silence)))
d3(arrange(("intro", 4, chords), ("verse", 8, silence), ("chorus", 8, chords), ("outro", 4, chords.fade_out(4, end=4))))
d4(arrange(("intro", 4, silence), ("verse", 8, silence), ("chorus", 8, melody), ("outro", 4, silence)))
d5(arrange(("intro", 4, silence), ("verse", 8, riser.slow(1)), ("chorus", 8, silence), ("outro", 4, silence)))
