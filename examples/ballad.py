# Port of a Strudel song to pytidal.
#   play:    python -m pytidal examples/ballad.py --watch --sink audio
#   render:  python -m pytidal examples/ballad.py --render ballad.wav --cycles 40
#
# Sounds named gm_* are approximated by the built-in synth (no soundfont samples).

setcps(70 / 60 / 4)   # 70 BPM, 1 cycle = 1 bar

# chord progressions, written as real (double-quoted) patterns, one chord per bar
# D9=[d3,f#3,a3,c#4,e4]  Bm9=[b2,d3,f#3,a3,c#4]  G9=[g2,b2,d3,f#3,a3]  As=[a2,d3,e3,g3]  A=[a2,e3,a3,c#4]
# Em9=[e3,g3,b3,d4,f#4]  F7=[f#3,a3,c#4,e4]  E7s=[e3,a3,b3,d4]  Gm7=[g2,a#2,d3,f3]  Bs=[b2,e3,f#3,a3]
prog_a = "<[d3,f#3,a3,c#4,e4] [b2,d3,f#3,a3,c#4] [g2,b2,d3,f#3,a3] [a2,d3,e3,g3] [d3,f#3,a3,c#4,e4] [b2,d3,f#3,a3,c#4] [e3,g3,b3,d4,f#4] [a2,e3,a3,c#4]>"
prog_c = "<[d3,f#3,a3,c#4,e4] [f#3,a3,c#4,e4] [b2,d3,f#3,a3,c#4] [e3,a3,b3,d4] [g2,b2,d3,f#3,a3] [g2,a#2,d3,f3] [d3,f#3,a3,c#4,e4] [a2,e3,a3,c#4]>"
prog_b = "<[g2,b2,d3,f#3,a3] [e3,g3,b3,d4,f#4] [d3,f#3,a3,c#4,e4] [a2,d3,e3,g3] [g2,b2,d3,f#3,a3] [b2,e3,f#3,a3] [b2,d3,f#3,a3,c#4] [a2,e3,a3,c#4]>"

# arpeggio changes shape every bar. r = reverb, d = delay (0 = dry), g = loudness
arp_shape = "<[0 1 2 3 2 1 2 1] [0 2 1 3 2 1 3 2] [3 2 1 0 1 2 1 2] [0 1 2 3 3 2 1 0]>"


def arp(p, r=.6, d=.3, g=.3):
    return (note(p).arp(arp_shape)
            .s("gm_celesta").gain(g).room(r).delay(d)
            .degrade_by(.15).rarely(lambda x: x.add(note(12)))
            .pan(sine.range(.3, .7).slow(8)))


# intro-only bell arp from a built-in synth: dry, very soft, rounded
def bell_arp(p):
    return (note(p).arp(arp_shape)
            .s("sine").fm(.8).fmh(4).attack(.03).decay(.5).sustain(0).release(.3)
            .lpf(2500).gain(.04).pan(sine.range(.3, .7).slow(8)))


# pad: built-in synths, a darker and gentler sawtooth (less buzz).
# k = loudness multiplier, r = reverb, a = attack (fade-in) time
def pad(p, k=.7, r=.6, a=.08):
    return stack(
        note(p).s("sawtooth").lpf(900).gain(.12 * k),
        note(p).s("triangle").gain(.26 * k),
    ).attack(a).release(1).room(r)


# reverb warm-up: one inaudible note with reverb at bar 3 of the intro
prime = note("c4 ~ ~ ~").s("sine").gain(.001).room(.6).mask("<0 0 1 0>")


# choir "aah" layer: warmth for the later sections
def choir(p):
    return (note(p).s("gm_choir_aahs").gain(.18)
            .attack(.5).release(1.2).lpf(2000).room(.85))


# soft off-beat chord stabs
def stab(p):
    return (note(p).struct("~ ~ x ~ ~ ~ x ~")
            .s("gm_glockenspiel").gain(.13).room(.6).delay(.2).pan(.65))


# bass: roots follow each progression (soft: low gain, dark filter)
bass_a = (note("<d2 b1 g1 a1 d2 b1 e2 a1>").struct("x ~ ~ x ~ ~ x ~")
          .s("gm_acoustic_bass").gain(.3).lpf(600))
bass_c = (note("<d2 f#2 b1 e2 g1 g1 d2 a1>").struct("x ~ ~ x ~ x ~ ~")
          .s("gm_acoustic_bass").gain(.3).lpf(600))
bass_b = (note("<g1 e2 d2 a1 g1 b1 e2 a1>").struct("x ~ x ~ ~ x ~ ~")
          .s("gm_acoustic_bass").gain(.3).lpf(600))


# cello: one long note per bar, always a chord root (an octave above the bass)
def cello(pat):
    return pat.s("gm_cello").gain(.3).attack(.25).release(.8).room(.7)


cello_a = cello(note("<d3 b2 g2 a2 d3 b2 e3 a2>"))
cello_c = cello(note("<d3 f#3 b2 e3 g2 g2 d3 a2>"))
cello_b = cello(note("<g2 e3 d3 a2 g2 b2 b2 a2>"))


