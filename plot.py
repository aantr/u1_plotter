#!/usr/bin/env python3
"""Make cold plotting G-code for a prepared Snapmaker U1."""

import argparse
import math
from pathlib import Path
import unicodedata


# Each pair is an XY vertex on the glyph's grid. A slash lifts the pen.
# Glyph coordinates increase down the page, while printer Y increases away from the door.
GLYPHS = {
    "A": "08 30 68 / 16 56",
    "B": "08 00 40 61 63 44 04 / 44 65 67 48 08",
    "C": "61 50 10 02 06 18 58 67",
    "D": "08 00 40 62 66 48 08",
    "E": "60 00 08 68 / 04 54",
    "F": "60 00 08 / 04 54",
    "G": "61 50 10 02 06 18 58 66 64 34",
    "H": "00 08 / 60 68 / 04 64",
    "I": "00 40 / 20 28 / 08 48",
    "J": "60 66 58 28 06",
    "K": "00 08 / 60 04 68",
    "L": "00 08 68",
    "M": "08 00 34 60 68",
    "N": "08 00 68 60",
    "O": "10 50 62 66 58 18 06 02 10",
    "P": "08 00 40 61 63 44 04",
    "Q": "10 50 62 66 58 18 06 02 10 / 45 69",
    "R": "08 00 40 61 63 44 04 / 34 68",
    "S": "61 50 10 01 03 14 54 65 67 58 18 07",
    "T": "00 60 / 30 38",
    "U": "00 06 18 58 66 60",
    "V": "00 38 60",
    "W": "00 28 44 68 80",
    "X": "00 68 / 60 08",
    "Y": "00 34 60 / 34 38",
    "Z": "00 60 08 68",
    "Б": "60 00 08 48 67 65 44 04",
    "Г": "08 00 60",
    "Д": "09 07 87 89 / 17 35 40 70 77",
    "Ж": "00 44 08 / 40 48 / 80 44 88",
    "З": "01 20 50 61 63 44 24 / 44 65 67 58 18 07",
    "И": "00 08 60 68",
    "Й": "02 08 62 68 / 20 31 41 50",
    "Л": "08 18 27 40 60 68",
    "П": "08 00 60 68",
    "У": "00 35 / 60 28 08",
    "Ф": "40 48 / 22 62 73 75 66 26 15 13 22",
    "Ц": "00 08 68 60 / 68 78 79",
    "Ч": "00 03 14 54 63 / 60 68",
    "Ш": "00 08 88 80 / 40 48",
    "Щ": "00 08 88 80 / 40 48 / 88 98 99",
    "Ъ": "00 20 28 58 77 75 64 24",
    "Ы": "00 08 38 57 55 44 04 / 70 78",
    "Ь": "00 08 48 67 65 44 04",
    "Э": "01 10 50 62 66 58 18 07 / 64 24",
    "Ю": "00 08 / 04 34 / 42 50 70 82 86 78 58 46 42",
    "Я": "68 60 20 01 03 24 64 / 34 08",
    "Ё": "62 02 08 68 / 05 55 / 20 30 / 40 50",
    "0": "20 40 62 66 48 28 06 02 20",
    "1": "02 20 28 / 08 48",
    "2": "01 20 50 61 63 08 68",
    "3": "00 60 34 54 65 67 58 18 07",
    "4": "40 06 66 / 40 48",
    "5": "60 00 04 44 65 67 48 18 07",
    "6": "61 40 20 02 06 28 48 67 65 44 24 05",
    "7": "00 60 28",
    "8": "20 40 61 63 44 24 03 01 20 / 24 05 07 28 48 67 65 44",
    "9": "07 28 48 66 62 40 20 01 03 24 44 63",
    ".": "07 17",
    ",": "17 09",
    "!": "00 05 / 07 08",
    "?": "01 10 40 51 53 35 / 37 38",
    ":": "02 12 / 07 17",
    "-": "04 44",
    "/": "08 60",
    "(": "20 02 06 28",
    ")": "00 22 26 08",
}
GLYPHS.update({letter: GLYPHS[twin] for letter, twin in zip("АВЕКМНОРСТХ", "ABEKMHOPCTX")})


