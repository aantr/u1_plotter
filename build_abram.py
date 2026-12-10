#!/usr/bin/env python3
"""Convert a local Abram TTF into centerline strokes for the plotter."""

import argparse
import json
from pathlib import Path

from plot_image import connected_components, continuous_path, ink_graph, order_strokes, simplify_trail, thin


FONT_DIR = Path(__file__).with_name("handwriting")


def glyph_strokes(font, char, scale):
    mask, (left, top) = font.getmask2(char, mode="L", anchor="ls")
    width, height = mask.size
    stride = width + 2
    pixels = {(i // width + 1) * stride + i % width + 1
              for i, value in enumerate(bytes(mask)) if value >= 128}
    offsets = (-stride, 1 - stride, 1, 1 + stride, stride, stride - 1, -1, -stride - 1)
    thin(pixels, offsets)
    graph = ink_graph(pixels, offsets, max_spur=3)
    coordinates = {p: (p % stride - 1, p // stride - 1) for p in graph}
    points = {p: ((left + x + .5) * scale, (top + y + .5) * scale)
              for p, (x, y) in coordinates.items()}
    strokes = []
    for component in connected_components(graph):
        trail = continuous_path(graph, component, coordinates)
        strokes.append(simplify_trail(trail, graph, points))
    ordered = list(order_strokes(strokes, (left * scale, 0)))
    if ordered and char in "ЁёЙй":
        body = max(ordered, key=len)
        ordered = [body, *sorted((s for s in ordered if s is not body), key=lambda s: min(s))]
    return [[[round(x, 3), round(y, 3), .45] for x, y in path] for path in ordered]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("font", type=Path, nargs="?", default=FONT_DIR / "Abram.ttf")
    parser.add_argument("-o", type=Path, default=FONT_DIR / "abram-strokes.json")
    args = parser.parse_args()
    try:
        from fontTools.ttLib import TTFont, TTLibError
        from PIL import ImageFont
    except ImportError:
        parser.error("установи Pillow и fonttools для подготовки шрифта")
    try:
        with TTFont(args.font) as ttf:
            family = ttf["name"].getBestFamilyName() or ""
            if not family.lower().startswith("abram"):
                raise ValueError(f"ожидался Abram, получен {family!r}")
            cmap = ttf.getBestCmap()
        font = ImageFont.truetype(str(args.font), 144)
        box = font.getbbox("о", anchor="ls")
        scale = 2.05 / (box[3] - box[1])
        glyphs = {}
        for code, name in sorted(cmap.items()):
            char = chr(code)
            if char.isprintable() and not char.isspace() and name != ".notdef":
                strokes = glyph_strokes(font, char, scale)
                if strokes:
                    glyphs[char] = strokes
        args.o.write_text(json.dumps(glyphs, ensure_ascii=False, separators=(",", ":")) + "\n",
                          encoding="utf-8")
    except (OSError, ValueError, TTLibError) as error:
        parser.error(str(error))
    print(f"{args.o} | символов Abram {len(glyphs)}")


if __name__ == "__main__":
    main()
