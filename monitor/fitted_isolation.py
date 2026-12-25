# ---------------------------------------------------------------------------
# fitted_isolation.py
# 2026-12-23
# - Recover tool-width channels on large boards without trimming lands.
# ---------------------------------------------------------------------------
"""Conservative first-lane geometry for independently verified copper bodies."""

from shapely import get_parts, line_merge, prepare, union_all
from shapely.geometry import LineString

from monitor.cam_geometry import (
    MARGIN, NC_GRID, TOLERANCE, common_separators, polygons,
)
from monitor.pour_channels import _contour


def _rings(geometry):
    for body in polygons(geometry):
        yield body.exterior
        yield from body.interiors


def _facing_cuts(targets, radius):
    """Give the first facing edge one lane, even around a nested island."""
    previous = set()
    diameter = radius * 2
    for target in targets:
        # Keep the normal margin in open spaces. Near another island,
        # clip the allowance, never the cutter or the original Gerber.
        guards = []
        covered = []
        for other in targets:
            if other is target:
                continue
            if not target.dwithin(other, diameter + 2 * MARGIN):
                continue
            clearance = target.distance(other) - diameter
            if clearance < -1e-8:
                raise ValueError("Gap narrower than the cutter")
            reserve = min(max(0, clearance / 2), .0002)
            guards.append(other.buffer(radius + reserve, quad_segs=48))
            if id(other) in previous:
                covered.append(other.buffer(radius + TOLERANCE, quad_segs=32))
        expanded = target.buffer(radius + MARGIN, quad_segs=32)
        if guards:
            expanded = expanded.difference(union_all(guards))
        previous.add(id(target))
        if not covered:
            yield from _rings(expanded)
            continue
        # The smaller island owns the shared cut. Remove only the facing
        # portion of this contour, preserving holes, spokes and outside runs.
        mask = union_all(covered)
        for ring in _rings(expanded):
            yield from get_parts(line_merge(ring.difference(mask)))


def _drop_covered(paths, copper, radius):
    """Prune micro-cuts only with a local witness on both sides."""
    from shapely import STRtree

    lines = [LineString(path) for path in paths]
    tree = STRtree(lines)
    edges = [LineString(line) for line in _rings(copper)]
    boundaries = STRtree(edges)
    tolerance = TOLERANCE + MARGIN
    reach = radius + tolerance
    dropped, required = set(), set()
    for i in sorted(range(len(lines)), key=lambda k: lines[k].length):
        line = lines[i]
        if i in required or line.length > 6 * radius:
            continue
        near = [int(j) for j in tree.query(
            line, predicate="dwithin", distance=2 * reach
        ) if j != i and j not in dropped]
        if not near or len(near) > 24:
            continue
        # The full missing pass must already be swept within tolerance.
        box = line.envelope.buffer(2 * reach + TOLERANCE)
        rest = union_all([lines[j].intersection(box) for j in near])
        if rest.covers(line):
            dropped.add(i)
            required.update(near)
            continue
        if not rest.buffer(radius + TOLERANCE, quad_segs=32).covers(
                line.buffer(radius, quad_segs=32)):
            continue
        # Do not sacrifice a previously reachable relief, even at the
        # edge of the allowance. Pin every witness for the rest of the run.
        guard = line.buffer(reach + NC_GRID, quad_segs=32)
        contour = union_all([edges[j].intersection(guard)
                             for j in boundaries.query(guard)])
        if contour.is_empty or not rest.buffer(
                reach - NC_GRID, quad_segs=32).covers(contour):
            continue
        dropped.add(i)
        required.update(near)
    return [path for i, path in enumerate(paths) if i not in dropped]


def fitted_trials(copper, stock, diameter):
    """Retry the complete geometry if any rounded ownership check fails."""
    from shapely.errors import GEOSException

    original = fitted_contours(copper, stock, diameter)
    if not original:
        return
    try:
        shorter = _drop_covered(original, copper, diameter / 2)
    except GEOSException:
        shorter = original
    if len(shorter) < len(original):
        yield shorter
    yield original


def fitted_contours(copper, stock, diameter):
    """Try separate tool offsets before sampling a whole board for trimming.

    Keep the usual production checks on rounded motion in the caller.
    No witness for zone growth or assignment of empty stock is implied.
    """
    targets = sorted(polygons(copper), key=lambda p: p.area)
    if not 2 <= len(targets) <= 256:
        return None
    prepare(copper)
    radius = diameter / 2
    paths = []
    for line in _facing_cuts(targets, radius):
        if line.length > TOLERANCE:
            route = _contour(line, copper, radius, .004)
            if len(route) > 1:
                paths.append(route)
    if not paths:
        return None

    # A blind thermal slot faces its own conductor. Recover isolated
    # centre regions lost to the margin, including curved pad reliefs.
    base = union_all([LineString(path) for path in paths])
    prepare(base)
    safe = stock.difference(copper.buffer(radius + 4 * NC_GRID, quad_segs=64))
    for pocket in polygons(safe):
        if (pocket.area > diameter ** 2 or pocket.length < TOLERANCE
                or base.intersects(pocket)):
            continue
        route = _contour(pocket.exterior, copper, radius, .001)
        if len(route) > 1:
            paths.append(route)
    # Exact-width straight slots have no area after offsetting. Use
    # the existing distance-tested bisector and its spoke end stops.
    for rail in common_separators(copper, diameter, stop_at_spokes=True):
        if not base.dwithin(rail, TOLERANCE):
            paths.append(list(rail.coords))
    return paths


# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