def text_strokes(content, x, y, height):
    scale = height / 8
    for row, line in enumerate(unicodedata.normalize("NFC", content).upper().expandtabs(4).splitlines()):
        offset = 0
        for char in line:
            if char == " ":
                offset += 4
                continue
            if char not in GLYPHS:
                raise ValueError(f"неподдерживаемый символ {char!r}, строка {row + 1}")
            right = 0
            for stroke in GLYPHS[char].split(" / "):
                vertices = [(int(pair[0]), int(pair[1])) for pair in stroke.split()]
                right = max(right, max(px for px, _ in vertices))
                yield [
                    (x + (offset + px) * scale, y - (row * 12 + py) * scale)
                    for px, py in vertices
                ]
            offset += right + 2


def test_strokes(x, y):
    return [
        [(x, y), (x + 20, y)],
        [(x + 27, y - 6), (x + 47, y - 6)],
    ]


def gcode(strokes, z_down, lift, dry_run, *, height_at_y=None):
    air_gap = 5 if dry_run else 0
    if height_at_y is None:
        z_down = round(z_down + air_gap, 3)
        z_up = round(z_down + lift, 3)
    else:
        z_up = max(height_at_y(round(y, 3)) for path in strokes for _, y in path) + lift + air_gap
    yield "; U1 cold plot. Home with a stock head and set the pen before running."
    if dry_run:
        yield "; Air test: all Z positions are 5 mm above the writing positions."
    yield "G90"
    yield f"G1 Z{z_up:.3f} F300"
    for path in strokes:
        start, *rest = path
        yield f"G1 X{start[0]:.3f} Y{start[1]:.3f} F1500"
        start_z = z_down if height_at_y is None else height_at_y(round(start[1], 3)) + air_gap
        yield f"G1 Z{start_z:.3f} F240"
        for x, y in rest:
            if height_at_y is None:
                yield f"G1 X{x:.3f} Y{y:.3f} F900"
            else:
                z = height_at_y(round(y, 3)) + air_gap
                yield f"G1 X{x:.3f} Y{y:.3f} Z{z:.3f} F240"
        yield f"G1 Z{z_up:.3f} F300"
    yield "M400"


def writing_height(touches, press_depth):
    (y_min, z_min), (y_max, z_max) = sorted(touches)
    if not all(map(math.isfinite, (y_min, z_min, y_max, z_max))) or not y_min < y_max:
        raise ValueError("измерь касание в двух точках с разными конечными Y")
    if not math.isfinite(y_max - y_min):
        raise ValueError("расстояние между измерениями должно быть конечным")
    if not all(2 <= z - press_depth <= 30 for z in (z_min, z_max)):
        raise ValueError("рабочий Z после вычитания поправки нажима должен быть в пределах 2–30 мм")

    def at_y(y):
        if not y_min <= y <= y_max:
            raise ValueError(f"Y{y:.3f} вне измеренного участка [{y_min:g}, {y_max:g}] мм")
        return z_min + (z_max - z_min) * ((y - y_min) / (y_max - y_min)) - press_depth

    return at_y


def writing_limits(x, y, width, length):
    return {"X": (x, x + width), "Y": (y - length, y)}


