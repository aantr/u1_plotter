#!/usr/bin/env python3
"""Move the Snapmaker U1 bed along Z and report its coordinates."""

import argparse
import http.client
import math
import os
import sys
import time

from plot import writing_limits
from u1_send import AXES, PrinterBusy, check_point, machine_xy_limits, moonraker, printer_lock, printer_url, read_printer_state


MAX_LIFT_FEED = 30  # mm/min, after applying the printer's speed override
DEFAULT_Z_MAX = 30
REQUEST_ERRORS = (OSError, ValueError, http.client.HTTPException)


class MotionUncertain(ValueError):
    pass


def send_script(url, script):
    try:
        result = moonraker(url, "/printer/gcode/script", payload={"script": script}, timeout=180)
        if result != "ok":
            raise ValueError("Moonraker не подтвердил завершение команд")
    except (*REQUEST_ERRORS, KeyboardInterrupt) as error:
        raise MotionUncertain(
            f"результат движения неизвестен ({str(error) or 'прервано'}). "
            "Проверь U1 в Fluidd перед любыми следующими командами"
        ) from error


def wait_for_state(url, tool):
    # After M400 Klipper can briefly report Printing before it becomes Ready.
    deadline = time.monotonic() + 4
    while True:
        try:
            return read_printer_state(url, tool)
        except PrinterBusy:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.2)


def millimetres(raw):
    try:
        value = float(raw.replace(",", "."))
    except ValueError as error:
        raise argparse.ArgumentTypeError("укажи число в миллиметрах") from error
    if not math.isfinite(value) or value != round(value, 3):
        raise argparse.ArgumentTypeError("укажи конечное число, не более трёх знаков после точки")
    return value


def gcode_z(state):
    return state.current["Z"] - state.origin["Z"]


def z_after_lift(state, distance):
    check_point({"Z": state.current["Z"] - distance}, state.limits, "цель подъёма")
    # Round toward the lower bed position when the start is between G-code increments.
    return math.ceil(round((gcode_z(state) - distance) * 1000, 7)) / 1000


def z_move_script(state, target_z, feed, feed_limit):
    check_point({"Z": state.current["Z"]}, state.limits, "текущая позиция Z")
    check_point({"Z": target_z + state.origin["Z"]}, state.limits, "цель Z")
    if feed * state.speed_factor > feed_limit:
        raise ValueError(f"подача с учётом множителя выше {feed_limit} мм/мин. Проверь скорость в Fluidd")
    return f"G90\nG1 Z{target_z:.3f} F{feed:.3f}\nM400"


def lift_script(state, target_z, feed, min_z):
    if target_z >= gcode_z(state) - 1e-9:
        raise ValueError("для подъёма целевой Z должен быть меньше текущего")
    return checked_z_script(state, target_z, feed, min_z)


def checked_z_script(state, target_z, feed, min_z):
    if min_z is not None and target_z < min_z:
        raise ValueError(f"цель Z{target_z:.3f} ниже заданной границы Z{min_z:.3f}")
    return z_move_script(state, target_z, feed, MAX_LIFT_FEED)


def print_position(state):
    for label, coords in (("toolhead", state.current), ("gcode base", state.origin)):
        print(f"{label}: " + " ".join(f"{axis}:{coords[axis]:.6f}" for axis in AXES))
    print(f"gcode Z: {gcode_z(state):.3f}")


