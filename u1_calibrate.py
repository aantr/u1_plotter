#!/usr/bin/env python3
"""Find the writing pressure of a rigidly mounted pen using a scale."""

import argparse
import math
import os
import shlex
import shutil
import subprocess
import sys
import time

from u1_move_z import (
    MAX_LIFT_FEED,
    REQUEST_ERRORS,
    MotionUncertain,
    gcode_z,
    lift_script,
    millimetres,
    send_script,
    wait_for_state,
    z_after_lift,
    z_move_script,
)
from u1_send import AXES, check_moves, check_point, parse_gcode, printer_lock, printer_url, read_idle_status


POSITION_TOLERANCE = 0.001


def confirm(message):
    if input(f"{message}\nВведи «да» для продолжения: ").strip().lower() != "да":
        raise ValueError("калибровка отменена")


def prepare(url, args):
    read_idle_status(url)
    confirm("Сними ручку и держатель, освободи стол и оставь штатный PEI-лист. Открой Fluidd с Emergency Stop.")
    read_idle_status(url)
    setup = [
        "G28 X Y",
        f"T{args.tool - 1}",
        "G28 Z",
        f"SET_IDLE_TIMEOUT TIMEOUT={args.idle_timeout}",
        "BED_MESH_CLEAR",
        "TURN_OFF_HEATERS",
        "G90",
        "M400",
    ]
    print("Выполняю Home и подготовку U1.", flush=True)
    send_script(url, "\n".join(setup))
    state = wait_for_state(url, args.tool)
    staging = (
        f"G90\nG1 Z{args.setup_z:g} F300\n"
        f"G1 X{args.x:g} Y{args.y:g} F1500\nM400"
    )
    moves, script = parse_gcode(staging)
    check_point(state.current, state.limits, "текущая позиция")
    check_moves(moves, state.limits, state.origin, state.speed_factor, xy_feed=1500, z_feed=300)
    if not args.prepare_only and args.min_z is not None:
        check_point({"Z": args.min_z + state.origin["Z"]}, state.limits, "предел --min-z")
    print(f"Вывожу стол на Z{args.setup_z:g} и головку на X{args.x:g} Y{args.y:g}.", flush=True)
    send_script(url, script)
    positioned = wait_for_state(url, args.tool)
    check_position(positioned, state, args, args.setup_z)
    return positioned


def check_position(state, reference, args, z):
    if any(abs(state.origin[axis] - reference.origin[axis]) > 1e-6 for axis in AXES):
        raise ValueError("начало координат изменилось после Home")
    expected = {"X": args.x, "Y": args.y, "Z": z}
    for axis, value in expected.items():
        actual = state.current[axis] - state.origin[axis]
        if abs(actual - value) > POSITION_TOLERANCE:
            raise ValueError(f"позиция {axis} изменилась. Ожидалось {value:g}, получено {actual:.3f} мм")


def move_z(url, args, reference, current_z, target_z, feed):
    state = wait_for_state(url, args.tool)
    check_position(state, reference, args, current_z)
    feed_limit = MAX_LIFT_FEED if target_z < current_z else 300
    send_script(url, z_move_script(state, target_z, feed, feed_limit))


def position_scale(url, args, reference):
    print(
        "Дождись остывания стола и сопла. Установи держатель, жёстко закрепи ручку, "
        "поставь и обнули весы с рабочей подложкой и бумагой. "
        "Подними стол до небольшого видимого зазора. Весы должны показывать около нуля."
    )
    if args.max_travel is not None:
        print(f"После «да» поиск поднимет стол ещё максимум на {args.max_travel:g} мм, включая зазор.")
    else:
        print(f"После «да» поиск сможет поднять стол до Z{args.min_z:g}.")
    while True:
        answer = input("Введи подъём в мм, «да» для поиска или «нет» для отмены: ").strip().lower()
        if answer == "да":
            return
        if answer == "нет":
            raise ValueError("калибровка отменена")
        try:
            distance = millimetres(answer)
            if distance <= 0:
                raise argparse.ArgumentTypeError("шаг подъёма должен быть положительным")
        except argparse.ArgumentTypeError as error:
            print(error)
            continue
        state = wait_for_state(url, args.tool)
        check_position(state, reference, args, gcode_z(state))
        try:
            target = z_after_lift(state, distance)
            script = lift_script(state, target, args.feed, args.min_z)
        except ValueError as error:
            print(error)
            continue
        send_script(url, script)
        print(f"Стол остановился на Z{target:.3f}. Проверь зазор перед следующим шагом.")


def read_force(args, z):
    time.sleep(args.settle)
    if args.read_command:
        try:
            result = subprocess.run(args.read_command, capture_output=True, text=True, check=True, timeout=5)
        except subprocess.TimeoutExpired as error:
            raise ValueError("весы не вернули показание за 5 секунд") from error
        except subprocess.CalledProcessError as error:
            raise ValueError(f"программа чтения весов завершилась с кодом {error.returncode}") from error
        raw = result.stdout.strip()
    else:
        raw = input(f"При Z{z:.3f} введи стабильное показание весов в граммах: ").strip()
    try:
        force = float(raw.replace(",", "."))
    except ValueError as error:
        raise ValueError("в показании весов ожидается одно число в граммах") from error
    if not math.isfinite(force) or force < -args.contact_g:
        raise ValueError("весы вернули некорректное показание. Проверь тарирование")
    if args.read_command:
        print(f"Z{z:.3f} | {force:g} г", flush=True)
    return force


