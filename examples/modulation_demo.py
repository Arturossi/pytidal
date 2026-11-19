# Filter envelopes, LFOs, vibrato, tremolo, auto-pan and a pitch envelope.
#   python -m pytidal examples/modulation_demo.py --watch --sink audio
#   python -m pytidal examples/modulation_demo.py --render modulation_demo.wav --cycles 8

setcps(0.5)

# kick with a pitch drop: starts 18 semitones up and settles in a tenth of a second
kick = s("bd*2 [~ bd]").gain(.9)
zap = note("c2*4").s("sine").penv(18).pdecay(.1).gain(.5).legato(.6)

# acid-style pluck: the filter opens on every note and closes again (filter envelope)
pluck = (note("c2 [c2 c3] eb2 [g2 c2]").s("saw").gain(.35).legato(.7)
         .cutoff(250).lpenv(4).lpdecay(.18).lpsustain(0))

# wobble bass: an LFO moves the cutoff two octaves either side
wobble = (note("<g1 f1>").s("saw").gain(.35).cutoff(400).lplfo(3).lplfodepth(2)
          .room(.2))

# pad: slow tremolo and a drifting auto-pan
pad = (note("<[c3,eb3,g3] [bb2,d3,f3]>").s("tri").gain(.3).attack(.3).release(.8)
       .tremolo(2).tremolodepth(.4).panlfo(.25).pandepth(.8).room(.5))

# lead: a vibrato that rocks the pitch by 40 cents, 5.5 times a second
lead = (n("0 4 7 [4 2]").scale("C:minor").s("tri").gain(.25).legato(.9)
        .vibrato(5.5).vibratodepth(40).delay(.3).delaytime(.375))

d1(stack(kick, zap, pluck, wobble, pad, lead))
