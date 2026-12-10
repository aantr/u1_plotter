"""Align scanned letters and build a continuous path for a cursive word."""

from bisect import bisect_right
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

# Each contour starts with a point. The following entries are either line ends
# or cubic Bézier controls and an end. Coordinates are fractions of the scan's
# width and height. These forms emphasize the features that distinguish the
# six letters in running text, including the peaks of л/м and arches of п/т.
CLEAR_FORMS = {
    "л": (
        (0, .94), (.16, .91, .30, .32, .48, .04),
        (.57, .15, .55, .88, .78, .97), (.87, 1, .95, .82, 1, .67),
    ),
    "м": (
        (0, .91), (.12, .87, .21, .29, .32, .06),
        (.38, .20, .38, .76, .46, .87), (.52, .78, .59, .25, .66, .05),
        (.76, .16, .72, .89, .86, .98), (.91, 1, .97, .86, 1, .71),
    ),
    "п": (
        (0, .93), (.09, .76, .15, .34, .24, .10), (.18, .97),
        (.32, .49, .43, .06, .59, .09), (.75, .12, .62, .85, .79, .95),
        (.87, .99, .95, .83, 1, .67),
    ),
    "т": (
        (0, .92), (.07, .76, .12, .29, .20, .10), (.15, .97),
        (.28, .49, .36, .07, .45, .10), (.52, .13, .45, .65, .44, .91),
        (.54, .52, .66, .06, .75, .10), (.87, .14, .74, .83, .86, .95),
        (.91, .99, .97, .87, 1, .69),
    ),
    "н": (
        (0, .89), (.09, .76, .16, .30, .25, .08), (.21, .98), (.23, .53),
        (.39, .59, .57, .51, .68, .47), (.72, .09),
        (.71, .31, .70, .83, .82, .96), (.88, 1, .96, .85, 1, .69),
    ),
    "ч": (
        (0, .61), (.05, .45, .15, .21, .27, .11),
        (.20, .34, .18, .72, .36, .70), (.54, .68, .62, .38, .70, .08),
        (.68, .36, .66, .86, .81, .97), (.89, 1, .97, .84, 1, .69),
    ),
}
LIFTED_MARKS = frozenset("ёйЁЙ")
RETRACE_PRESSURE = .12
STRIP_HEIGHT = .25
EDGE_TOLERANCE = .04


@dataclass
class Letter:
    body: list
    marks: list
    entry: int
    exit: int
    envelope: dict


def delta(first, second):
    return math.hypot(second[0] - first[0], second[1] - first[1])


def path_lengths(path):
    distances = [0.0]
    for first, second in zip(path, path[1:]):
        distances.append(distances[-1] + delta(first, second))
    return distances


def redraw_body(scan, form):
    """Keep the selected scan's dimensions and pressure along the clearer contour."""
    xs, ys, _ = zip(*scan)
    left, top = min(xs), min(ys)
    width, height = max(xs) - left, max(ys) - top
    if not width or not height:
        return scan

    def position(x, y):
        return left + x * width, top + y * height

    points = [position(*form[0])]
    for segment in form[1:]:
        if len(segment) == 2:
            points.append(position(*segment))
            continue
        x1, y1, x2, y2, x3, y3 = segment
        a = points[-1]
        b, c, d = position(x1, y1), position(x2, y2), position(x3, y3)
        steps = max(2, math.ceil((delta(a, b) + delta(b, c) + delta(c, d)) / .12))
        for index in range(1, steps + 1):
            t = index / steps
            u = 1 - t
            points.append(tuple(u**3 * w + 3 * u * u * t * x + 3 * u * t * t * y + t**3 * z
                                for w, x, y, z in zip(a, b, c, d)))

    source_distances = path_lengths(scan)
    distances = path_lengths(points)
    scale = source_distances[-1] / distances[-1]
    form_top = min(y for _, y in points)
    height_scale = height / (max(y for _, y in points) - form_top)
    result = []
    for (x, y), distance in zip(points, distances):
        arc = distance * scale
        after = bisect_right(source_distances, arc)
        if after == len(scan):
            pressure = scan[-1][2]
        else:
            before = after - 1
            t = (arc - source_distances[before]) / (source_distances[after] - source_distances[before])
            pressure = (1 - t) * scan[before][2] + t * scan[after][2]
        result.append((x, top + (y - form_top) * height_scale, pressure))
    return result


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