def rectangle_strokes(limits):
    left, right = limits["X"]
    bottom, top = limits["Y"]
    if round(left, 3) == round(right, 3) or round(bottom, 3) == round(top, 3):
        raise ValueError("прямоугольник слишком мал для точности G-code 0,001 мм")
    top_left = (left, top)
    top_right = (right, top)
    bottom_right = (right, bottom)
    bottom_left = (left, bottom)
    return [
        [top_left, top_right, bottom_right, bottom_left, top_left],
        [top_left, bottom_right],
        [top_right, bottom_left],
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--test", action="store_true", help="two separate strokes")
    source.add_argument("--rectangle", action="store_true", help="outline and two diagonals spanning --area")
    source.add_argument("--text", help="single-line text in Cyrillic or Latin capitals")
    source.add_argument("--text-file", type=Path, help="UTF-8 text, one line per row")
    source.add_argument("--image", type=Path, help="dark strokes on a light or transparent background")
    parser.add_argument("--threshold", type=int, help="image pixels darker than this value are ink (default: 160)")
    parser.add_argument("--join-box", action="append", type=int, nargs=5, default=[],
                        metavar=("LEFT", "TOP", "RIGHT", "BOTTOM", "STROKES"),
                        help="join image strokes inside this pixel box until at most STROKES remain (repeatable)")
    parser.add_argument("--x", type=float, default=105, help="carriage X at top left, mm")
    parser.add_argument("--y", type=float, default=125, help="carriage Y at top left, mm")
    parser.add_argument("--area", type=float, nargs=2, metavar=("WIDTH", "LENGTH"),
                        help="writing area from X,Y, width to the right and length toward the door (mm)")
    parser.add_argument("--height", type=float, default=7, help="letter height, mm")
    z_mode = parser.add_mutually_exclusive_group(required=True)
    z_mode.add_argument("--z-down", type=float, help="measured writing Z, mm")
    z_mode.add_argument("--y-touch", type=float, nargs=2, action="append", metavar=("Y", "Z"),
                        help="first paper contact at G-code Y and Z (specify twice)")
    parser.add_argument("--press-depth", type=float, help="subtract this measured pressure adjustment from contact Z, mm")
    parser.add_argument("--lift", type=float, default=3, help="Z increase between strokes, mm")
    parser.add_argument("--dry-run", action="store_true", help="write a file moving 5 mm higher in Z")
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()
    if not all(math.isfinite(v) for v in (args.x, args.y, args.lift, args.height)):
        parser.error("координаты и размеры должны быть конечными числами")
    if not (1 <= args.lift <= 10 and 2 <= args.height <= 35):
        parser.error("укажите подъём 1–10 мм и высоту букв 2–35 мм")
    if args.z_down is not None and not 2 <= args.z_down <= 30:
        parser.error("укажите рабочий Z 2–30 мм")
    if args.y_touch is not None:
        if len(args.y_touch) != 2 or args.press_depth is None or not 0 <= args.press_depth < math.inf:
            parser.error("укажите две пары --y-touch Y Z и неотрицательную поправку --press-depth")
    elif args.press_depth is not None:
        parser.error("--press-depth применяется с --y-touch")
    if args.rectangle and args.area is None:
        parser.error("для --rectangle нужна --area WIDTH LENGTH из PLOT_AREA")
    if args.image and args.area is None:
        parser.error("для --image нужна --area WIDTH LENGTH из PLOT_AREA")
    if args.threshold is not None and (args.image is None or not 1 <= args.threshold <= 255):
        parser.error("--threshold принимает число 1–255 и применяется с --image")
    if args.join_box and args.image is None:
        parser.error("--join-box применяется с --image")
    if args.area is not None:
        if not all(math.isfinite(size) and size > 0 for size in args.area):
            parser.error("ширина и длина рабочей области должны быть положительными конечными числами")
        limits = writing_limits(args.x, args.y, *args.area)
        if not all(math.isfinite(edge) for bounds in limits.values() for edge in bounds):
            parser.error("границы рабочей области должны быть конечными числами")
    else:
        limits = {"X": (30, 240), "Y": (45, 205)}
    try:
        if args.test:
            strokes = test_strokes(args.x, args.y)
        elif args.rectangle:
            strokes = rectangle_strokes(limits)
        elif args.image:
            from plot_image import image_strokes

            strokes = image_strokes(args.image, limits, threshold=args.threshold or 160, join_boxes=args.join_box)
        else:
            content = args.text_file.read_text(encoding="utf-8-sig") if args.text_file else args.text
            strokes = list(text_strokes(content, args.x, args.y, args.height))
        if not strokes:
            raise ValueError("рисунок пуст")
        points = [point for path in strokes for point in path]
        x_min, x_max = limits["X"]
        y_min, y_max = limits["Y"]
        if not all(x_min <= x <= x_max and y_min <= y <= y_max for x, y in points):
            raise ValueError(f"траектория каретки выходит за X {x_min:g}–{x_max:g} мм или Y {y_min:g}–{y_max:g} мм")
        if args.image and not all(x_min <= round(x, 3) <= x_max and y_min <= round(y, 3) <= y_max
                                  for x, y in points):
            raise ValueError("после округления до 0,001 мм траектория выходит за рабочую область")
        height_at_y = None
        if args.y_touch is not None:
            height_at_y = writing_height(args.y_touch, args.press_depth)
            heights = [height_at_y(round(y, 3)) for _, y in points]
        data = "\n".join(gcode(strokes, args.z_down, args.lift, args.dry_run, height_at_y=height_at_y)) + "\n"
        args.output.write_text(data, encoding="ascii")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(
        f"{args.output} | штрихи {len(strokes)} | "
        f"X {min(x for x, _ in points):.1f}–{max(x for x, _ in points):.1f} | "
        f"Y {min(y for _, y in points):.1f}–{max(y for _, y in points):.1f}"
    )
    if height_at_y is not None:
        print(f"Рабочий Z {min(heights):.3f}–{max(heights):.3f} | отправка с --allow-xyz")


if __name__ == "__main__":
    main()
