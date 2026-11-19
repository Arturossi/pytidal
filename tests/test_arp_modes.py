"""The arpeggio modes: each is a fixed order of the chord's notes, squeezed into the chord's step."""
import unittest

from pytidal import note


def played(mode, chord="c3,e3,g3,b3,d4"):
    p = note(chord).arp(mode)
    events = sorted((e for e in p.query_arc(0, 1) if e.has_onset()), key=lambda e: e.whole.begin)
    return [e.value["note"] for e in events]


C, E, G, B, D = 48, 52, 55, 59, 62


class ArpModeTests(unittest.TestCase):
    def test_the_original_modes_are_unchanged(self):
        self.assertEqual(played("up"), [C, E, G, B, D])
        self.assertEqual(played("down"), [D, B, G, E, C])
        self.assertEqual(played("updown"), [C, E, G, B, D, B, G, E])
        self.assertEqual(played("downup"), [D, B, G, E, C, E, G, B])

    def test_up_and_down_repeats_the_ends(self):
        self.assertEqual(played("up&down"), [C, E, G, B, D, D, B, G, E, C])
        self.assertEqual(played("down&up"), [D, B, G, E, C, C, E, G, B, D])

    def test_converge_and_its_relatives(self):
        self.assertEqual(played("converge"), [C, D, E, B, G])
        self.assertEqual(played("diverge"), [G, B, E, D, C])
        self.assertEqual(played("disconverge"), [C, D, E, B, G, B, E, D, C])
        self.assertEqual(played("converge", "c3,e3,g3,b3"), [C, B, E, G])

    def test_pinky_modes_return_to_the_top_note(self):
        self.assertEqual(played("pinkyup"), [C, D, E, D, G, D, B, D])
        self.assertEqual(played("pinkyupdown"), [C, D, E, D, G, D, B, D, B, D, G, D, E, D, C, D])

    def test_thumb_modes_return_to_the_bottom_note(self):
        self.assertEqual(played("thumbup"), [C, E, C, G, C, B, C, D])
        self.assertEqual(played("thumbupdown"), [C, E, C, G, C, B, C, D, C, B, C, G, C, E])

    def test_a_single_note_and_two_notes_never_break(self):
        for mode in ("up", "down", "updown", "downup", "up&down", "down&up", "converge", "diverge", "disconverge",
                     "pinkyup", "pinkyupdown", "thumbup", "thumbupdown"):
            self.assertTrue(played(mode, "c3"), mode)
            self.assertTrue(played(mode, "c3,e3"), mode)

    def test_modes_fill_exactly_one_step_and_follow_each_chord(self):
        p = note("<[c3,e3,g3] [d3,f3,a3]>").arp("converge")
        first = sorted((e for e in p.query_arc(0, 1) if e.has_onset()), key=lambda e: e.whole.begin)
        self.assertEqual([e.value["note"] for e in first], [48, 55, 52])
        self.assertEqual(first[-1].whole.end, 1)
        second = sorted((e for e in p.query_arc(1, 2) if e.has_onset()), key=lambda e: e.whole.begin)
        self.assertEqual([e.value["note"] for e in second], [50, 57, 53])

    def test_index_patterns_still_work(self):
        self.assertEqual(played("0 2 4"), [C, G, D])


if __name__ == "__main__":
    unittest.main()