def outline(paths):
    """Horizontal extent of the ink in each band of the writing line."""
    envelope = {}

    def include(band, x):
        left, right = envelope.get(band, (x, x))
        envelope[band] = min(left, x), max(right, x)

    for path in paths:
        for x, y, _ in path:
            include(math.floor(y / STRIP_HEIGHT), x)
        for first, last in zip(path, path[1:]):
            (x0, y0, _), (x1, y1, _) = sorted((first, last), key=lambda point: point[1])
            low, high = math.floor(y0 / STRIP_HEIGHT), math.floor(y1 / STRIP_HEIGHT)
            for band in range(low + 1, high + 1):
                x = x0 + (x1 - x0) * (band * STRIP_HEIGHT - y0) / (y1 - y0)
                include(band - 1, x)
                include(band, x)
    return envelope


def choose_anchor(path, guide, from_end, envelope):
    left = min(p[0] for p in path)
    right = max(p[0] for p in path)
    x = left + guide[0] * (right - left)
    y = guide[1]
    distances = path_lengths(path)
    # Prefer a nearby place in the original stroke order when two branches
    # have similar positions, so joins require less travel over drawn ink.
    def score(index):
        px, py, _ = path[index]
        travel = distances[-1] - distances[index] if from_end else distances[index]
        edge = envelope[math.floor(py / STRIP_HEIGHT)][int(from_end)]
        return (abs(px - edge) > EDGE_TOLERANCE, py > .10,
                math.hypot(px - x, 1.1 * (py - y)) + .11 * travel)

    return min(range(len(path)), key=score)


def trace_letter(char, strokes, x_scale=1.0, *, connected=False, fallback=False):
    top = min(y for _, y, _ in strokes[0])
    bottom = max(y for _, y, _ in strokes[0])
    baseline = 0 if char.isupper() or fallback else bottom
    if char in DESCENDER_BASELINE and not fallback:
        baseline = top + DESCENDER_BASELINE[char] * (bottom - top)
    paths = [[(x * x_scale, y - baseline, p) for x, y, p in path] for path in strokes]
    form = CLEAR_FORMS.get(char) if connected and not fallback else None
    if form:
        paths[0] = redraw_body(paths[0], form)
    if connected and char in DESCENDER_BASELINE and not fallback:
        # Reduce overlap visual weight while keeping each author's loop shape.
        paths = [[(x, y if y <= 0 else .84 * y, p) for x, y, p in path] for path in paths]
    paths = [densify(path) for path in paths]
    body = paths[0]
    marks = paths[1:] if char in LIFTED_MARKS else []
    side_strokes = [] if marks else paths[1:]

    if side_strokes:
        body = attach_side_strokes(body, side_strokes)
    envelope = outline([body, *marks])
    guide = None if form else JOINS.get(char)
    if guide is None and (char.isupper() or fallback):
        guide = ((.08, -.9), (.94, -.55))
    entry = choose_anchor(body, guide[0], False, envelope) if guide else 0
    exit = choose_anchor(body, guide[1], True, envelope) if guide else len(body) - 1
    return Letter(body, marks, entry, exit, envelope)


def attach_side_strokes(body, strokes):
    """Reach a split stroke at its nearest end and return along the same ink."""
    branches = {}
    for path in strokes:
        _, anchor, at_end = min(
            (delta(point, path[end]), index, end == -1)
            for index, point in enumerate(body) for end in (0, -1)
        )
        branches.setdefault(anchor, []).append((path, at_end))

    whole = []
    for index, point in enumerate(body):
        whole.append(point)
        for path, at_end in branches.get(index, ()):
            end = path[-1] if at_end else path[0]
            whole.extend(curve(point, end, light=True))
            if at_end:
                whole.extend(retrace(path[-2::-1]))
                whole.extend(path)
            else:
                whole.extend(path[1:])
                whole.extend(retrace(path[-2::-1]))
            whole.extend(curve(whole[-1], point, light=True))
    return whole


def stroke_slope(path, *, at_end):
    if at_end:
        a = path[-1]
        candidates = reversed(path[:-1])
    else:
        a = path[0]
        candidates = iter(path[1:])
    for b in candidates:
        if delta(a, b) >= .32:
            dx, dy = (a[0] - b[0], a[1] - b[1]) if at_end else (b[0] - a[0], b[1] - a[1])
            if dx > .12:
                return dy / dx
            break
    return None


