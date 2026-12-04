"""Align scanned letters and build a continuous path for a cursive word."""

from dataclasses import dataclass
import math


# Each pair is (fraction of body width, millimetres from the baseline).
# Ascenders and descenders use the body side of the glyph for their joins.
JOINS = {
    "а": ((.09, -1.30), (.95, -.55)),
    "б": ((.11, -1.45), (.27, -.55)),
    "в": ((.11, -.85), (.83, -.65)),
    "г": ((.08, -1.20), (.95, -.75)),
    "д": ((.71, -1.25), (.90, -.65)),
    "е": ((.08, -.85), (.95, -.80)),
    "ё": ((.08, -.85), (.95, -.80)),
    "ж": ((.08, -.35), (.95, -.90)),
    "з": ((.80, -1.55), (.92, -.30)),
    "и": ((.13, -1.14), (.96, -.55)),
    "й": ((.13, -1.14), (.96, -.55)),
    "к": ((.06, -.45), (.95, -.80)),
    "л": ((.09, -.48), (.96, -.55)),
    "м": ((.08, -.50), (.95, -.65)),
    "н": ((.08, -.50), (.93, -.65)),
    "о": ((.16, -1.18), (.88, -1.12)),
    "п": ((.07, -.47), (.95, -.82)),
    "р": ((.21, -.75), (.91, -.72)),
    "с": ((.19, -1.15), (.94, -.65)),
    "т": ((.06, -.40), (.96, -.68)),
    "у": ((.46, -1.03), (.91, -.65)),
    "ф": ((.14, -.74), (.93, -.75)),
    "х": ((.10, -.84), (.95, -.75)),
    "ц": ((.20, -1.23), (.91, -.48)),
    "ч": ((.18, -1.50), (.94, -.42)),
    "ш": ((.14, -1.22), (.94, -.48)),
    "щ": ((.14, -1.17), (.95, -.45)),
    "ъ": ((.10, -1.38), (.92, -.68)),
    "ы": ((.23, -1.42), (.93, -.55)),
    "ь": ((.22, -1.44), (.91, -.62)),
    "э": ((.10, -1.34), (.92, -.70)),
    "ю": ((.10, -.58), (.92, -.90)),
    "я": ((.09, -.78), (.94, -.55)),
    "В": ((.05, -.75), (.88, -.70)),
    "Я": ((.08, -.55), (.92, -.65)),
}

# The baseline crosses the main body at this fraction of the full height.
DESCENDER_BASELINE = {"д": .32, "з": .31, "р": .32, "у": .26,
                      "ф": .41, "ц": .53, "щ": .50}
LIFTED_MARKS = frozenset("ёйЁЙ")
RETRACE_PRESSURE = .12
STRIP_HEIGHT = .25


@dataclass
class Letter:
    body: list
    marks: list
    entry: int
    exit: int
    envelope: dict


def delta(first, second):
    return math.hypot(second[0] - first[0], second[1] - first[1])


def densify(path):
    """Sample segments for contour spacing and anchor selection."""
    dense = [path[0]]
    for first, second in zip(path, path[1:]):
        steps = max(1, math.ceil(delta(first, second) / .17))
        for index in range(1, steps):
            t = index / steps
            dense.append(tuple(a + t * (b - a) for a, b in zip(first, second)))
        dense.append(second)
    return dense


def choose_anchor(path, guide, from_end):
    left = min(p[0] for p in path)
    right = max(p[0] for p in path)
    x = left + guide[0] * (right - left)
    y = guide[1]
    distances = [0.0]
    for first, second in zip(path, path[1:]):
        distances.append(distances[-1] + delta(first, second))
    # Prefer a nearby place in the original stroke order when two branches
    # have similar positions, so joins require less travel over drawn ink.
    def score(index):
        px, py, _ = path[index]
        travel = distances[-1] - distances[index] if from_end else distances[index]
        return math.hypot(px - x, 1.1 * (py - y)) + .065 * travel
    return min(range(len(path)), key=score)


def trace_letter(char, strokes):
    top = min(y for _, y, _ in strokes[0])
    bottom = max(y for _, y, _ in strokes[0])
    baseline = bottom
    if char in DESCENDER_BASELINE:
        baseline = top + DESCENDER_BASELINE[char] * (bottom - top)
    paths = [densify([(x, y - baseline, p) for x, y, p in path]) for path in strokes]
    body = paths[0]
    marks = paths[1:] if char in LIFTED_MARKS else []
    side_strokes = [] if marks else paths[1:]

    envelope = {}
    for path in paths:
        for x, y, _ in path:
            key = math.floor(y / STRIP_HEIGHT)
            left, right = envelope.get(key, (x, x))
            envelope[key] = min(left, x), max(right, x)

    guide = JOINS.get(char)
    entry = choose_anchor(body, guide[0], False) if guide else 0
    exit = choose_anchor(body, guide[1], True) if guide else len(body) - 1
    if side_strokes:
        body, entry, exit = attach_side_strokes(body, side_strokes, entry, exit)
    return Letter(body, marks, entry, exit, envelope)


