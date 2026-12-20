"""Apply a feed cap on approaches to corners and along arcs of linear XY paths."""

import math


DEFAULT_CORNER_DISTANCE = .5
# Below this angle an isolated bend is treated as coordinate noise. Shallow
# bends can still form an arc when their radii agree and the curvature is real.
MIN_TURN = math.radians(.5)
MAX_ARC_TURN = math.radians(40)
CHORD_TOLERANCE = .006
MIN_ARC_DEVIATION = .00002


def _bend(previous, point, following):
    a = (point[0] - previous[0], point[1] - previous[1])
    b = (following[0] - point[0], following[1] - point[1])
    turn = math.atan2(a[0]*b[1] - a[1]*b[0], a[0]*b[0] + a[1]*b[1])
    if not 0 < abs(turn) < MAX_ARC_TURN:
        return turn, None
    radius = math.dist(previous, following) / (2 * abs(math.sin(turn)))
    lengths = math.hypot(*a), math.hypot(*b)
    # Height of the middle vertex above the chord through its neighbours.
    if math.prod(lengths) <= 2 * radius * MIN_ARC_DEVIATION:
        return turn, None
    # c^2 / (8r) approximates the sagitta of a short chord.
    if max(lengths) ** 2 > 8 * radius * CHORD_TOLERANCE:
        return turn, None
    return turn, radius


def _smooth_pair(first, second):
    turn_a, radius_a = first
    turn_b, radius_b = second
    return (radius_a is not None and radius_b is not None and turn_a * turn_b > 0
            and abs(radius_a-radius_b) <= max(.008, .25*min(radius_a, radius_b)))


def _features(points):
    """Return pairs of vertices delimiting arcs, and a point for each corner."""
    closed = points[0] == points[-1]
    vertices = points[:-1] if closed else points
    size = len(vertices)
    if size < 3:
        return []
    bends = [(0, None)] * size
    for i in range(0 if closed else 1, size if closed else size - 1):
        bends[i] = _bend(vertices[i-1], vertices[i], vertices[(i+1) % size])
    smooth = set()
    for i in range(size if closed else size-1):
        following = (i+1) % size
        if _smooth_pair(bends[i], bends[following]):
            smooth.update((i, following))
    # The first vertex of a closed path is reached by the final cutting move.
    features = [(i, i) for i in range(1, len(points))
                if abs(bends[i % size][0]) > MIN_TURN and i % size not in smooth]
    arc_edges = {edge % size for i in smooth for edge in (i-1, i)}
    start = None
    # The last vertex also closes an arc that reaches the end of the cut.
    for i in range(len(points)):
        if i in arc_edges:
            if start is None:
                start = i
        elif start is not None:
            features.append((start, i))
            start = None
    return sorted(features)


def _slow_windows(features, distances, approach):
    windows = []
    previous_end = 0.0
    for first, last in features:
        start = max(previous_end, distances[first] - approach)
        end = distances[last]
        if start >= end:
            continue
        if windows and start <= windows[-1][1]:
            windows[-1] = windows[-1][0], end
        else:
            windows.append((start, end))
        previous_end = end
    return windows


def corner_distances(schedule):
    return {row.get("corner_distance_mm", DEFAULT_CORNER_DISTANCE) for row in schedule
            if row.get("corner_feed") is not None}


def corner_moves(points, feed, corner_feed, distance=DEFAULT_CORNER_DISTANCE, *, shared_distances=()):
    """Keep the same XY subdivision across passes, with a separate feed for each."""
    approaches = set(shared_distances)
    if corner_feed is not None:
        approaches.add(distance)
    if not approaches:
        yield from ((x, y, feed) for x, y in points[1:])
        return
    # Ignore coincident vertices for angle and distance calculations.
    vertices = []
    for point in points:
        point = tuple(point)
        if not vertices or point != vertices[-1]:
            vertices.append(point)
    if len(vertices) < 2:
        return
    distances = [0.0]
    for start, end in zip(vertices, vertices[1:]):
        distances.append(distances[-1] + math.dist(start, end))
    features = _features(vertices)
    windows_by_distance = {approach: _slow_windows(features, distances, approach)
                           for approach in approaches}
    # Feed change points must appear in every pass so exact XY path validation
    # still detects a displaced vertex or a missing segment.
    splits = iter(sorted({start for windows in windows_by_distance.values()
                          for start, _ in windows}))
    split = next(splits, math.inf)
    windows = iter(windows_by_distance[distance] if corner_feed is not None else [])
    start_slow, end_slow = next(windows, (math.inf, math.inf))
    slow = min(feed, corner_feed) if corner_feed is not None else feed
    for i, (start, end) in enumerate(zip(vertices, vertices[1:]), 1):
        left, right = distances[i-1], distances[i]
        targets = []
        last = left
        while split < right:
            if last + .0001 < split < right - .0001:
                ratio = (split - left) / (right - left)
                point = tuple(a + (b-a)*ratio for a, b in zip(start, end))
                targets.append((split, point))
                last = split
            split = next(splits, math.inf)
        targets.append((right, end))
        for at, (x, y) in targets:
            middle = (left + at) / 2
            while middle >= end_slow:
                start_slow, end_slow = next(windows, (math.inf, math.inf))
            yield x, y, slow if middle >= start_slow else feed
            left = at
