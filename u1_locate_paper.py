#!/usr/bin/env python3
"""Align the pen with a paper corner and calculate the writing area."""

import argparse
import math
import os
import sys

from plot import writing_limits
from u1_move_z import REQUEST_ERRORS, gcode_z, millimetres, send_script, wait_for_state, z_move_script
from u1_send import AXES, check_point, printer_lock, printer_url


XY = "XY"
MAX_XY_FEED = 1500


def gcode_xy(state):
    return {axis: round(state.current[axis] - state.origin[axis], 3) for axis in XY}


def xy_script(state, target, limits, feed):
    check_point({axis: target[axis] + state.origin[axis] for axis in target}, limits, "цель XY")
    if feed * state.speed_factor > MAX_XY_FEED:
        raise ValueError(f"подача с учётом множителя выше {MAX_XY_FEED} мм/мин")
    coordinates = " ".join(f"{axis}{value:.3f}" for axis, value in target.items())
    return f"G90\nG1 {coordinates} F{feed:.3f}\nM400"


def check_search_state(state, initial, height, limits):
    if any(abs(state.origin[axis] - initial.origin[axis]) > 1e-6 for axis in AXES):
        raise ValueError("начало координат изменилось. Заново привяжи угол листа")
    if gcode_z(state) < height - 1e-6:
        raise ValueError("стол выше согласованной высоты для движения по XY")
    check_point({axis: state.current[axis] for axis in XY}, limits, "текущая позиция XY")


def writing_area(state, args, search_limits):
    corner = gcode_xy(state)
    start = {"X": round(corner["X"] + args.margin, 3), "Y": round(corner["Y"] - args.margin, 3)}
    area = writing_limits(start["X"], start["Y"], args.width, args.length)
    machine = {axis: tuple(edge + state.origin[axis] for edge in area[axis]) for axis in XY}
    for side in (0, 1):
        check_point({axis: machine[axis][side] for axis in XY}, search_limits, "граница области письма")

    # Keep decimal formatting and position-reporting noise from excluding the start.
    output_limits = {
        axis: (
            max(search_limits[axis][0], math.floor((machine[axis][0] - 1e-8) * 1e6) / 1e6),
            min(search_limits[axis][1], math.ceil((machine[axis][1] + 1e-8) * 1e6) / 1e6),
        )
        for axis in XY
    }
    return corner, start, output_limits


def locate(url, args):
    initial = wait_for_state(url, args.tool)
    limits = {
        axis: (max(bounds[0], initial.limits[axis][0]), min(bounds[1], initial.limits[axis][1]))
        for axis, bounds in (("X", args.x), ("Y", args.y))
    }
    current_z = gcode_z(initial)
    height = max(current_z, args.safe_z)
    check_search_state(initial, initial, current_z, limits)
    print(f"Положение для поиска угла: Z{height:.3f}. Ширина идёт по X+, длина по Y−.", flush=True)
    if not args.run:
        print("Предварительная проверка. Для поиска угла добавь --run.")
        return
    if height > current_z:
        send_script(url, z_move_script(initial, height, feed=120, feed_limit=300))

    state = wait_for_state(url, args.tool)
    check_search_state(state, initial, height, limits)
    if input("Проверь зазор держателя и пера над всем маршрутом. Введи «да» для движения по XY: ").strip().lower() != "да":
        raise ValueError("поиск отменён")
    print("Смотри сверху. Совмести наконечник с дальним левым углом листа. X+ вправо, Y+ от двери.")
    while True:
        state = wait_for_state(url, args.tool)
        check_search_state(state, initial, height, limits)
        position = gcode_xy(state)
        answer = input(
            f"X{position['X']:.3f} Y{position['Y']:.3f} | x -1, y 0.2, «угол» или «выход»: "
        ).strip().lower()
        if answer == "выход":
            return

        state = wait_for_state(url, args.tool)
        check_search_state(state, initial, height, limits)
        if gcode_xy(state) != position:
            raise ValueError("каретка переместилась во время ожидания. Заново привяжи угол листа")
        if answer == "угол":
            corner, start, output = writing_area(state, args, limits)
            if any(abs(state.current[axis] - (start[axis] + state.origin[axis])) > 1e-7 for axis in XY):
                send_script(url, xy_script(state, start, limits, args.feed))
            state = wait_for_state(url, args.tool)
            check_search_state(state, initial, height, limits)
            if gcode_xy(state) != start:
                raise ValueError("U1 не подтвердил переход к началу письма")
            check_point({axis: state.current[axis] for axis in XY}, output, "текущая позиция для письма")
            print(f"Угол листа G-code X{corner['X']:.3f} Y{corner['Y']:.3f}.")
            print(f"PLOT_AREA=(--x {start['X']:.3f} --y {start['Y']:.3f} --area {args.width:g} {args.length:g})")
            print(f"U1_XY_LIMITS=(--x {output['X'][0]} {output['X'][1]} --y {output['Y'][0]} {output['Y'][1]})")
            return

        words = answer.split()
        if len(words) != 2 or words[0] not in {"x", "y"}:
            print("Введи ось и шаг, например x -1 или y 0.2.")
            continue
        axis = words[0].upper()
        try:
            distance = millimetres(words[1])
            if distance == 0:
                raise ValueError("шаг должен отличаться от нуля")
            target = {axis: round(position[axis] + distance, 3)}
            script = xy_script(state, target, limits, args.feed)
        except (ValueError, argparse.ArgumentTypeError) as error:
            print(error)
            continue
        send_script(url, script)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.getenv("U1_URL"), help="адрес Moonraker")
    parser.add_argument("--tool", type=int, choices=range(1, 5), default=4, help="номер головки (4)")
    parser.add_argument("--safe-z", type=millimetres, required=True, help="Z с проверенным зазором, координата G-code")
    parser.add_argument("--x", type=float, nargs=2, required=True, metavar=("MIN", "MAX"), help="машинные пределы поиска X")
    parser.add_argument("--y", type=float, nargs=2, required=True, metavar=("MIN", "MAX"), help="машинные пределы поиска Y")
    parser.add_argument("--width", type=millimetres, required=True, help="ширина письма вправо от начала, мм")
    parser.add_argument("--length", type=millimetres, required=True, help="длина письма к двери от начала, мм")
    parser.add_argument("--margin", type=millimetres, default=0, help="отступ вправо и к двери от угла, мм (0)")
    parser.add_argument("--feed", type=millimetres, default=600, help="подача поиска по XY, мм/мин (600)")
    parser.add_argument("--run", action="store_true", help="выполнить поиск с движениями")
    args = parser.parse_args()
    if not (args.width > 0 and args.length > 0 and args.margin >= 0 and 0 < args.feed <= MAX_XY_FEED):
        parser.error("нужны положительные размеры и подача, неотрицательный отступ")
    if any(not (math.isfinite(lo) and math.isfinite(hi) and lo < hi) for lo, hi in (args.x, args.y)):
        parser.error("для X и Y нужны конечные пределы MIN < MAX")

    try:
        url = printer_url(args.url)
        with printer_lock():
            locate(url, args)
    except (*REQUEST_ERRORS, EOFError, KeyboardInterrupt) as error:
        print(f"Поиск угла: {str(error) or 'прервано пользователем'}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
