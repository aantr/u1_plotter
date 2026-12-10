#!/usr/bin/env python3
"""Compose your scanned Cyrillic handwriting into cold-plot G-code for U1."""

import argparse
from collections import Counter
from itertools import groupby
import json
import math
from pathlib import Path
import random
import sys
import unicodedata

from handwriting_cursive import word_strokes
from plot import writing_limits


FONT = Path(__file__).with_name("handwriting") / "glyphs.json"
ABRAM_FONT = FONT.with_name("abram-strokes.json")


def layout_token(symbols, gap, x_scale, fallback_chars=()):
    """Group consecutive letters into words and leave punctuation independent."""
    units = []
    cursor = 0.0
    for is_word, group in groupby(symbols, key=lambda symbol: symbol[0].isalpha()):
        if is_word:
            word = list(group)
            groups = [(word, word_strokes(word, gap, x_scale, fallback_chars=fallback_chars))]
        else:
            groups = [([symbol], symbol[2]) for symbol in group]
        for members, paths in groups:
            left = min(x for path in paths for x, _, _ in path)
            right = max(x for path in paths for x, _, _ in path)
            placed = [[(x - left + cursor, y, p) for x, y, p in path] for path in paths]
            units.append(([(char, index) for char, index, _ in members], placed))
            cursor += right - left + gap
    return units, cursor - gap


def compose(content, font, width, length, line_step, *, rng=None, cycle=False, variant=None,
            margin=0, fallback_used=None):
    width -= 2 * margin
    length -= 2 * margin
    glyphs = font["glyphs"]
    x_scale = font.get("cursive_x_scale", 1.0)
    sample_limit = font.get("random_sample_limit", 10)
    rng = random.Random() if rng is None else rng
    occurrences = Counter()
    fallback = None
    fallback_used = Counter() if fallback_used is None else fallback_used
    rows = [[]]
    used_width = 0.0
    lines = unicodedata.normalize("NFC", content).expandtabs(4).split("\n")
    for line_number, line in enumerate(lines, 1):
        if line_number > 1:
            rows.append([])
            used_width = 0.0
        for token in line.split():
            symbols = []
            for char in token:
                if char not in glyphs or not glyphs[char]["variants"]:
                    label = f"строка {line_number}: символ {char!r} (U+{ord(char):04X})"
                    if fallback is None:
                        try:
                            fallback = json.loads(ABRAM_FONT.read_text(encoding="utf-8"))
                        except FileNotFoundError as error:
                            raise ValueError(f"{label} требует Abram. Подготовь его через build_abram.py") from error
                    if char not in fallback:
                        raise ValueError(f"{label} отсутствует и в библиотеке почерка, и в Abram")
                    if variant not in (None, 1):
                        raise ValueError(f"для {char!r} в Abram доступен только образец 1")
                    fallback_used[char] += 1
                    symbols.append((char, 0, fallback[char]))
                    continue
                glyph = glyphs[char]
                count = len(glyph["variants"])
                index = glyph["preferred"]
                if variant is not None:
                    if not 1 <= variant <= count:
                        raise ValueError(f"для {char!r} укажи номер образца от 1 до {count}")
                    index = variant - 1
                elif cycle:
                    index = occurrences[char] % count
                elif char.isalpha():
                    pool = glyph.get("random_pool", range(min(count, sample_limit)))
                    index = pool[rng.randrange(len(pool))]
                sample = glyph["variants"][index]
                symbols.append((char, index, sample["strokes"]))
                occurrences[char] += 1
            units, token_width = layout_token(symbols, font["letter_gap"], x_scale, fallback_used)
            if token_width > width:
                raise ValueError(f"строка {line_number}: фрагмент {token!r} шире поля {width:g} мм")
            space = font["word_gap"] if rows[-1] else 0
            if rows[-1] and used_width + space + token_width > width:
                rows.append([])
                used_width = 0.0
                space = 0
            start = used_width + space
            rows[-1].extend((members, start, paths) for members, paths in units)
            used_width = start + token_width

    if not any(rows):
        raise ValueError("текст пуст")
    # Apply one vertical offset to the entire layout, including raised marks.
    top = min(row * line_step + y
              for row, items in enumerate(rows) for _, _, strokes in items
              for stroke in strokes for _, y, _ in stroke)
    origin = min(0, top)
    grid = font["grid_mm"]
    if "body_center_above_baseline" in font and line_step == 2 * grid:
        # With the field's top edge on a grid line, put the text's midline in a cell.
        center = margin - origin - font["body_center_above_baseline"]
        row_center = grid * (math.ceil((center - grid / 2) / grid - 1e-12) + .5)
        origin -= row_center - center
    for row, items in enumerate(rows):
        for members, left, strokes in items:
            paths = [[(left + x, row * line_step + y - origin, pressure)
                      for x, y, pressure in stroke] for stroke in strokes]
            if any(not (-1e-9 <= x <= width + 1e-9 and -1e-9 <= y <= length + 1e-9)
                   for path in paths for x, y, _ in path):
                label = "".join(char for char, _ in members)
                raise ValueError(f"{label!r} на строке разметки {row + 1} выходит за поле "
                                 f"{width:g} × {length:g} мм")
            yield members, [[(point_x + margin, point_y + margin, pressure)
                             for point_x, point_y, pressure in path] for path in paths]