def curve(a, b, *, light=False, start_slope=None, end_slope=None):
    """Interpolate a low-pressure connector, with no X overshoot."""
    x0, y0, p0 = a
    x1, y1, p1 = b
    dx, dy = x1 - x0, y1 - y0
    distance = math.hypot(dx, dy)
    if distance < .001:
        return [b]
    dip = min(.22, abs(dx) * .17) * max(0, 1 - abs(dy) / 1.6)
    first_control = dip if start_slope is None else max(-.32, min(.32, start_slope * dx / 3))
    last_control = dip if end_slope is None else max(-.32, min(.32, -end_slope * dx / 3))
    third = dx / 3
    length_bound = (math.hypot(third, first_control)
                    + math.hypot(third, dy + last_control - first_control)
                    + math.hypot(third, last_control))
    steps = max(2, math.ceil(length_bound * 1.5 / .16))
    points = []
    for index in range(1, steps + 1):
        t = index / steps
        y = (y0 + dy * t * t * (3 - 2 * t)
             + 3 * t * (1 - t) * ((1 - t) * first_control + t * last_control))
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


def clears_outlines(path, occupied, following, left):
    for band, (near, far) in outline([path]).items():
        if band in occupied and near < occupied[band] - EDGE_TOLERANCE:
            return False
        if band in following and far > left + following[band][0] + EDGE_TOLERANCE:
            return False
    return True


def join_letters(start, entrance, occupied, following, left, gap, start_slope, end_slope):
    end = (left + entrance[0], *entrance[1:])
    direct = curve(start, end, start_slope=start_slope, end_slope=end_slope)
    if clears_outlines([start, *direct], occupied, following, left):
        return left, direct

    # Cross the open column between the glyphs. At either end, stay on the
    # port's height until clear of the ink, so a change of height cannot cut a loop.
    bottom, top = sorted((start[1], entrance[1]))
    bands = range(math.floor(bottom / STRIP_HEIGHT), math.floor(top / STRIP_HEIGHT) + 1)
    exit_x = max([start[0]] + [occupied[band] for band in bands if band in occupied])
    entry_x = min([entrance[0]] + [following[band][0] for band in bands if band in following])
    left = max(left, exit_x + gap - entry_x)
    end = (left + entrance[0], *entrance[1:])
    route = [start, (exit_x, start[1], RETRACE_PRESSURE),
             (left + entry_x, end[1], RETRACE_PRESSURE), end]
    points = []
    for a, b in zip(route, route[1:]):
        if a != b:
            points.extend(curve(a, b, start_slope=0, end_slope=0))
    return left, points


def word_strokes(symbols, gap, x_scale=1.0, *, fallback_chars=()):
    """Return one body stroke and the original detached ё/й marks."""
    connected = len(symbols) > 1
    scale = x_scale if connected else 1.0
    letters = [trace_letter(char, strokes, scale, connected=connected, fallback=char in fallback_chars)
               for char, _, strokes in symbols]
    occupied = {}
    body = []
    marks = []
    previous_slope = None
    for index, letter in enumerate(letters):
        incoming = index > 0
        outgoing = index < len(letters) - 1
        path = draw_body(letter, incoming, outgoing)
        left = 0.0
        if incoming:
            # Space the actual outlines at matching heights. A long top bar of
            # б or a tail below the line can extend past a neighbor's origin.
            left = max(0.0, body[-1][0] + gap - path[0][0])
            for band, (near, _) in letter.envelope.items():
                for other in (band - 1, band, band + 1):
                    if other in occupied:
                        left = max(left, occupied[other] + gap - near)
            left, connector = join_letters(body[-1], path[0], occupied, letter.envelope,
                                           left, gap, previous_slope,
                                           stroke_slope(path, at_end=False))
            body.extend(connector)
        for band, (_, far) in letter.envelope.items():
            occupied[band] = max(occupied.get(band, 0.0), left + far)

        body.extend((x + left, y, p) for x, y, p in (path[1:] if incoming else path))
        previous_slope = stroke_slope(path, at_end=True)
        marks.extend([[(x + left, y, p) for x, y, p in path] for path in letter.marks])
    return [body, *marks]
