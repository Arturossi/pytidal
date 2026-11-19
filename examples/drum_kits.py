"""The same beat on each General MIDI drum kit of a soundfont, two bars per kit.

    python -m pytidal examples/drum_kits.py --soundfont FluidR3_GM.sf2 --render drum_kits.ogg --cycles 16

Without a soundfont the built-in synth drums play (the kit(...) control is then ignored).
"""
setcps(0.5)

kits = ["standard", "room", "power", "electronic", "808", "jazz", "brush", "orchestra"]

beat = s("bd ~ [~ bd] ~ sn ~ [bd ~] sn, hh*8, ~ ~ ~ ~ ~ ~ ~ oh, ~ lt ~ ~ ~ ~ ~ ~")

# two cycles on each kit in turn
d1(arrange(*[(2, beat.kit(k)) for k in kits]))
d2(note("c2 ~ ~ g1").s("gm_acoustic_bass").slow(2).gain(0.8).room(0.1))