def gcode(units, x, y, area, z_write, z_light, lift, dry_run, *, seed=None, write_feed=240):
    air_gap = 5 if dry_run else 0
    limits = writing_limits(x, y, *area)
    yield "; Snapmaker U1 cold plot. Home and prepare the pen before running."
    yield f"; U1 pressure: Z_WRITE={z_write:.3f} Z_LIGHT={z_light:.3f}"
    if seed is not None:
        yield f"; Handwriting seed {seed}"
    if dry_run:
        yield "; Air test: 5 mm above writing positions."
    yield "G21"
    yield "G90"
    z_up = z_light + lift + air_gap
    yield f"G1 Z{z_up:.3f} F300"
    for members, strokes in units:
        for char, index in members:
            yield f"; U+{ord(char):04X} sample {index + 1}"
        for stroke in strokes:
            points = []
            for dx, dy, pressure in stroke:
                px, py = round(x + dx, 3), round(y - dy, 3)
                if not (limits["X"][0] <= px <= limits["X"][1] and limits["Y"][0] <= py <= limits["Y"][1]):
                    raise ValueError("после округления до 0,001 мм координаты выходят за рабочую область")
                pz = round(z_light + (z_write - z_light) * pressure + air_gap, 3)
                point = (px, py, pz)
                if not points or points[-1] != point:
                    points.append(point)
            (px, py, pz), *rest = points
            yield f"G1 X{px:.3f} Y{py:.3f} F1500"
            yield f"G1 Z{pz:.3f} F240"
            for px, py, pz in rest:
                yield f"G1 X{px:.3f} Y{py:.3f} Z{pz:.3f} F{write_feed}"
            yield f"G1 Z{z_up:.3f} F300"
    yield "M400"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--text")
    source.add_argument("--text-file", type=Path, help="UTF-8")
    source.add_argument("--glyph", help="plot one character from the library")
    parser.add_argument("--x", type=float, required=True, help="top-left X from PLOT_AREA")
    parser.add_argument("--y", type=float, required=True, help="top-left Y from PLOT_AREA")
    parser.add_argument("--area", type=float, nargs=2, required=True, metavar=("WIDTH", "LENGTH"))
    parser.add_argument("--z-write", "--z-down", type=float, required=True, help="Z_WRITE, strongest contact")
    parser.add_argument("--z-light", type=float, required=True, help="Z at lightest visible contact")
    parser.add_argument("--write-feed", type=int, default=240, metavar="MM/MIN",
                        help="feed along ink strokes (default: 240 mm/min)")
    parser.add_argument("--lift", type=float, default=3.0, help="lift above light contact (mm)")
    parser.add_argument("--line-step", type=float, help="baseline spacing (mm)")
    parser.add_argument("--margin", type=float, default=0, help="inset on each side of PLOT_AREA (mm)")
    variants = parser.add_mutually_exclusive_group()
    variants.add_argument("--cycle-variants", action="store_true", help="cycle through scans of repeated characters")
    variants.add_argument("--variant", type=int, help="number of the scanned sample used with --glyph")
    parser.add_argument("--seed", type=int, help="repeat the same random choice of letter samples")
    parser.add_argument("--allow-fewer-samples", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--dry-run", action="store_true", help="add 5 mm to every Z")
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()
    if not all(map(math.isfinite, (args.x, args.y, *args.area, args.lift))):
        parser.error("координаты, размеры и подъём должны быть конечными")
    if min(args.area) <= 0 or not 1 <= args.lift <= 10:
        parser.error("размеры поля должны быть положительными, подъём 1–10 мм")
    if not all(math.isfinite(edge) for bounds in writing_limits(args.x, args.y, *args.area).values()
               for edge in bounds):
        parser.error("границы поля должны быть конечными")
    if not 2 <= args.z_write <= args.z_light <= 30:
        parser.error("для U1 укажи 2 ≤ Z_WRITE ≤ Z_LIGHT ≤ 30 мм")
    if args.write_feed <= 0:
        parser.error("--write-feed должен быть положительным")
    if args.line_step is not None and not 0 < args.line_step < math.inf:
        parser.error("расстояние между строками должно быть положительным и конечным")
    if not 0 <= args.margin < min(args.area) / 2:
        parser.error("--margin должен быть неотрицательным и помещаться в PLOT_AREA")
    if args.variant is not None and args.glyph is None:
        parser.error("--variant применяется с --glyph")
    seed = args.seed if args.seed is not None else random.SystemRandom().getrandbits(64)
    fallback_used = Counter()
    try:
        font = json.loads(FONT.read_text(encoding="utf-8"))
        if args.glyph is not None:
            content = unicodedata.normalize("NFC", args.glyph)
            if len(content) != 1 or content.isspace():
                raise ValueError("--glyph принимает один видимый символ")
        else:
            content = args.text_file.read_text(encoding="utf-8-sig") if args.text_file else args.text
        content = content.replace("\r\n", "\n").replace("\r", "\n")
        units = list(compose(content, font, *args.area, args.line_step or font["line_step"],
                             rng=random.Random(seed), cycle=args.cycle_variants, variant=args.variant,
                             margin=args.margin, fallback_used=fallback_used))
        data = "\n".join(gcode(units, args.x, args.y, args.area, args.z_write,
                               args.z_light, args.lift, args.dry_run, seed=seed,
                               write_feed=args.write_feed)) + "\n"
        args.output.write_text(data, encoding="ascii")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if fallback_used:
        details = ", ".join(f"{char!r} ×{count}" for char, count in fallback_used.items())
        print(f"Предупреждение. Использован запасной шрифт Abram для {details}.", file=sys.stderr)
    print(f"{args.output} | символов {sum(len(members) for members, _ in units)} | "
          f"касаний {sum(len(paths) for _, paths in units)} | --seed {seed}")


if __name__ == "__main__":
    main()
