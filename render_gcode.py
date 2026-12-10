#!/usr/bin/env python3
"""Render a Snapmaker U1 plotting program as a scale-accurate PNG."""

import argparse
import math
from pathlib import Path
import re
import sys

from plot import writing_height, writing_limits
from u1_send import NUMBER, check_point, parse_gcode


AIR_HEADER = re.compile(
    r"^\s*;\s*Air test: (?:all Z positions are )?(\d+(?:\.\d+)?) mm above\b",
    re.IGNORECASE | re.MULTILINE,
)
PRESSURE_HEADER = re.compile(
    rf"^; U1 pressure: Z_WRITE=({NUMBER}) Z_LIGHT=({NUMBER})[ \t]*$",
    re.MULTILINE,
)
OVERSAMPLE = 2
MAX_PIXELS = 80_000_000


def header_air_gap(source):
    header = "\n".join(source.splitlines()[:12])
    match = AIR_HEADER.search(header)
    return float(match[1]) if match else 0.0


def writing_z_range(source, z_write, z_light):
    header = "\n".join(source.splitlines()[:12])
    match = PRESSURE_HEADER.search(header)
    if match:
        if z_write is None:
            z_write = float(match[1])
        if z_light is None:
            z_light = float(match[2])
    if z_write is None:
        raise ValueError("в файле нет параметров нажима. Передай --z-write и --z-light из команды генерации")
    if z_light is None:
        z_light = z_write
    if not (math.isfinite(z_write) and z_write <= z_light < math.inf):
        raise ValueError("укажи конечные Z с --z-write ≤ --z-light")
    return z_write, z_light


def interpolate(first, last, fraction):
    return first + (last - first) * fraction


def ink_moves(moves, contact_z, press_depth, line_width, air_gap=0):
    """Yield the on-paper portion of each move, with (X, Y, width) at both ends."""
    light, strong = line_width
    position = {}

    def depth(point):
        # Keep equivalent paper and air programs on the same raster coordinates.
        z = round(point["Z"] - air_gap, 9)
        difference = contact_z(point["Y"]) - z
        return 0.0 if abs(difference) < 1e-9 else difference

    def width(value):
        fraction = min(1.0, max(0.0, value / press_depth)) if press_depth else 1.0
        return interpolate(light, strong, fraction)

    for move in moves:
        previous = position.copy()
        position.update(move.words)
        if len(position) < 3:
            continue
        end_depth = depth(position)
        px, py = position["X"], position["Y"]
        end = (px, py, width(end_depth))
        if len(previous) < 3:
            if end_depth >= 0:
                yield move.line, end, end
            continue

        start_depth = depth(previous)
        sx, sy = previous["X"], previous["Y"]
        if (sx, sy) == (px, py):
            if end_depth >= 0 and end_depth > start_depth:
                yield move.line, end, end
            continue
        if start_depth < 0 and end_depth < 0:
            continue

        start = (sx, sy, width(start_depth))
        if (start_depth < 0) != (end_depth < 0):
            fraction = start_depth / (start_depth - end_depth)
            touch = (interpolate(sx, px, fraction), interpolate(sy, py, fraction), width(0))
            if start_depth < 0:
                start = touch
            else:
                end = touch
        yield move.line, start, end


def draw_stroke(draw, start, end, fill):
    x0, y0, radius0 = start
    x1, y1, radius1 = end
    dx, dy = x1 - x0, y1 - y0
    span = math.hypot(dx, dy)
    if span > abs(radius1 - radius0):
        # Common external tangents make a tapered line with round caps.
        tilt = (radius0 - radius1) / span
        normal = math.sqrt(1 - tilt * tilt)
        tx, ty = dx / span, dy / span
        ax, ay = tilt * tx - normal * ty, tilt * ty + normal * tx
        bx, by = tilt * tx + normal * ty, tilt * ty - normal * tx
        draw.polygon([(x0 + ax * radius0, y0 + ay * radius0),
                      (x1 + ax * radius1, y1 + ay * radius1),
                      (x1 + bx * radius1, y1 + by * radius1),
                      (x0 + bx * radius0, y0 + by * radius0)], fill=fill)
    for cx, cy, radius in (start, end):
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=fill)