def plot_settings(state, area, working_z, z_max, tool):
    lines = []
    if area is not None:
        xy = machine_xy_limits(area, state.origin, state.limits)
        firmware_low, firmware_high = state.limits["Z"]
        high = min(z_max, firmware_high)
        low = max(firmware_low, math.floor(working_z * 1000) / 1000)
        if not working_z < high:
            raise ValueError(f"верхний машинный предел --z-max должен быть выше рабочего Z{working_z:.6f}")
        xy_args = " ".join(f"--{axis.lower()} {bounds[0]} {bounds[1]}" for axis, bounds in xy.items())
        lines.extend((f"U1_XY_LIMITS=({xy_args})", f"U1_LIMITS=({xy_args} --z {low} {high} --tool {tool})"))
    offset = " ".join(f"{state.origin[axis]:.6f}" for axis in AXES)
    lines.append(f"U1_OFFSET=(--offset {offset})")
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    motion = parser.add_mutually_exclusive_group(required=True)
    motion.add_argument("--up", type=millimetres, metavar="MM", help="на сколько миллиметров поднять стол")
    motion.add_argument("--to-z", type=millimetres, metavar="Z", help="до какого абсолютного Z поднять стол")
    motion.add_argument("--set-z", type=millimetres, metavar="Z", help="перейти на абсолютный Z в любом направлении")
    motion.add_argument("--position", action="store_true", help="вывести toolhead и gcode base без движения")
    parser.add_argument("--min-z", type=millimetres, help="нижняя граница в координатах G-code")
    parser.add_argument("--feed", type=millimetres, default=MAX_LIFT_FEED, help="подача по Z, мм/мин (30)")
    parser.add_argument("--x", type=float, help="X верхнего левого угла из PLOT_AREA")
    parser.add_argument("--y", type=float, help="Y верхнего левого угла из PLOT_AREA")
    parser.add_argument("--area", type=float, nargs=2, metavar=("WIDTH", "LENGTH"), help="размеры поля из PLOT_AREA")
    parser.add_argument("--z-max", type=float, default=DEFAULT_Z_MAX, help="верхняя машинная граница Z для U1_LIMITS (30)")
    parser.add_argument("--url", default=os.getenv("U1_URL"), help="адрес Moonraker")
    parser.add_argument("--tool", type=int, choices=range(1, 5), default=4, help="номер головки (4)")
    parser.add_argument("--run", action="store_true", help="после проверки выполнить движение")
    args = parser.parse_args()
    if args.up is not None and args.up <= 0:
        parser.error("--up должен быть положительным")
    if not 0 < args.feed <= MAX_LIFT_FEED:
        parser.error("подача должна быть больше нуля и не выше 30 мм/мин")
    if args.position and args.run:
        parser.error("--position выполняется без --run")
    area = None
    if any(value is not None for value in (args.x, args.y, args.area)):
        if args.x is None or args.y is None or args.area is None:
            parser.error("для границ письма нужны --x, --y и --area из PLOT_AREA")
        if not all(math.isfinite(value) for value in (args.x, args.y, *args.area, args.z_max)) or min(args.area) <= 0:
            parser.error("координаты и --z-max должны быть конечными, размеры поля положительными")
        area = writing_limits(args.x, args.y, *args.area)

    try:
        url = printer_url(args.url)
        with printer_lock():
            state = wait_for_state(url, args.tool)
            if args.position:
                print_position(state)
                print(*plot_settings(state, area, state.current["Z"], args.z_max, args.tool), sep="\n")
                return 0

            if args.set_z is not None:
                target = args.set_z
                script = checked_z_script(state, target, args.feed, args.min_z)
            else:
                target = args.to_z if args.up is None else z_after_lift(state, args.up)
                script = lift_script(state, target, args.feed, args.min_z)

            current_z = gcode_z(state)
            if area is not None:
                plot_settings(state, area, target + state.origin["Z"], args.z_max, args.tool)
            print(f"Z{current_z:.3f} → Z{target:.3f}", flush=True)
            if not args.run:
                print("Предварительная проверка завершена. Для движения добавь --run.")
                return 0

            if not math.isclose(current_z, target, rel_tol=0, abs_tol=1e-9):
                send_script(url, script)
                try:
                    state = wait_for_state(url, args.tool)
                except (*REQUEST_ERRORS, KeyboardInterrupt) as error:
                    raise ValueError(f"движение завершилось, координаты не получены ({error}). Запроси --position") from error
            print_position(state)
            if not math.isclose(gcode_z(state), target, rel_tol=0, abs_tol=0.001):
                raise ValueError(f"U1 сообщил Z{gcode_z(state):.3f} вместо цели Z{target:.3f}")
            print(*plot_settings(state, area, state.current["Z"], args.z_max, args.tool), sep="\n")
    except (*REQUEST_ERRORS, KeyboardInterrupt) as error:
        print(f"Операция Z: {str(error) or 'прервано пользователем'}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