def search(url, args, reference):
    initial = wait_for_state(url, args.tool)
    z = round(gcode_z(initial), 3)
    check_position(initial, reference, args, z)
    min_z = args.min_z
    if min_z is None:
        min_z = z_after_lift(initial, args.max_travel)
    if not min_z < z <= args.setup_z:
        raise ValueError(f"стартовый Z{z:.3f} должен быть больше предела Z{min_z:.3f} и не больше --setup-z")
    check_point({"Z": min_z + initial.origin["Z"]}, initial.limits, "предел поиска")
    print(f"Старт поиска Z{z:.3f}, нижняя граница Z{min_z:.3f}.", flush=True)

    contact_z = None
    can_release = True
    try:
        force = read_force(args, z)
        if force >= args.contact_g:
            raise ValueError("на старте уже есть нагрузка. Начни чуть выше листа с обнулёнными весами")
        while z > min_z:
            target_z = max(min_z, round(z - args.step, 3))
            move_z(url, args, reference, z, target_z, args.feed)
            z = target_z
            force = read_force(args, z)
            if force > args.max_g:
                raise ValueError(f"при Z{z:.3f} измерено {force:g} г, выше предела {args.max_g:g} г")
            if force >= args.target_g:
                if contact_z is None:
                    raise ValueError("нажим сразу достиг цели. Для измерения первого касания уменьши шаг")
                return contact_z, z, force
            if force >= args.contact_g and contact_z is None:
                contact_z = z
        raise ValueError(f"достигнут предел Z{min_z:.3f}, заданный нажим не достигнут")
    except MotionUncertain:
        can_release = False
        raise
    finally:
        if can_release and z < args.setup_z:
            print(f"Снимаю нагрузку, опускаю стол до Z{args.setup_z:g}.", flush=True)
            try:
                move_z(url, args, reference, z, args.setup_z, feed=300)
            except (*REQUEST_ERRORS, KeyboardInterrupt) as error:
                raise ValueError(f"не удалось подтвердить опускание стола. Проверь U1 в Fluidd ({error})") from error


def validate_search_args(parser, args):
    if args.max_travel is None and args.min_z is None:
        parser.error("для поиска нажима укажи --max-travel или --min-z")
    if args.target_g is None or args.max_g is None:
        parser.error("для поиска нажима нужны --target-g и --max-g")
    if not (0 < args.step <= 0.05 and 0 < args.feed <= MAX_LIFT_FEED):
        parser.error("нужны шаг до 0.05 мм и подача до 30 мм/мин")
    if args.max_travel is not None and args.max_travel <= 0:
        parser.error("--max-travel должен быть положительным")
    if args.min_z is not None and args.min_z >= args.setup_z:
        parser.error("--min-z должен быть меньше --setup-z")
    if not (0 < args.contact_g < args.target_g < args.max_g < math.inf):
        parser.error("нужны положительные значения contact-g < target-g < max-g")
    if not 0 <= args.settle < math.inf:
        parser.error("--settle должен быть конечным неотрицательным числом")
    if args.read_command is not None:
        try:
            args.read_command = shlex.split(args.read_command)
        except ValueError as error:
            parser.error(str(error))
        if not args.read_command or shutil.which(args.read_command[0]) is None:
            parser.error("программа --read-command не найдена")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.getenv("U1_URL"), help="адрес Moonraker")
    parser.add_argument("--tool", type=int, choices=range(1, 5), default=4, help="номер головки (4)")
    parser.add_argument("--idle-timeout", type=int, default=1800, help="тайм-аут после Home, секунды (1800)")
    parser.add_argument("--x", type=millimetres, default=105, help="X подготовки (105)")
    parser.add_argument("--y", type=millimetres, default=125, help="Y подготовки (125)")
    parser.add_argument("--setup-z", type=millimetres, default=40, help="Z установки и опускания стола (40)")
    parser.add_argument("--prepare-only", action="store_true", help="выполнить Home и позиционирование без поиска нажима")
    search_limits = parser.add_mutually_exclusive_group()
    search_limits.add_argument("--max-travel", type=millimetres, help="максимальный ход стола от стартовой точки, мм")
    search_limits.add_argument("--min-z", type=millimetres, help="известный нижний предел Z на весах в координатах G-code")
    parser.add_argument("--step", type=millimetres, default=0.02, help="шаг подъёма стола, мм (0.02)")
    parser.add_argument("--feed", type=millimetres, default=30, help="подача подведения, мм/мин (30)")
    parser.add_argument("--contact-g", type=float, default=2, help="порог первого касания, г (2)")
    parser.add_argument("--target-g", type=float, help="нужный нажим в граммах по шкале весов")
    parser.add_argument("--max-g", type=float, help="порог прекращения поиска в граммах")
    parser.add_argument("--settle", type=float, default=0.5, help="пауза на стабилизацию весов, секунды (0.5)")
    parser.add_argument("--read-command", help="программа получения свежего показания весов с аргументами")
    args = parser.parse_args()

    if args.idle_timeout <= 0:
        parser.error("--idle-timeout должен быть положительным")
    if not args.prepare_only:
        validate_search_args(parser, args)

    try:
        url = printer_url(args.url)
        with printer_lock():
            reference = prepare(url, args)
            if args.prepare_only:
                print("U1 подготовлен. Дождись остывания сопла и стола, затем установи держатель и ручку.")
                return 0
            position_scale(url, args, reference)
            contact_z, target_z, force = search(url, args, reference)
    except (*REQUEST_ERRORS, EOFError, KeyboardInterrupt) as error:
        print(f"Калибровка остановлена: {str(error) or 'прервано пользователем'}", file=sys.stderr)
        return 1

    delta = contact_z - target_z
    print(f"Касание на весах Z{contact_z:.3f}. Нажим {force:g} г при Z{target_z:.3f}.")
    print(f"На рабочем листе заново найди касание и вычти {delta:.3f} мм для plot.py --z-down.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