def render(segments, x, y, area, dpi, margin, grid):
    try:
        from PIL import Image, ImageDraw
    except ImportError as error:
        raise ValueError("для рендера нужен Pillow: python -m pip install Pillow") from error

    width, length = area
    pixels_per_mm = dpi / 25.4
    pixel_width, pixel_height = [(size + 2 * margin) * pixels_per_mm for size in area]
    if not all(map(math.isfinite, (pixel_width, pixel_height))) or max(pixel_width, pixel_height) > MAX_PIXELS:
        raise ValueError("слишком большой PNG, уменьши DPI или размер поля")
    size = math.ceil(pixel_width), math.ceil(pixel_height)
    high_size = tuple(count * OVERSAMPLE for count in size)
    if math.prod(high_size) > MAX_PIXELS:
        raise ValueError("слишком большой PNG, уменьши DPI или размер поля")
    image = Image.new("L", high_size, 255)
    draw = ImageDraw.Draw(image)
    scale = pixels_per_mm * OVERSAMPLE
    edge = margin * scale
    if grid:
        # Draw grid lines only inside the plot area, with one millimetre scale for both axes.
        grid_width = max(1, round(.07 * scale))
        for index in range(math.floor(width / grid) + 1):
            px = edge + index * grid * scale
            draw.line((px, edge, px, edge + length * scale), fill=222, width=grid_width)
        for index in range(math.floor(length / grid) + 1):
            py = edge + index * grid * scale
            draw.line((edge, py, edge + width * scale, py), fill=222, width=grid_width)

    def to_pixels(point):
        px, py, line_width = point
        return edge + (px - x) * scale, edge + (y - py) * scale, line_width * scale / 2

    count = 0
    limits = writing_limits(x, y, *area)
    for line, start, end in segments:
        for px, py, _ in (start, end):
            check_point({"X": px, "Y": py}, limits, f"строка {line}, штрих вне PLOT_AREA")
        draw_stroke(draw, to_pixels(start), to_pixels(end), fill=24)
        count += 1
    return image.resize(size, Image.Resampling.LANCZOS), count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="U1 plotting .gcode")
    parser.add_argument("--x", type=float, required=True, help="top-left X from PLOT_AREA")
    parser.add_argument("--y", type=float, required=True, help="top-left Y from PLOT_AREA")
    parser.add_argument("--area", type=float, nargs=2, required=True, metavar=("WIDTH", "LENGTH"))
    z_mode = parser.add_mutually_exclusive_group()
    z_mode.add_argument("--z-write", "--z-down", type=float, help="Z at strongest contact")
    z_mode.add_argument("--y-touch", type=float, nargs=2, action="append", metavar=("Y", "Z"),
                        help="first paper contact at G-code Y and Z (specify twice)")
    parser.add_argument("--z-light", type=float, help="Z at lightest contact (default: header, then --z-write)")
    parser.add_argument("--press-depth", type=float, help="Z difference from contact to full pressure with --y-touch")
    parser.add_argument("--line-width", type=float, nargs=2, metavar=("THIN", "THICK"),
                        default=(.20, .65), help="line widths in mm (default: 0.20 0.65)")
    parser.add_argument("--air-gap", type=float, help="override the air-test Z offset in the file header")
    parser.add_argument("--dpi", type=int, default=300, help="PNG resolution (default: 300)")
    parser.add_argument("--grid", type=float, metavar="MM", help="draw a square grid of this size")
    parser.add_argument("-o", "--output", type=Path, help="PNG path (default: input name with .png)")
    args = parser.parse_args()
    output = args.output or args.input.with_suffix(".png")
    if output.suffix.lower() != ".png" or output.resolve() == args.input.resolve():
        parser.error("укажи отдельный выходной файл .png")
    if not all(map(math.isfinite, (args.x, args.y, *args.area))) or min(args.area) <= 0:
        parser.error("укажи конечные координаты и положительные размеры PLOT_AREA")
    if not all(math.isfinite(edge) for edges in writing_limits(args.x, args.y, *args.area).values() for edge in edges):
        parser.error("границы PLOT_AREA должны быть конечными")
    thin, thick = args.line_width
    if not 0 < thin <= thick < math.inf:
        parser.error("укажи положительные толщины в порядке от тонкой к толстой")
    if not 1 <= args.dpi <= 2400 or (args.grid is not None and not .2 <= args.grid < math.inf):
        parser.error("укажи DPI от 1 до 2400 и шаг сетки от 0,2 мм")
    if args.air_gap is not None and not 0 <= args.air_gap < math.inf:
        parser.error("--air-gap задаётся неотрицательным числом")

    try:
        source = args.input.read_text(encoding="utf-8-sig")
        if args.y_touch:
            press_depth = args.press_depth
            if len(args.y_touch) != 2 or args.z_light is not None or press_depth is None or not 0 <= press_depth < math.inf:
                raise ValueError("передай две пары --y-touch Y Z и неотрицательный --press-depth")
            writing_height(args.y_touch, press_depth)
            (y0, z0), (y1, z1) = sorted(args.y_touch)
            slope = (z1 - z0) / (y1 - y0)
            if not math.isfinite(slope):
                raise ValueError("уклон контакта по Y должен быть конечным")

            def contact_z(py):
                return z0 + (py - y0) * slope
        else:
            if args.press_depth is not None:
                raise ValueError("--press-depth применяется с --y-touch")
            z_write, light_z = writing_z_range(source, args.z_write, args.z_light)
            press_depth = light_z - z_write
            if not math.isfinite(press_depth):
                raise ValueError("диапазон Z должен быть конечным")

            def contact_z(_):
                return light_z

        moves, _ = parse_gcode(source, allow_xyz=True)
        air_gap = header_air_gap(source) if args.air_gap is None else args.air_gap
        segments = ink_moves(moves, contact_z, press_depth, args.line_width, air_gap)
        margin = max(1.0, thick / 2)
        image, count = render(segments, args.x, args.y, args.area, args.dpi, margin, args.grid)
        image.save(output, format="PNG", dpi=(args.dpi, args.dpi))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if count == 0:
        message = "Касаний пера не найдено."
        if not args.y_touch:
            message += (f" Использован порог Z_LIGHT={light_z:g} мм."
                        " Для переменного нажима передай --z-light из команды генерации.")
        print(message, file=sys.stderr)
    print(f"{output} | {image.width} × {image.height} px | движений с касанием {count}")


if __name__ == "__main__":
    main()
