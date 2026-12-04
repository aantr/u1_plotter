import itertools
import json
import random
import unittest
from unittest.mock import Mock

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

    def test_each_letter_occurrence_draws_from_exactly_ten_samples(self):
        rng = Mock()
        rng.randrange.side_effect = range(10)
        [(members, _)] = self.layout("аааааааааа", rng=rng)
        self.assertEqual([("а", index) for index in range(10)], members)
        self.assertEqual([(10,)] * 10, [call.args for call in rng.randrange.call_args_list])

    def test_seed_reproduces_samples_and_geometry_across_wraps(self):
        text = "бобр подъём объём"
        one = self.layout(text, width=25, rng=random.Random(101))
        two = self.layout(text, width=25, rng=random.Random(101))
        self.assertEqual(one, two)
        self.assertGreater(min(y for _, y, _ in one[-1][1][0]), 10)


if __name__ == "__main__":
    unittest.main()
