"""Trace the centerlines of dark raster strokes for the U1 plotter."""

from collections import Counter
import heapq
import math


def ink_mask(path, threshold):
    try:
        from PIL import Image, ImageFilter, ImageOps
    except ImportError as error:
        raise ValueError("для --image установи Pillow: python3 -m pip install Pillow") from error

    with Image.open(path) as source:
        ink = ImageOps.exif_transpose(source).convert("RGBA")
    background = Image.new("RGBA", ink.size, "white")
    gray = Image.alpha_composite(background, ink).convert("L")
    mask = gray.point([int(value < threshold) for value in range(256)])
    # Bridge one- and two-pixel gaps in scanned ink before thinning.
    mask = mask.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.MinFilter(3))
    bounds = mask.getbbox()
    if bounds is None:
        return mask.size, (0, 0), set(), 0

    cropped = mask.crop(bounds)
    stride = cropped.width + 2
    padded = Image.new("L", (stride, cropped.height + 2))
    padded.paste(cropped, (1, 1))
    pixels = {index for index, value in enumerate(padded.tobytes()) if value}
    return mask.size, bounds[:2], pixels, stride


def thin(pixels, offsets):
    """Apply Zhang–Suen thinning, preserving the ends and connections of strokes."""
    while True:
        changed = False
        for first in (True, False):
            removed = set()
            for pixel in pixels:
                neighbors = [pixel + offset in pixels for offset in offsets]
                if not 2 <= sum(neighbors) <= 6:
                    continue
                previous = neighbors[-1:] + neighbors[:-1]
                if sum(not before and after for before, after in zip(previous, neighbors)) != 1:
                    continue
                north, east, south, west = neighbors[::2]
                if first and (north and east and south or east and south and west):
                    continue
                if not first and (north and east and west or north and south and west):
                    continue
                removed.add(pixel)

            # A solid 2×2 dot can vanish in a simultaneous deletion. Keep a pixel in it.
            dots = {pixel for pixel in removed
                    if all(neighbor in removed and neighbor > pixel
                           for offset in offsets if (neighbor := pixel + offset) in pixels)}
            removed.difference_update(dots)
            pixels.difference_update(removed)
            changed |= bool(removed)
        if not changed:
            return


def ink_graph(pixels, offsets, *, max_spur):
    graph = {}
    for pixel in pixels:
        neighbors = set()
        for index, offset in enumerate(offsets):
            neighbor = pixel + offset
            if neighbor not in pixels:
                continue
            # An orthogonal connection already joins these diagonal pixels across the corner.
            if index % 2 and (pixel + offsets[index - 1] in pixels or pixel + offsets[(index + 1) % 8] in pixels):
                continue
            neighbors.add(neighbor)
        graph[pixel] = neighbors

    # Trim branches shorter than the plotting resolution. Keep independent marks such as dots.
    for pixel in sorted(graph):
        if len(graph.get(pixel, ())) != 1:
            continue
        branch = [pixel]
        next_pixel, = graph[pixel]
        while len(branch) <= max_spur and len(graph[next_pixel]) == 2:
            previous = branch[-1]
            branch.append(next_pixel)
            next_pixel, = graph[next_pixel] - {previous}
        if len(branch) <= max_spur and len(graph[next_pixel]) > 2:
            graph[next_pixel].remove(branch[-1])
            for member in branch:
                del graph[member]
    return graph


def connected_components(graph):
    remaining = set(graph)
    for start in sorted(graph):
        if start not in remaining:
            continue
        remaining.remove(start)
        queue = [start]
        component = []
        while queue:
            pixel = queue.pop()
            component.append(pixel)
            neighbors = graph[pixel] & remaining
            remaining.difference_update(neighbors)
            queue.extend(neighbors)
        yield component


def join_box(graph, box, image_size, coordinates):
    left, top, right, bottom, stroke_limit = box
    width, height = image_size
    if not (0 <= left < right <= width and 0 <= top < bottom <= height and stroke_limit > 0):
        raise ValueError("для --join-box укажи прямоугольник внутри изображения и положительное число штрихов")

    components = []
    for component in connected_components(graph):
        points = [(pixel, *coordinates[pixel]) for pixel in component]
        if all(left <= x < right and top <= y < bottom for _, x, y in points):
            components.append(points)
    if not components:
        raise ValueError(f"в --join-box {left} {top} {right} {bottom} целиком не помещается ни один штрих")

    # Kruskal's algorithm joins the closest components first and stops at the requested count.
    if len(components) <= stroke_limit:
        return
    bridges = []
    for i, first in enumerate(components):
        for j in range(i + 1, len(components)):
            bridges.append(min(((x - nx)**2 + (y - ny)**2, a, b, i, j)
                               for a, x, y in first for b, nx, ny in components[j]))
    groups = list(range(len(components)))
    for _, a, b, i, j in sorted(bridges):
        if groups[i] == groups[j]:
            continue
        graph[a].add(b)
        graph[b].add(a)
        source, target = groups[i], groups[j]
        groups = [target if group == source else group for group in groups]
        if len(set(groups)) == stroke_limit:
            break


def shortest_path(graph, start, goals, coordinates):
    distances = {start: 0.0}
    previous = {}
    queue = [(0.0, start)]
    while queue:
        distance, pixel = heapq.heappop(queue)
        if distance != distances[pixel]:
            continue
        if pixel in goals:
            path = [pixel]
            while path[-1] != start:
                path.append(previous[path[-1]])
            return path
        for neighbor in graph[pixel]:
            candidate = distance + math.dist(coordinates[pixel], coordinates[neighbor])
            if candidate < distances.get(neighbor, math.inf):
                distances[neighbor] = candidate
                previous[neighbor] = pixel
                heapq.heappush(queue, (candidate, neighbor))
    raise ValueError("не удалось связать части штриха")


