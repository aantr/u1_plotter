#!/usr/bin/env python3
"""Check plotting G-code and optionally run it on a prepared Snapmaker U1."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import http.client
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlsplit


AXES = "XYZ"
NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
WORD = re.compile(rf"([XYZF])({NUMBER})")
MOVE = re.compile(rf"G[01][ \t]*(?:[XYZF]{NUMBER}[ \t]*)+")
CONTROLS = {"G21", "G90", "M400"}
IDLE_QUERY = "/printer/objects/query?webhooks=state&print_stats=state&virtual_sdcard=is_active&idle_timeout=state"


@dataclass(frozen=True)
class Move:
    line: int
    words: dict
    feed: float


def parse_gcode(source, *, allow_xyz=False):
    script = []
    moves = []
    absolute = False
    feed = None
    for line, raw in enumerate(source.splitlines(), 1):
        code = raw.split(";", 1)[0].strip(" \t").upper()
        if not code:
            continue
        if code in CONTROLS:
            if code == "G90":
                absolute = True
            script.append(code)
            continue
        if not MOVE.fullmatch(code):
            raise ValueError(f"строка {line}: недопустимая команда или параметры: {code[:100]}")
        if not absolute:
            raise ValueError(f"строка {line}: перед первым движением нужна G90")

        pairs = WORD.findall(code)
        words = {letter: float(value) for letter, value in pairs}
        if len(words) != len(pairs) or not all(map(math.isfinite, words.values())):
            raise ValueError(f"строка {line}: повтор параметра или неконечное число")
        feed = words.pop("F", feed)
        if feed is None or feed <= 0:
            raise ValueError(f"строка {line}: нужна положительная подача F")
        if not words:
            raise ValueError(f"строка {line}: укажи движение по XY или отдельно по Z")
        if "Z" in words and len(words) > 1 and not allow_xyz:
            raise ValueError(f"строка {line}: движение по XY и Z требует --allow-xyz")

        moves.append(Move(line, words, feed))
        # Submit only the parsed tokens. Comments and original line syntax are discarded.
        script.append("G1 " + " ".join(letter + value for letter, value in pairs))

    if not moves:
        raise ValueError("в файле нет движений")
    if script[-1] != "M400":
        script.append("M400")
    return moves, "\n".join(script) + "\n"


def check_point(point, limits, where):
    for axis, value in point.items():
        low, high = limits[axis]
        if not low <= value <= high:
            raise ValueError(f"{where}: {axis}{value:.6f} вне [{low:g}, {high:g}] мм")


def machine_xy_limits(area, origin, limits):
    machine = {axis: tuple(edge + origin[axis] for edge in area[axis]) for axis in "XY"}
    for side in (0, 1):
        check_point({axis: machine[axis][side] for axis in "XY"}, limits, "граница области письма")

    # Round outward to absorb decimal formatting and position-reporting noise.
    return {
        axis: (
            max(limits[axis][0], math.floor((low - 1e-8) * 1e6) / 1e6),
            min(limits[axis][1], math.ceil((high + 1e-8) * 1e6) / 1e6),
        )
        for axis, (low, high) in machine.items()
    }


def check_moves(moves, limits, origin, speed_factor, xy_feed, z_feed):
    for move in moves:
        where = f"строка {move.line}"
        check_point({axis: value + origin[axis] for axis, value in move.words.items()}, limits, where)
        max_feed = z_feed if "Z" in move.words else xy_feed
        if "Z" in move.words and len(move.words) > 1:
            max_feed = min(xy_feed, z_feed)
        actual_feed = move.feed * speed_factor
        if actual_feed > max_feed:
            raise ValueError(f"{where}: подача {actual_feed:g} выше предела {max_feed:g} мм/мин")


def moonraker(url, path, *, payload=None, timeout=5):
    connection = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    headers = {}
    if api_key := os.environ.get("U1_API_KEY"):
        headers["X-Api-Key"] = api_key
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("ascii")
        headers["Content-Type"] = "application/json"

    client = connection(url.hostname, url.port, timeout=timeout)
    try:
        client.request("GET" if body is None else "POST", path, body, headers)
        response = client.getresponse()
        if response.status != 200:
            raise ValueError(f"Moonraker ответил HTTP {response.status} на {path}")
        result = json.load(response)
        if not isinstance(result, dict) or "result" not in result:
            raise ValueError(f"в ответе Moonraker на {path} нет result")
        return result["result"]
    finally:
        client.close()


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("Moonraker вернул некорректное число")
    return value


def xyz(values):
    return {axis: number(values[index]) for index, axis in enumerate(AXES)}


@dataclass(frozen=True)
class PrinterState:
    current: dict
    origin: dict
    limits: dict
    speed_factor: float


class PrinterBusy(ValueError):
    pass


def read_idle_status(url, extra_fields=""):
    try:
        status = moonraker(url, IDLE_QUERY + extra_fields)["status"]
        if status["webhooks"]["state"] != "ready":
            raise ValueError("Klipper должен быть в состоянии ready")
        if (status["print_stats"]["state"] not in {"standby", "complete", "cancelled", "error"}
                or status["virtual_sdcard"]["is_active"] is not False
                or status["idle_timeout"]["state"] not in {"Ready", "Idle"}):
            raise PrinterBusy("принтер занят. Дождись полной остановки и завершения текущего задания")
        return status
    except (KeyError, TypeError) as error:
        raise ValueError(f"в ответе Moonraker не хватает данных о состоянии U1: {error}") from error


def read_printer_state(url, tool):
    extruder = "extruder" if tool == 1 else f"extruder{tool - 1}"
    status = read_idle_status(
        url,
        "&toolhead=homed_axes,position,extruder,axis_minimum,axis_maximum"
        "&gcode_move=position,gcode_position,speed_factor&bed_mesh=mesh_matrix"
        f"&heater_bed=target&{extruder}=target,real_extruder_stats"
    )
    try:
        head = status["toolhead"]
        if head["homed_axes"] != "xyz":
            raise ValueError("сначала выполни поиск нуля XYZ со снятым держателем")
        if head["extruder"] != extruder:
            raise ValueError(f"ожидается головка №{tool}, активна {head['extruder']!r}")
        actual = status[extruder].get("real_extruder_stats")
        if actual is not None and actual != [extruder, 0]:
            raise ValueError(f"U1 не подтверждает захват головки №{tool}")
        if any(number(status[heater]["target"]) != 0 for heater in ("heater_bed", extruder)):
            raise ValueError("выключи нагрев стола и активной головки и дай им остыть")
        matrix = status["bed_mesh"]["mesh_matrix"]
        if matrix not in ([], [[]]):
            raise ValueError("активна сетка стола. Выполни BED_MESH_CLEAR до настройки высоты ручки")

        move = status["gcode_move"]
        current = xyz(head["position"])
        untransformed = xyz(move["position"])
        gcode = xyz(move["gcode_position"])
        if any(not math.isclose(current[a], untransformed[a], rel_tol=0, abs_tol=1e-6) for a in AXES):
            raise ValueError("машинная позиция расходится с gcode_move.position. Проверь преобразования координат")
        origin = {a: untransformed[a] - gcode[a] for a in AXES}
        low = xyz(head["axis_minimum"])
        high = xyz(head["axis_maximum"])
        factor = number(move["speed_factor"])
        if factor <= 0 or any(low[a] >= high[a] for a in AXES):
            raise ValueError("Moonraker вернул некорректные пределы осей или множитель подачи")
        return PrinterState(current, origin, {a: (low[a], high[a]) for a in AXES}, factor)
    except (KeyError, TypeError, IndexError, AttributeError) as error:
        raise ValueError(f"в ответе Moonraker не хватает данных о состоянии U1: {error}") from error


def printer_url(address):
    url = urlsplit(address or "")
    if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
            or url.path not in {"", "/"} or url.query or url.fragment):
        raise ValueError("задай --url или U1_URL вида http://192.168.1.100")
    return url


@contextmanager
def printer_lock():
    lock = Path(tempfile.gettempdir()) / f"u1-plotter-{os.getuid()}.lock"
    with lock.open("a") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("на этом компьютере уже запущена отправка G-code") from error
        yield


def run_on_printer(args, limits, moves, script):
    url = printer_url(args.url)
    with printer_lock():
        state = read_printer_state(url, args.tool)
        check_point(state.current, limits, "текущая позиция")
        check_point(state.current, state.limits, "текущая позиция и штатные границы U1")
        effective_limits = {
            a: (max(limits[a][0], state.limits[a][0]), min(limits[a][1], state.limits[a][1]))
            for a in AXES
        }
        check_moves(moves, effective_limits, state.origin, state.speed_factor, args.xy_feed, args.z_feed)
        print(f"Проверено движений: {len(moves)}. Отправляю {args.file.name} на {url.hostname}.", flush=True)
        try:
            if moonraker(url, "/printer/gcode/script", payload={"script": script}, timeout=args.timeout) != "ok":
                raise ValueError("Moonraker не подтвердил завершение G-code")
        except (OSError, ValueError, http.client.HTTPException, KeyboardInterrupt) as error:
            raise ValueError(
                f"ответ на отправку не подтверждён ({error or 'прервано'}). "
                "Команды могли уже уйти. Проверь принтер в Fluidd перед повтором"
            ) from error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="файл G-code")
    for axis in AXES:
        parser.add_argument(f"--{axis.lower()}", type=float, nargs=2, required=True,
                            metavar=("MIN", "MAX"), help=f"машинные границы {axis}, мм")
    parser.add_argument("--xy-feed", type=float, default=1500, help="предел подачи XY, мм/мин (1500)")
    parser.add_argument("--z-feed", type=float, default=300, help="предел подачи Z, мм/мин (300)")
    parser.add_argument("--allow-xyz", action="store_true", help="разрешить совместные ходы XY и Z для поправки высоты")
    parser.add_argument("--offset", type=float, nargs=3, metavar=("X", "Y", "Z"),
                        help="смещение от G-code к машинным координатам при локальной проверке")
    parser.add_argument("--run", action="store_true", help="проверить живое состояние U1 и запустить движения")
    parser.add_argument("--url", default=os.environ.get("U1_URL"), help="адрес Moonraker для --run")
    parser.add_argument("--tool", type=int, choices=range(1, 5), default=4, help="номер головки (4)")
    parser.add_argument("--timeout", type=float, default=600, help="ожидание результата --run, секунды (600)")
    args = parser.parse_args()

    limits = dict(zip(AXES, (args.x, args.y, args.z)))
    if any(not (math.isfinite(low) and math.isfinite(high) and low < high) for low, high in limits.values()):
        parser.error("у каждой оси должны быть конечные границы MIN < MAX")
    if not all(math.isfinite(value) and value > 0 for value in (args.xy_feed, args.z_feed, args.timeout)):
        parser.error("подача и время ожидания должны быть положительными конечными числами")
    if args.offset is not None and (args.run or not all(map(math.isfinite, args.offset))):
        parser.error("--offset принимает три конечных числа только для локальной проверки")

    try:
        moves, script = parse_gcode(args.file.read_text(encoding="utf-8-sig"), allow_xyz=args.allow_xyz)
        if args.run:
            run_on_printer(args, limits, moves, script)
            print("U1 подтвердил завершение движений.")
        else:
            origin = dict(zip(AXES, args.offset or (0, 0, 0)))
            check_moves(moves, limits, origin, 1, args.xy_feed, args.z_feed)
            print(f"Локально проверено движений: {len(moves)}. Команды не отправлялись.")
    except (OSError, ValueError, OverflowError, http.client.HTTPException) as error:
        print(f"{args.file}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