def attach_side_strokes(body, strokes, entry, exit):
    """Draw split parts of a letter through the shortest nearby attachment."""
    branches = {}
    for path in strokes:
        anchor = min(range(len(body)), key=lambda i: delta(body[i], path[0]) + delta(body[i], path[-1]))
        branches.setdefault(anchor, []).append(path)

    whole = []
    remap = {}
    for index, point in enumerate(body):
        remap[index] = len(whole)
        whole.append(point)
        for path in branches.get(index, ()):
            whole.extend(curve(point, path[0], light=True))
            whole.extend(path[1:])
            whole.extend(curve(path[-1], point, light=True))
    return whole, remap[entry], remap[exit]


def curve(a, b, *, light=False):
    """Interpolate a low-pressure connector, with no X overshoot."""
    x0, y0, p0 = a
    x1, y1, p1 = b
    dx, dy = x1 - x0, y1 - y0
    distance = math.hypot(dx, dy)
    if distance < .001:
        return [b]
    steps = max(2, math.ceil(distance / .16))
    # Horizontal tangents at the ends soften a change in height. A small dip
    # gives a rising exit when the anchors are near the same height.
    dip = min(.22, abs(dx) * .17) * max(0, 1 - abs(dy) / 1.6)
    points = []
    for index in range(1, steps + 1):
        t = index / steps
        y = y0 + dy * t * t * (3 - 2 * t) + 3 * dip * t * (1 - t)
        pressure = p0 + (p1 - p0) * t
        pressure += (.11 - pressure) * 4 * t * (1 - t)
        if light and index < steps:
            pressure = min(RETRACE_PRESSURE, pressure)
        points.append((x0 + dx * t, y, pressure))
    points[-1] = b
    return points


def retrace(path):
    return [(x, y, min(pressure, RETRACE_PRESSURE)) for x, y, pressure in path]


def draw_body(letter, incoming, outgoing):
    """Keep the scan's direction even if a join meets the middle of it."""
    body = letter.body
    entry, exit = letter.entry, letter.exit
    if incoming and body[0][:2] == body[-1][:2] and entry:
        # A closed loop may start anywhere without an extra pass to its start.
        ring = body[:-1]
        entry %= len(ring)
        exit = (exit - entry) % len(ring)
        body = ring[entry:] + ring[:entry + 1]
        if outgoing and exit and exit < (len(body) - 1) / 2:
            exit_pass = retrace(body[1:exit + 1])
        else:
            exit_pass = retrace(body[exit:-1][::-1]) if outgoing and exit else []
        return body + exit_pass
    entry_pass = retrace(body[1:entry + 1][::-1]) if incoming and entry else []
    exit_pass = retrace(body[exit:-1][::-1]) if outgoing else []
    return entry_pass + body + exit_pass


def word_strokes(symbols, gap):
    """Return one body stroke and the original detached ё/й marks."""
    letters = [trace_letter(char, strokes) for char, _, strokes in symbols]
    occupied = {}
    entry_after = 0.0
    body = []
    marks = []
    for index, letter in enumerate(letters):
        incoming = index > 0
        outgoing = index < len(letters) - 1
        left = 0.0
        if incoming:
            # Space the actual outlines at matching heights. A long top bar of
            # б or a tail below the line can extend past a neighbor's origin.
            left = max(0.0, entry_after - letter.body[letter.entry][0])
            for band, (near, _) in letter.envelope.items():
                for other in (band - 1, band, band + 1):
                    if other in occupied:
                        left = max(left, occupied[other] + gap - near)
        for band, (_, far) in letter.envelope.items():
            occupied[band] = max(occupied.get(band, 0.0), left + far)

        placed = [(x + left, y, p) for x, y, p in draw_body(letter, incoming, outgoing)]
        if body:
            body.extend(curve(body[-1], placed[0]))
            body.extend(placed[1:])
        else:
            body.extend(placed)
        marks.extend([[(x + left, y, p) for x, y, p in path] for path in letter.marks])
        entry_after = left + letter.body[letter.exit][0] + gap
    return [body, *marks]