# violin: long singing phrases, every note is a tone of the chord under it
def violin(pat):
    return (pat.scale("D5:major").s("gm_violin")
            .attack(.12).release(.7).gain(.4).room(.75).lpf(5000))


violin_a = violin(n("<[4 ~ ~ ~ 2 ~ 0 ~] [2 ~ ~ ~ 5 ~ 4 ~] [3 ~ ~ ~ 5 ~ 7 ~] [4 ~ ~ ~ ~ ~ 3 ~] [7 ~ ~ 6 ~ ~ 4 ~] [5 ~ ~ ~ 4 ~ 2 ~] [1 ~ ~ ~ 3 ~ 5 ~] [6 ~ ~ ~ ~ ~ ~ ~]>"))
violin_c = violin(n("<[7 ~ ~ ~ 4 ~ 2 ~] [2 ~ ~ ~ 4 ~ 6 ~] [5 ~ ~ ~ 7 ~ 9 ~] [8 ~ ~ ~ 7 ~ 5 ~] [7 ~ ~ ~ 5 ~ 3 ~] [7 ~ ~ ~ ~ ~ ~ ~] [4 ~ ~ 2 ~ ~ 4 ~] [6 ~ ~ ~ 4 ~ ~ ~]>"))
violin_b = violin(n("<[5 ~ ~ ~ 7 ~ 5 ~] [4 ~ ~ ~ 5 ~ ~ ~] [2 ~ ~ ~ 4 ~ 2 ~] [1 ~ ~ ~ ~ ~ ~ ~] [5 ~ ~ ~ 7 ~ 9 ~] [8 ~ ~ ~ 7 ~ ~ ~] [5 ~ ~ 4 ~ ~ 2 ~] [4 ~ ~ ~ ~ ~ ~ ~]>"))

# melodies: re-written so they no longer clash with the violin or with the chords
# (no notes a tone / semitone away from a sounding violin note; Gm7 bar uses only notes that fit Gm7)
lead_a1 = (n("<[~ 4 ~ ~ 4 ~ 2 ~] [~ 2 ~ 4 2 ~ 1 ~] [~ 5 ~ ~ 7 ~ 5 ~] [~ 4 ~ ~ 1 ~ ~ ~] [~ 4 ~ ~ 4 ~ 2 ~] [~ 1 ~ 2 4 ~ 2 ~] [~ 4 ~ ~ 5 ~ ~ ~] [2 ~ ~ ~ ~ ~ ~ ~]>")
           .scale("D5:major").s("gm_celesta").gain(.35).room(.7))
lead_a2 = (n("<[2 ~ 4 ~ ~ ~ 7 ~] [~ 5 4 ~ 2 ~ ~ 1] [~ ~ 2 ~ 5 ~ 4 ~] [~ ~ ~ ~ 2 ~ ~ ~] [4 ~ 5 ~ 7 ~ ~ ~] [~ 7 ~ 4 ~ 3 ~ ~] [~ 4 ~ 2 4 ~ 2 ~] [4 ~ ~ ~ ~ ~ ~ ~]>")
           .scale("D5:major").s("gm_celesta").gain(.33).room(.7))
lead_b = (n("<[~ ~ 7 ~ 9 ~ 7 ~] [~ ~ ~ 4 ~ ~ 2 ~] [~ 4 ~ 5 ~ 7 ~ ~] [~ ~ ~ ~ 4 ~ ~ ~] [~ ~ 7 ~ 9 ~ 11 ~] [~ ~ ~ ~ ~ 5 ~ ~] [~ ~ ~ ~ 7 ~ 5 ~] [4 ~ ~ ~ ~ ~ ~ ~]>")
          .scale("D5:major").s("gm_vibraphone").gain(.3).room(.8).delay(.25))

# shaker from noise (no sample needed)
shaker = s("~ white ~ white*2").decay(.04).sustain(0).hpf(7000).gain(.12).room(.3)

d1(arrange(
    # intro: soft, dry, slow fade-in
    ("intro", 4, stack(pad(prog_a, .5, 0, .6), bell_arp(prog_a), arp(prog_a, 0, 0, .15), prime)),
    # A: bass and cello come in, violin joins at bar 5
    ("a", 8, stack(pad(prog_a), arp(prog_a), bass_a, lead_a1, cello_a,
              violin_a.mask("<0 0 0 0 1 1 1 1>"))),
    # A2: cello + violin
    ("a2", 8, stack(pad(prog_c), arp(prog_c), bass_c, lead_a2, stab(prog_c), cello_c, violin_c)),
    # B: violin carries the melody
    ("b", 8, stack(pad(prog_b), choir(prog_b), arp(prog_b).slow(2), bass_b, lead_b.gain(.18),
              stab(prog_b), shaker, cello_b, violin_b)),
    # return: violin + cello under the theme
    ("return", 8, stack(pad(prog_a), choir(prog_a).gain(.12), arp(prog_a), bass_a, lead_a1.degrade_by(.2),
              cello_a, violin_a.gain(.34))),
    # outro: everything fades
    ("outro", 4, stack(pad(prog_a, .4), arp(prog_a).slow(2).gain(.2), cello_a.gain(.18))),
))