def continuous_path(graph, component, coordinates):
    """Make an open Euler trail by retracing short sections between odd junctions."""
    odd = sorted((pixel for pixel in component if len(graph[pixel]) % 2), key=coordinates.__getitem__)
    start = odd[0] if odd else min(component, key=coordinates.__getitem__)
    unmatched = set(odd[1:-1])
    repeated = set()
    while unmatched:
        first = min(unmatched)
        unmatched.remove(first)
        path = shortest_path(graph, first, unmatched, coordinates)
        unmatched.remove(path[0])
        # Two uses of the same extra edge cancel without changing vertex parity.
        repeated.symmetric_difference_update(tuple(sorted(edge)) for edge in zip(path, path[1:]))

    links = {pixel: Counter(graph[pixel]) for pixel in component}
    for a, b in repeated:
        links[a][b] += 1
        links[b][a] += 1

    # Hierholzer's algorithm walks each original or duplicated edge exactly once.
    stack = [start]
    trail = []
    while stack:
        pixel = stack[-1]
        if not links[pixel]:
            trail.append(stack.pop())
            continue
        previous = stack[-2] if len(stack) > 1 else None
        neighbor = min(links[pixel], key=lambda candidate: (candidate == previous, candidate))
        for a, b in ((pixel, neighbor), (neighbor, pixel)):
            links[a][b] -= 1
            if links[a][b] == 0:
                del links[a][b]
        stack.append(neighbor)
    return trail[::-1]


def simplify(points, tolerance):
    """Drop vertices whose deviation from a straight segment is within tolerance."""
    if len(points) < 3:
        return points

    keep = {0, len(points) - 1}
    segments = [(0, len(points) - 1)]
    while segments:
        start, end = segments.pop()
        ax, ay = points[start]
        bx, by = points[end]
        dx, dy = bx - ax, by - ay
        length_squared = dx * dx + dy * dy
        furthest = None
        furthest_distance = tolerance * tolerance
        for index in range(start + 1, end):
            x, y = points[index]
            x, y = x - ax, y - ay
            if length_squared:
                fraction = max(0, min(1, (x * dx + y * dy) / length_squared))
                x, y = x - fraction * dx, y - fraction * dy
            distance = x * x + y * y
            if distance > furthest_distance:
                furthest, furthest_distance = index, distance
        if furthest is not None:
            keep.add(furthest)
            segments.extend(((start, furthest), (furthest, end)))
    return [points[index] for index in sorted(keep)]


def simplify_trail(trail, graph, points):
    """Keep junctions and simplify a retraced section the same way in both directions."""
    if len(trail) == 1:
        return [points[trail[0]]]

    anchors = [index for index in range(1, len(trail) - 1)
               if len(graph[trail[index]]) != 2 or trail[index - 1] == trail[index + 1]]
    simplified = [points[trail[0]]]
    start = 0
    for end in (*anchors, len(trail) - 1):
        section = trail[start:end + 1]
        reverse = section[0] > section[-1]
        if section[0] == section[-1]:
            reverse = section[1] > section[-2]
        if reverse:
            section.reverse()
        vertices = simplify([points[pixel] for pixel in section], tolerance=0.07)
        if reverse:
            vertices.reverse()
        simplified.extend(vertices[1:])
        start = end
    return simplified


def order_strokes(strokes, start):
    """Choose the closest end of a remaining stroke before each pen lift."""
    remaining = set(range(len(strokes)))
    while remaining:
        _, index, reverse = min(
            min((math.hypot(start[0] - x, start[1] - y), index, reverse)
                for reverse, (x, y) in enumerate((strokes[index][0], strokes[index][-1])))
            for index in remaining
        )
        remaining.remove(index)
        stroke = strokes[index][::-1] if reverse else strokes[index]
        yield stroke
        start = stroke[-1]


def image_strokes(path, limits, *, threshold, join_boxes=()):
    (width, height), (crop_x, crop_y), pixels, stride = ink_mask(path, threshold)
    if not pixels:
        raise ValueError("на изображении нет тёмных штрихов при заданном пороге")

    offsets = (-stride, 1 - stride, 1, 1 + stride, stride, stride - 1, -1, -stride - 1)
    thin(pixels, offsets)
    left, right = limits["X"]
    bottom, top = limits["Y"]
    scale = min((right - left) / width, (top - bottom) / height)
    if not scale:
        raise ValueError("рабочая область слишком мала для масштаба изображения")
    image_left = left + ((right - left) - width * scale) / 2
    image_top = top - ((top - bottom) - height * scale) / 2

    graph = ink_graph(pixels, offsets, max_spur=min(3, 0.3 / scale))
    coordinates = {pixel: (crop_x + pixel % stride - 1, crop_y + pixel // stride - 1) for pixel in graph}
    for box in join_boxes:
        join_box(graph, box, (width, height), coordinates)

    points = {pixel: (image_left + (x + 0.5) * scale, image_top - (y + 0.5) * scale)
              for pixel, (x, y) in coordinates.items()}
    strokes = []
    for component in connected_components(graph):
        trail = continuous_path(graph, component, coordinates)
        strokes.append(simplify_trail(trail, graph, points))
    return list(order_strokes(strokes, (left, top)))
