import unittest

from plot_handwriting import gcode
from render_gcode import header_air_gap, ink_moves, writing_z_range
from u1_send import parse_gcode


def strokes(source, contact_z=lambda _: 10):
    moves, _ = parse_gcode(source, allow_xyz=True)
    return [(start, end) for _, start, end in
            ink_moves(moves, contact_z, press_depth=1, line_width=(.25, .75),
                      air_gap=header_air_gap(source))]


class RenderGCodeTest(unittest.TestCase):
    def test_clips_diagonal_landing_and_takeoff_at_the_paper(self):
        source = "G90\nG0 Z11 F300\nG0 X0 Y9\nG1 X8 Z9\nG1 X12 Z11\nG0 X20\n"
        self.assertEqual([
            ((4, 9, .25), (8, 9, .75)),
            ((8, 9, .75), (10, 9, .25)),
        ], strokes(source))

    def test_separate_strokes_keep_modal_axes_and_draw_a_stationary_dot(self):
        source = ("G90\nG0 Z12 F300\nG0 X1 Y3\nG1 Z10\nG1 X3 Z9.5\n"
                  "G0 Z12\nG0 X7\nG1 Z9\nG0 Z12\n")
        self.assertEqual([
            ((1, 3, .25), (1, 3, .25)),
            ((1, 3, .25), (3, 3, .50)),
            ((7, 3, .75), (7, 3, .75)),
        ], strokes(source))

    def test_air_headers_restore_the_paper_geometry(self):
        paper = "G90\nG0 Z12 F300\nG0 X1 Y3\nG1 Z10\nG1 X3 Z9.5\n"
        for header in ("; Air test: 5 mm above writing positions.",
                       "; Air test: all Z positions are 5 mm above the writing positions."):
            air = f"{header}\nG90\nG0 Z17 F300\nG0 X1 Y3\nG1 Z15\nG1 X3 Z14.5\n"
            self.assertEqual(strokes(paper), strokes(air))

    def test_handwriting_header_carries_both_z_values(self):
        source = "\n".join(gcode([], 74, 217, (125, 190), 11.06, 11.15, 3, False))
        self.assertEqual((11.06, 11.15), writing_z_range(source, None, None))
        self.assertEqual((11.06, 11.15), writing_z_range(source, 11.06, None))
        self.assertEqual((11.07, 11.16), writing_z_range(source, 11.07, 11.16))
        self.assertEqual((11.06, 11.06), writing_z_range("G90\n", 11.06, None))

    def test_bed_slope_preserves_width_when_z_follows_the_surface(self):
        source = "G90\nG0 Z12 F300\nG0 X1 Y0\nG1 Z9.5\nG1 Y10 Z10.5\n"
        self.assertEqual([
            ((1, 0, .50), (1, 0, .50)),
            ((1, 0, .50), (1, 10, .50)),
        ], strokes(source, contact_z=lambda y: 10 + y / 10))


if __name__ == "__main__":
    unittest.main()
