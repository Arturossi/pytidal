# Chorus, phaser, vowel filter and sidechain ducking.
#   python -m pytidal examples/effects_demo.py --watch --sink audio
#   python -m pytidal examples/effects_demo.py --render effects_demo.wav --cycles 8

setcps(0.5)

# a ghost kick: gain(0) makes it silent, .duck() makes everything marked .ducked() dip on every beat
ghost = s("bd*4").gain(0).duck(.85).duckrelease(.3)
kick = s("bd*4").gain(.9)

# pad: wide (chorus), dips on the beat (sidechain), long soft reverb
pad = (note("<[d3,f#3,a3,c#4] [b2,d3,f#3,a3]>").s("sawtooth").lpf(1200).gain(.25)
       .attack(.2).release(.8).chorus(.7).chorusrate(.5)
       .room(.6).size(.8).ducked(1))

# lead: a sweeping phaser on a saw
lead = (n("0 2 4 7 4 2").scale("D4:major").s("saw").lpf(2500).gain(.2)
        .phaser(.25).phaserdepth(.9).phasercenter(900).phasersweep(1400)
        .delay(.3).delaytime(.375))

# "ooh-ah" voice: noise through the vowel filter, changing vowel each bar
voice = (note("<d4 a3>").s("saw").vowel("<a o u i>").gain(.25).attack(.1).release(.5)
         .room(.5).ducked(.6))

d1(stack(ghost, kick, pad, lead, voice))
