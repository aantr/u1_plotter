import itertools
from collections import Counter
import json
from pathlib import Path
import random
import unittest
from unittest.mock import Mock, patch
from tempfile import TemporaryDirectory

from handwriting_cursive import CLEAR_FORMS, attach_side_strokes, clears_outlines, join_letters, trace_letter
from plot_handwriting import FONT, compose, gcode
from u1_send import parse_gcode


class HandwritingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.font = json.loads(FONT.read_text(encoding="utf-8"))

    def layout(self, text, *, width=80, **options):
        return list(compose(text, self.font, width, 40, 10, **options))

    def test_all_ordered_pairs_join_in_one_stroke_plus_detached_marks(self):
        alphabet = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"
        rng = random.Random(0)
        for first, second in itertools.product(alphabet, repeat=2):
            word = first + second
            with self.subTest(word=word):
                [(members, paths)] = self.layout(word, rng=rng)
                self.assertEqual(word, "".join(char for char, _ in members))
                self.assertEqual(1 + 2 * word.count("ё") + word.count("й"), len(paths))
                self.assertTrue(all(paths))

    def test_gcode_lifts_only_between_words_and_for_detached_marks(self):
        units = self.layout("мама\nещё мой", rng=random.Random(7))
        program = "\n".join(gcode(units, 105, 125, (80, 40), 9.8, 10.15, 3, False))
        moves, _ = parse_gcode(program, allow_xyz=True)
        moves_between_paths = [move.words for move in moves if set(move.words) == {"Z"}]
        pen_downs = [move for move in moves_between_paths if move["Z"] <= 10.15]
        pen_lifts = [move for move in moves_between_paths if move["Z"] > 10.15]
        self.assertEqual(6, len(pen_downs))
        self.assertEqual(7, len(pen_lifts))

    def test_write_feed_changes_only_ink_strokes(self):
        units = self.layout("мама", rng=random.Random(7))
        args = (units, 105, 125, (80, 40), 9.8, 10.15, 3, False)
        normal, _ = parse_gcode("\n".join(gcode(*args)), allow_xyz=True)
        fast, _ = parse_gcode("\n".join(gcode(*args, write_feed=300)), allow_xyz=True)
        self.assertEqual([move.words for move in normal], [move.words for move in fast])
        self.assertEqual([300 if set(move.words) == set("XYZ") else move.feed for move in normal],
                         [move.feed for move in fast])

    def test_each_letter_occurrence_draws_from_exactly_ten_samples(self):
        rng = Mock()
        rng.randrange.side_effect = range(10)
        [(members, _)] = self.layout("аааааааааа", rng=rng)
        self.assertEqual([("а", index) for index in range(10)], members)
        self.assertEqual([(10,)] * 10, [call.args for call in rng.randrange.call_args_list])

    def test_curated_pool_for_u_uses_ten_distinct_samples(self):
        rng = Mock()
        rng.randrange.side_effect = range(10)
        [(members, _)] = self.layout("уууууууууу", rng=rng)
        self.assertEqual([("у", index) for index in (0, 1, 2, 3, 4, 5, 6, 7, 9, 11)], members)
        self.assertEqual([(10,)] * 10, [call.args for call in rng.randrange.call_args_list])

    def test_abram_only_supplies_missing_glyphs(self):
        test_stroke = [[(0, -2, .5), (1, 0, .5)]]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "abram.json"
            path.write_text(json.dumps({"А": test_stroke, "!": test_stroke}), encoding="utf-8")
            used = Counter()
            with patch("plot_handwriting.ABRAM_FONT", path):
                result = self.layout("А!!", fallback_used=used)
                self.assertEqual(["А", "!", "!"], [members[0][0] for members, _ in result])
                self.assertEqual({"!": 2}, used)
                with self.assertRaisesRegex(ValueError, "и в Abram"):
                    self.layout("☆")

    def test_capitals_and_digits_from_photo_are_available_with_one_scan(self):
        alphabet = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ0123456789"
        for char in alphabet:
            with self.subTest(char=char):
                samples = self.font["glyphs"][char]["variants"]
                fresh = [sample for sample in samples if sample["source"] == "IMG_1763.HEIC"]
                self.assertEqual(1, len(fresh))
                [(members, paths)] = self.layout(char, rng=random.Random(3))
                self.assertEqual(char, members[0][0])
                self.assertEqual(3 if char == "Ё" else 2 if char == "Й" else 1, len(paths))

    def test_capital_word_uses_one_main_stroke_and_detached_marks(self):
        result = self.layout("Год 2026 Ёлка Йод", rng=random.Random(3), width=125)
        by_word = {"".join(char for char, _ in members): paths for members, paths in result}
        self.assertEqual(1, len(by_word["Год"]))
        self.assertEqual(3, len(by_word["Ёлка"]))
        self.assertEqual(2, len(by_word["Йод"]))

    def test_detached_capital_stem_returns_along_its_own_stroke(self):
        bar = [(x, -3, .5) for x in range(4)]
        stem = [(1, y, .5) for y in (0, -1, -2, -2.8)]
        stroke = attach_side_strokes(bar, [stem])
        self.assertIn(stem[0], stroke)
        self.assertTrue(all(x == 1 for x, y, _ in stroke if y > -2.8))

    def test_retouched_letters_keep_scan_dimensions_in_a_word(self):
        for char in CLEAR_FORMS:
            for sample in self.font["glyphs"][char]["variants"]:
                scan = trace_letter(char, sample["strokes"])
                clear = trace_letter(char, sample["strokes"], connected=True)
                self.assertEqual((0, len(clear.body) - 1), (clear.entry, clear.exit))
                for axis in (0, 1):
                    scan_values = [point[axis] for point in scan.body]
                    clear_values = [point[axis] for point in clear.body]
                    self.assertAlmostEqual(max(scan_values) - min(scan_values),
                                           max(clear_values) - min(clear_values))
                self.assertTrue(all(0 <= pressure <= 1 for _, _, pressure in clear.body))

    def test_connected_text_uses_original_word_spacing_and_stays_inside_margin(self):
        first, second = self.layout("мама мама", rng=random.Random(7), margin=2.5)
        first_points = [point for path in first[1] for point in path]
        second_points = [point for path in second[1] for point in path]
        self.assertAlmostEqual(min(x for x, _, _ in first_points), 2.5)
        self.assertGreaterEqual(min(y for _, y, _ in first_points + second_points), 2.5)
        gap = min(x for x, _, _ in second_points) - max(x for x, _, _ in first_points)
        self.assertAlmostEqual(gap, self.font["word_gap"])

    def test_connector_stays_outside_a_loop_near_the_exit(self):
        start = (0, 0, .6)
        entrance = (0, -.75, .6)
        occupied = {0: 0, -1: 1.2}
        following = {-3: (0, .5)}
        left, connector = join_letters(start, entrance, occupied, following, 1.3, .46, None, None)
        self.assertAlmostEqual(left, 1.66)
        self.assertEqual(connector[-1], (left, *entrance[1:]))
        self.assertTrue(clears_outlines(connector, occupied, following, left))
        self.assertEqual([x for x, _, _ in connector], sorted(x for x, _, _ in connector))

    def test_default_line_centers_follow_every_other_cell(self):
        [(first, a), (second, b), (third, c)] = compose(
            "мама\nмама\nмама", self.font, 80, 40, self.font["line_step"], rng=random.Random(71),
            cycle=True,
        )
        self.assertEqual(len(first), len(second))
        self.assertEqual(len(second), len(third))
        center = self.font["body_center_above_baseline"]
        rows = [max(y for _, y, _ in paths[0]) - center for paths in (a, b, c)]
        self.assertAlmostEqual(rows[0] % 5, 2.5)
        self.assertAlmostEqual(rows[1] - rows[0], 10)
        self.assertAlmostEqual(rows[2] - rows[1], 10)

    def test_seed_reproduces_samples_and_geometry_across_wraps(self):
        text = "бобр подъём объём"
        one = self.layout(text, width=25, rng=random.Random(101))
        two = self.layout(text, width=25, rng=random.Random(101))
        self.assertEqual(one, two)
        self.assertGreater(min(y for _, y, _ in one[-1][1][0]), 10)


if __name__ == "__main__":
    unittest.main()
