# ---------------------------------------------------------------------------
# cam_geometry.py
# 2026-12-23
# - Verify fitted isolation before considering any reduction of copper.
# ---------------------------------------------------------------------------
"""Geometry-only CAM: no machine, serial, network or controller dependencies."""

import io
import hashlib
import json
import math
import random
from pathlib import Path
import warnings
import zipfile
from collections import defaultdict

from gerbonara import GerberFile
from gerbonara.utils import MM
from shapely import affinity, get_parts, line_merge, make_valid, set_precision, union_all, voronoi_polygons
from shapely.geometry import GeometryCollection, LineString, MultiPoint, Point, Polygon, box
from shapely.ops import linemerge, polygonize, unary_union
from shapely.errors import GEOSException

from monitor.jobs import WORD, parse_program
from monitor.corner_feed import DEFAULT_CORNER_DISTANCE, corner_distances, corner_moves
from monitor.profiles import (calibration_applies, check_cam_program, cut_schedule,
                              spindle_start, v_outline_schedule)
from monitor.milling_time import milling_motion, profile_motion
from monitor.isolation import validate_isolation_overlap, validate_isolation_passes

ENGINE = "bark-planar-isolation/1;gerbonara/1.6.3;shapely/2.2.0"
MARGIN = .008
TOLERANCE = .005
NC_GRID = .00001
TRIM_PATH_GRID = 5 * NC_GRID
MAX_TRIM_SITES = 30000
COARSE_TRIM_STEP = .065


def polygons(shape):
    """Return only polygonal parts of a potentially mixed geometry."""
    if shape.geom_type == "Polygon":
        return [shape]
    result = []
    for child in getattr(shape, "geoms", []):
        result.extend(polygons(child))
    return result


def read_copper(filename):
    """Respect aperture-local clear features and image polarity in order."""
    image = GeometryCollection()
    with warnings.catch_warnings(record=True) as diagnostics:
        warnings.simplefilter("always")
        gerber = GerberFile.open(filename)
        if len(gerber.objects) > 50000:
            raise ValueError("Za dużo obiektów Gerber.")
        for item in gerber.objects:
            local = GeometryCollection()
            for primitive in item.to_primitives(unit=MM):
                if primitive.is_zero_size():
                    continue
                outline = primitive.to_arc_poly().approximate_arcs(
                    max_error=.001).outline
                region = make_valid(Polygon(outline))
                if primitive.polarity_dark == item.polarity_dark:
                    local = local.union(region)
                else:
                    local = local.difference(region)
            if item.polarity_dark:
                image = image.union(local)
            else:
                image = image.difference(local)
        if diagnostics:
            raise ValueError("Parser Gerber zgłosił ostrzeżenie: "
                             + str(diagnostics[0].message)[:200])
    if image.is_empty or not image.is_valid:
        raise ValueError("Niepoprawna lub pusta geometria miedzi.")
    return image


def read_archive(data, project, directory):
    """Read a bounded ZIP without extracting paths or trusting file names."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        names = [item.filename for item in entries]
        if len(entries) > 100 or len(set(names)) != len(names) or any(
            item.file_size > 12 * 1024 * 1024 for item in entries
        ) or sum(item.file_size for item in entries) > 32 * 1024 * 1024:
            raise ValueError("Archiwum CAM przekracza limity.")
        if any(name.startswith(("/", "\\")) or ".." in name.split("/")
               or "\\" in name for name in names):
            raise ValueError("Niedozwolona ścieżka w archiwum.")
        plan = json.loads(archive.read("copper-plan.json"))
        validation = json.loads(archive.read("validation.json"))
        readback = json.loads(archive.read("copper-readback.json"))
        findings = validation.get("findings")
        informational = {"silk_overlap", "silk_over_copper", "silk_edge_clearance"}
        if plan.get("sourceHash") != project["boardHash"] or (
            plan.get("settings", {}).get("layer") != project["side"]
        ):
            raise ValueError("Pakiet nie odpowiada sprawdzonemu PCB.")
        if type(validation.get("issues")) is not int or validation["issues"] != 0 or not isinstance(findings, list) or any(
            not isinstance(item, dict) or item.get("informational") is not True
            or item.get("type") not in informational or item.get("severity") != "warning"
            for item in findings
        ):
            raise ValueError("Pakiet zawiera błędy blokujące produkcję PCB.")
        if readback.get("findings") != []:
            raise ValueError("Pakiet nie przeszedł kontroli geometrii.")
        suffix = "-B_Cu.gbl" if project["side"] == "B.Cu" else "-F_Cu.gtl"
        copper_names = [name for name in names if name.endswith(suffix)]
        outline_names = [name for name in names
                         if name.endswith("-Edge_Cuts.gm1")]
        if len(copper_names) != 1 or len(outline_names) != 1:
            raise ValueError("Wymagana jedna warstwa i jeden obrys PCB.")
        copper_file = directory / "copper.gbr"
        copper_file.write_bytes(archive.read(copper_names[0]))
        outline_file = directory / "outline.gbr"
        outline_file.write_bytes(archive.read(outline_names[0]))
    # The board datum comes from the outline, never each operation's bounds.
    outline = GerberFile.open(outline_file)
    lines = []
    for item in outline.objects:
        item = item.converted(MM)
        if type(item).__name__ != "Line":
            raise ValueError("Ten CAM obsługuje prostokątny obrys liniowy.")
        lines.append(LineString([(item.x1, item.y1), (item.x2, item.y2)]))
    regions = list(polygonize(lines))
    if len(regions) != 1 or not regions[0].equals(box(*regions[0].bounds)):
        raise ValueError("Wymagany zamknięty prostokątny obrys PCB.")
    stock = regions[0]
    if stock.area > 40000 or stock.area < 1:
        raise ValueError("Rozmiar płytki poza zakresem CAM.")
    copper = read_copper(copper_file)
    if not stock.buffer(TOLERANCE).covers(copper):
        raise ValueError("Miedź wykracza poza obrys PCB.")
    return copper, stock


def tool_parameters(profile):
    """Only measured, fixed-depth profiles can generate production paths."""
    if not profile.get("model") or "depth" not in profile:
        raise ValueError("Wybierz skalibrowany profil ze stałą głębokością.")
    model = profile["model"]
    depth = profile["depth"]
    if not calibration_applies(profile, depth):
        raise ValueError("Zapisana kalibracja nie obejmuje bieżącego frezu lub głębokości.")
    diameter = model["intercept_mm"] + model["slope"] * depth
    conditions = profile["conditions"]
    if not .01 <= diameter <= 2 or not (
        1 <= conditions["plunge"] <= 100
        and 1 <= conditions["feed"] <= 300
        and 1 <= conditions["power"] <= 1000
    ) or any(not math.isfinite(value) for value in conditions.values()):
        raise ValueError("Parametry profilu poza zakresem CAM.")
    return diameter, depth, conditions


def transform_geometry(copper, stock, side):
    """One common lower-left machined-side datum; back side mirrors X."""
    x0, y0, x1, y1 = stock.bounds
    matrix = [-1, 0, 0, 1, x1, -y0] if side == "B.Cu" else (
        [1, 0, 0, 1, -x0, -y0])
    return (affinity.affine_transform(copper, matrix),
            affinity.affine_transform(stock, matrix),
            {"matrix": matrix, "side": side,
             "mirrorX": side == "B.Cu",
             "datum": "G54: lewy dolny narożnik od strony obróbki",
             "sourceOutlineBounds": list(stock.bounds)})


def contour_paths(copper, diameter):
    """Offset protected copper with a small numerical clearance budget."""
    excluded = copper.buffer(diameter / 2 + MARGIN, quad_segs=32)
    paths = []
    for region in polygons(excluded):
        for ring in [region.exterior, *region.interiors]:
            simple = LineString(ring.coords).simplify(.004)
            path = [[round(x, 5), round(y, 5)] for x, y in simple.coords]
            paths.append(path)
    return paths


def merge_trim_boundaries(boundaries):
    """Join overlapping clipped edges before they become separate plunges."""
    network = union_all(boundaries, grid_size=TRIM_PATH_GRID)
    if network.geom_type == "MultiLineString":
        network = linemerge(network)
    # Simplification can make distinct overlay fragments coincide. Node and
    # merge again so both directions of an edge never become separate cuts.
    network = union_all([line.simplify(.002) for line in get_parts(network)],
                        grid_size=TRIM_PATH_GRID)
    if network.geom_type == "MultiLineString":
        network = linemerge(network)
    return [[[round(x, 5), round(y, 5)] for x, y in line.coords]
            for line in get_parts(network) if line.length >= .001]


def continuation_alignment(incoming, outgoing):
    if outgoing is None:
        return -math.inf
    start, junction = incoming[-2:]
    end = outgoing[1]
    dx, dy = junction[0] - start[0], junction[1] - start[1]
    ex, ey = end[0] - junction[0], end[1] - junction[1]
    return (dx * ex + dy * ey) / (math.hypot(dx, dy) * math.hypot(ex, ey))


def continuous_trim_paths(paths):
    """Traverse every existing edge once, with the minimum number of entries."""
    hub = object()
    adjacency = {hub: {}}
    for index, path in enumerate(paths):
        start, end = tuple(path[0]), tuple(path[-1])
        adjacency.setdefault(start, {})[index] = (end, path)
        if start != end:
            adjacency.setdefault(end, {})[index] = (start, path[::-1])

    # Every odd vertex needs a trail endpoint. Join it to a virtual hub
    # so Hierholzer's algorithm can traverse each augmented component.
    odd_vertices = [vertex for vertex, edges in adjacency.items()
                    if sum(target != vertex for target, _ in edges.values()) % 2]
    for index, vertex in enumerate(odd_vertices, start=len(paths)):
        adjacency[vertex][index] = (hub, None)
        adjacency[hub][index] = (vertex, None)

    result = []
    for start in adjacency:
        if not adjacency[start]:
            continue
        stack = [(start, None)]
        reverse_circuit = []
        while stack:
            vertex, incoming = stack[-1]
            outgoing = adjacency[vertex]
            if not outgoing:
                stack.pop()
                if stack:
                    reverse_circuit.append(incoming)
                continue

            index = next(iter(outgoing))
            if incoming is not None and len(outgoing) > 1:
                index = max(outgoing, key=lambda edge: continuation_alignment(
                    incoming, outgoing[edge][1]))
            target, segment = outgoing.pop(index)
            if target != vertex:
                del adjacency[target][index]
            stack.append((target, segment))

        # The virtual edges are separators between actual toolpaths.
        trail = []
        for segment in reversed(reverse_circuit):
            if segment is None:
                if trail:
                    result.append(trail)
                    trail = []
            elif trail:
                trail.extend(segment[1:])
            else:
                trail = list(segment)
        if trail:
            result.append(trail)
    return result


def common_separators(copper, diameter, *, stop_at_spokes=False):
    """Match facing straight edges anywhere in the finished copper union.

    Two numerical safety offsets can close a perfectly machinable channel.
    Recover only the common span, never a channel narrower than the cutter.
    Include interior rings and folds of a single connected conductor.
    """
    from shapely import STRtree
    from shapely.prepared import prep

    edges = []
    for region in polygons(copper):
        for ring in [region.exterior, *region.interiors]:
            points = list(ring.simplify(NC_GRID).coords)
            edges.extend(LineString([a, b]) for a, b in zip(points, points[1:])
                         if math.dist(a, b) >= .02)
    if not edges:
        return
    index = STRtree(edges)
    protected_area = copper.buffer(diameter / 2 - NC_GRID, quad_segs=32)
    protected = prep(protected_area)
    maximum = diameter + 2 * MARGIN
    for i, line in enumerate(edges):
        (x, y), (u, v) = line.coords
        dx, dy = (u - x) / line.length, (v - y) / line.length
        for j in sorted(index.query(line, predicate="dwithin", distance=maximum)):
            if j <= i:
                continue
            (a, b), (c, d) = edges[j].coords
            start = (a - x) * dx + (b - y) * dy
            end = (c - x) * dx + (d - y) * dy
            lo, hi = sorted((start, end))
            lo, hi = max(lo, 0), min(hi, line.length)
            if hi - lo < .02:
                continue
            # Gerber rounding can tilt one run very slightly. Its distant
            # endpoint may not face this edge at all. Measure both ends
            # of the actual overlap and bisect the local gap at each end.
            slope = ((c - a) * dy - (d - b) * dx) / (end - start)
            gap = (a - x) * dy - (b - y) * dx
            first = gap + slope * (lo - start)
            last = gap + slope * (hi - start)
            if (abs(last - first) > 2e-6 or min(abs(first), abs(last)) < diameter - 1e-8
                    or max(abs(first), abs(last)) >= maximum):
                continue
            # Continue to the rounded exit of the merged tool offsets.
            reach = math.sqrt(maximum ** 2 - min(first**2, last**2)) / 2 + TOLERANCE
            mid = LineString([(x + dx*t + dy*w/2, y + dy*t - dx*w/2)
                              for t, w in ((lo - reach, first - slope * reach),
                                           (hi + reach, last + slope * reach))])
            if not protected.intersects(mid) and mid.distance(copper) >= diameter/2 - 1e-8:
                yield mid
            elif stop_at_spokes:
                # A thermal slot can end blind, against a copper spoke.
                # The full cutter disk must stop short of that spoke.
                from shapely.ops import substring
                for part in get_parts(mid.difference(protected_area)):
                    if part.length <= .02:
                        continue
                    slot = substring(part, .001, part.length - .001)
                    if slot.distance(copper) >= diameter/2 - 1e-8:
                        yield slot


def unique_cut_paths(paths):
    """Node partial and reversed overlaps, leaving intentional repeats to CAM."""
    network = union_all([LineString(path) for path in paths], grid_size=NC_GRID)
    chains = line_merge(network)
    parts = [list(line.coords) for line in get_parts(chains)
             if line.length >= NC_GRID]
    return continuous_trim_paths(parts)


def common_isolation(paths, copper, diameter, *, exact_rails=None):
    """Stop shared cuts at existing contours rather than leaving protruding tips."""
    base = [LineString(path) for path in paths]
    outline = union_all(base)
    rails = []
    for mid in common_separators(copper, diameter):
        hits = [point for point in get_parts(mid.intersection(outline))
                if point.geom_type == "Point"]
        ends = list(mid.coords)
        for i, end in enumerate(ends):
            if hits:
                hit = min(hits, key=lambda p: math.dist(p.coords[0], end))
                if math.dist(hit.coords[0], end) < 2 * TOLERANCE:
                    ends[i] = hit.coords[0]
        if math.dist(*ends) > NC_GRID:
            rails.append(LineString(ends))
    if exact_rails is not None:
        # Preserve the clipped, unsnapped centre lines for the NC proof.
        exact_rails.extend(rails)
    repeated = sum(line.length for line in base) - outline.length
    if not rails and repeated < NC_GRID:
        return paths, 0
    return unique_cut_paths([*paths, *(list(r.coords) for r in rails)]), round(
        union_all(rails).length, 4)


def remaining_lanes(lanes, first_sweep, diameter):
    """Keep only uncovered portions of a widening lane, before overcuts.

    An XY centre inside a groove is insufficient. Its full cutter disk must
    already have passed at this depth. Verify the rounded replacement sweep
    and keep the original if clipping costs more entries than it saves.
    """
    radius = diameter / 2
    interior = first_sweep.buffer(-radius - NC_GRID, quad_segs=32)
    if interior.is_empty:
        return lanes
    result = []
    for path in lanes:
        line = LineString(path)
        if not interior.intersects(line):
            result.append(path)
            continue
        parts = line_merge(line.difference(interior))
        candidate = [[[round(x, 5), round(y, 5)] for x, y in piece.coords]
                     for piece in get_parts(parts) if piece.length > NC_GRID]
        if len(candidate) > 1:
            result.append(path)
            continue
        fresh = line.buffer(radius, quad_segs=32).difference(first_sweep)
        if not candidate:
            if not fresh.is_empty:
                result.append(path)
            continue
        replacement = LineString(candidate[0])
        covered = replacement.buffer(radius, quad_segs=32)
        if (replacement.length < line.length - NC_GRID
                and fresh.difference(covered.buffer(NC_GRID)).is_empty):
            result.extend(candidate)
        else:
            result.append(path)
    return result


def dense_contours(copper):
    """Estimate the upper sampling budget without allocating a dense grid."""
    from shapely import get_num_coordinates
    if copper.length > MAX_TRIM_SITES * COARSE_TRIM_STEP:
        return True
    return get_num_coordinates(
        copper.segmentize(COARSE_TRIM_STEP)
    ) > MAX_TRIM_SITES


def trimmed_contour_paths(copper, diameter):
    """Share tight gaps at their medial line instead of merging tool offsets.

    Voronoi territories belong to original connected copper islands. The
    actual cutter may enter both islands; its emitted sweep is checked below.
    This is a planar candidate, never permission to start a machine.
    """
    targets = polygons(copper)
    if len(targets) < 2 or len(targets) > 256:
        raise ValueError("Zwężenie padów wymaga 2–256 oddzielnych obszarów miedzi.")
    # Keep the original site budget even on a large, freshly refilled
    # polygon. A modestly coarser retry still goes through NC sweep review.
    sample = .05
    from shapely import get_num_coordinates
    if (copper.length > MAX_TRIM_SITES * sample
            or get_num_coordinates(copper.segmentize(sample)) > MAX_TRIM_SITES):
        sample = COARSE_TRIM_STEP
    sites = {}
    for owner, target in enumerate(targets):
        for ring in [target.exterior, *target.interiors]:
            for x, y in ring.segmentize(sample).coords:
                point = (round(x, 9), round(y, 9))
                if point in sites and sites[point] != owner:
                    raise ValueError("Stykające się obszary miedzi wymagają poprawy projektu.")
                sites[point] = owner
        if len(sites) > MAX_TRIM_SITES:
            raise ValueError(
                "Nie udało się potwierdzić izolacji dla tego rowka. "
                "Zwężanie padów przekracza limit obliczeń. "
                "Sprawdź odstępy na PCB lub wybierz węższy rowek próbny."
            )
    # Break exact collinear/cocircular degeneracies deterministically. GEOS
    # can otherwise omit cell fragments for regular rows of boundary sites.
    # The perturbation is only one NC grid unit, far below MARGIN/TOLERANCE.
    jitter = random.Random(0)
    points = [(x + jitter.uniform(-NC_GRID, NC_GRID),
               y + jitter.uniform(-NC_GRID, NC_GRID)) for x, y in sites]
    cells = list(voronoi_polygons(MultiPoint(points), ordered=True).geoms)
    if len(cells) != len(sites):
        raise ValueError("Nie udało się wyznaczyć środka ciasnych szczelin.")
    groups = [[] for _ in targets]
    for cell, owner in zip(cells, sites.values()):
        groups[owner].append(set_precision(make_valid(cell), .0000001))
    boundaries = []
    for target, group in zip(targets, groups):
        # Overlay rounding can leave nanometre-wide cracks between cells of
        # the SAME owner. Their boundaries become real cutter plunges into
        # pads. Collapse these seams on the NC coordinate grid before taking
        # a boundary; the grid is far below the geometric tolerance.
        territory = unary_union(group).buffer(NC_GRID).buffer(-NC_GRID)
        territory = set_precision(territory, NC_GRID)
        # Voronoi overlay can also leave bounded voids with no generating
        # site. A real hole in an owner's territory must enclose copper of
        # another owner (e.g. a pad inside a ground pour). Preserve those.
        other = copper.difference(target)
        territory = unary_union([
            Polygon(region.exterior, [ring.coords for ring in region.interiors
                    if Polygon(ring).intersects(other)])
            for region in polygons(territory)])
        expanded = target.buffer(diameter/2 + MARGIN, quad_segs=32)
        boundaries.append(expanded.intersection(territory).boundary)
    return continuous_trim_paths(merge_trim_boundaries(boundaries))


def outward_isolation_paths(copper, diameter, stepover):
    """Offset the second lane away from ALL original copper.

    The second lane is at d/2 + margin + stepover. Unioning the expanded
    copper suppresses lanes where adjacent
    lands leave insufficient room, including inside holes. Never move the
    original lane or create an inward lane around a clipped medial line.
    """
    return contour_paths(copper, diameter + 2 * stepover)


def _retired_loop(path, hooks, copper, diameter):
    """Skip a local widening loop around empty stock at a retired thermal end."""
    if not hooks or len(path) < 4 or path[0] != path[-1]:
        return False
    loop = Polygon(path)
    if not loop.is_valid or not loop.disjoint(copper):
        return False
    # Clipping a small closed loop would leave two new blind ends. Skip
    # only a loop whose tool hits the old return and stays local to it.
    return any(loop.exterior.distance(hook) < diameter / 2
               and hook.buffer(diameter).covers(loop) for hook in hooks)


def _protect_bypasses(lanes, bypasses, diameter):
    """Clip only the added lane. Its full cutter disk must miss each strip."""
    guard = union_all(bypasses).buffer(diameter / 2 + MARGIN, quad_segs=32)
    result = []
    for path in lanes:
        line = LineString(path)
        if line.disjoint(guard):
            result.append(path)
            continue
        # Rejoin a closed contour where its original start splits a safe run.
        for part in get_parts(line_merge(line.difference(guard))):
            if part.length > TOLERANCE:
                result.append([[round(x, 5), round(y, 5)] for x, y in part.coords])
    return result


def _order_block(paths):
    """Shorten lifts between intact cuts. Keep the two boundary moves fixed."""
    if len(paths) < 4:
        return paths
    # Prefer shorter travel, with an extra penalty for table movement in Y.
    # Costs are directed: an open trail's exit can be far from its entry.
    cost = [[math.dist(p[-1], q[0]) + .6 * abs(p[-1][1] - q[0][1])
             for q in paths] for p in paths]
    last = len(paths) - 1
    pending = list(range(1, last))
    order = [0]
    while pending:
        following = min(pending, key=cost[order[-1]].__getitem__)
        pending.remove(following)
        order.append(following)
    order.append(last)

    # Bounded 2-opt. Reverse the order of whole contours, never their vertices.
    for _ in range(12):
        best = -1e-8
        swap = None
        for i in range(1, last - 1):
            a, b = order[i-1], order[i]
            reverse = 0
            for j in range(i+1, last):
                p, c, d = order[j-1], order[j], order[j+1]
                reverse += cost[c][p] - cost[p][c]
                delta = reverse + cost[a][c] + cost[b][d] - cost[a][b] - cost[c][d]
                if delta < best:
                    best, swap = delta, (i, j)
        if swap is None:
            break
        i, j = swap
        order[i:j+1] = reversed(order[i:j+1])

    def travel(route):
        legs = [(p[-1], q[0]) for p, q in zip(route, route[1:])]
        return (sum(math.dist(a, b) for a, b in legs),
                sum(abs(a[1] - b[1]) for a, b in legs))

    candidate = [paths[i] for i in order]
    length, y = travel(paths)
    new_length, new_y = travel(candidate)
    return candidate if new_length < length - 1e-8 and new_y <= y + 1e-8 else paths


def order_isolation_paths(paths):
    """Bound memory and work on dense boards. Optimize each lane separately."""
    size = 128
    ordered = list(paths)
    for start in range(0, len(ordered), size):
        ordered[start:start+size] = _order_block(ordered[start:start+size])
    # Removing a short cut can push a long lift across a block boundary.
    # Revisit each boundary once with the same travel and direction guards.
    for boundary in range(size, len(ordered), size):
        start = boundary - size // 2
        ordered[start:start+size] = _order_block(ordered[start:start+size])
    return ordered


def emit_program(paths, profile, clearance, *, outline=None):
    """Emit one linear GRBL operation, with no inherited modal state."""
    tool_parameters(profile)
    content, program = _motion(paths, profile, clearance, outline)
    check_cam_program(profile, program, {})
    return content, program


def _motion(paths, profile, clearance, outline=None):
    conditions = profile["conditions"]
    safe_z = f"G0 Z{clearance:.5f}"
    lines = [f"; BARK_BEETLE_PROFILE {profile['id']} "
             f"{profile['fingerprint']}", "G21", "G90", "G94", "G54",
             safe_z]

    def emit(paths, schedule, kind, explicit):
        spindle = None
        distances = corner_distances(schedule) if kind == "isolation" else ()
        for number, row in enumerate(schedule, 1):
            stop = row.get("stop_before", False)
            if explicit:
                lines.append(f"; BARK_BEETLE_PASS {kind} {number} {int(stop)}")
            if spindle != row["power"] or stop:
                lines.extend(spindle_start(row, spindle is None or stop))
                spindle = row["power"]
            plunge = row.get("travel", {}).get("plunge", conditions["plunge"])
            for path in paths:
                x, y = path[0]
                lines.extend([f"G0 X{x:.5f} Y{y:.5f}",
                              f"G1 Z{-row['depth']:.5f} F{plunge:g}"])
                moves = corner_moves(path, row["feed"],
                                     row.get("corner_feed") if kind == "isolation" else None,
                                     row.get("corner_distance_mm", DEFAULT_CORNER_DISTANCE),
                                     shared_distances=distances)
                lines.extend(f"G1 X{x:.5f} Y{y:.5f} F{str(float(feed)).removesuffix('.0')}"
                             for x, y, feed in moves)
                lines.append(safe_z)

    emit(paths, cut_schedule(profile), "isolation", "cut_passes" in profile)
    if outline is not None:
        lines.extend(["M5", "; BARK_BEETLE_V_OUTLINE", "G21", "G90", "G94", "G54",
                      safe_z])
        emit([outline], v_outline_schedule(profile), "outline", bool(profile.get("outline_passes")))
    lines.extend(["M5", "M30"])
    content = "\n".join(lines) + "\n"
    program = parse_program("isolation.nc", content)
    return content, program


def v_outline_path(stock, diameter):
    """Mark just inside the final PCB edge with the same shallow V-bit cut."""
    x0, y0, x1, y1 = stock.bounds
    inset = diameter / 2 + NC_GRID
    if x1 - x0 <= 2 * inset or y1 - y0 <= 2 * inset:
        raise ValueError("Obrys PCB jest za mały dla szerokości rowka frezu V.")
    loop = ((x0 + inset, y0 + inset), (x1 - inset, y0 + inset),
            (x1 - inset, y1 - inset), (x0 + inset, y1 - inset))
    return [[round(x, 5), round(y, 5)] for x, y in (*loop, loop[0])]


def emitted_paths(program):
    """Reconstruct actual rounded NC movements, independently of CAM paths."""
    position = {"X": None, "Y": None, "Z": None}
    paths = set()
    motion = 0
    for line in program["lines"]:
        words = [(key, float(value)) for key, value
                 in WORD.findall(line["code"])]
        previous = dict(position)
        for key, value in words:
            if key == "G" and value in (0, 1):
                motion = int(value)
            if key in position:
                position[key] = value
        xy = any(key in "XY" for key, value in words)
        if xy and previous["Z"] is not None and previous["Z"] < 0:
            if motion != 1 or position["Z"] != previous["Z"]:
                raise ValueError("Niepoprawny przejazd w materiale.")
            # Identical depth passes cover the same planar segment.
            paths.add(((previous["X"], previous["Y"]),
                       (position["X"], position["Y"])))
        elif xy and (position["Z"] is None or position["Z"] <= 0):
            raise ValueError("Brak wycofania przed przejazdem XY.")
    if not paths:
        raise ValueError("Program nie zawiera ścieżek izolacji.")
    # Reconnect noded segments before buffering. This preserves every NC
    # vertex and avoids two overlapping round end caps per tiny segment.
    return line_merge(unary_union([LineString(pair) for pair in sorted(paths)]))


def verify_sweep(copper, stock, program, diameter, *, allow_loss=False):
    return _measure_sweep(copper, stock, program, diameter, allow_loss=allow_loss)[0]


def rounded_sweep(paths, radius):
    """Offset dense paths independently with the same chord resolution."""
    if len(getattr(paths, "geoms", ())) > 256:
        from shapely import buffer
        return union_all(buffer(get_parts(paths), radius, quad_segs=32))
    return paths.buffer(radius, quad_segs=32)


def _measure_sweep(copper, stock, program, diameter, *, allow_loss=False,
                   edge_ground=None, shared_border=None, missed=None):
    """Reject copper loss, unreachable boundaries and remaining-stock shorts."""
    paths = emitted_paths(program)
    swept = rounded_sweep(paths, diameter / 2)
    loss = swept.intersection(copper.buffer(-.001)).area
    required = copper.boundary
    if edge_ground is not None:
        # Only the external boundary of the verified pour can meet the stock.
        # Its holes, thermal reliefs and every other conductor remain required.
        required = required.difference(edge_ground.exterior)
    if shared_border is not None:
        # Only the reusable section of a verified pour can move. Pad
        # reliefs, mounting voids and all signal edges remain required.
        required = required.difference(shared_border)
    inaccessible = required.difference(swept.buffer(TOLERANCE + MARGIN))
    if missed is not None:
        missed.extend(list(part.coords) for part in get_parts(inaccessible) if part.length)
    findings, notices = [], []
    # Pad trimming permits the cutter footprint to overlap copper from a
    # genuine gap. It never permits a centreline to drill across a copper land.
    intrusion = paths.intersection(copper.buffer(-TOLERANCE))
    if intrusion.length > TOLERANCE:
        point = intrusion.representative_point()
        findings.append({"message": "Środek przejazdu przecina chronioną miedź.",
                         "x": point.x, "y": point.y})
    if loss > .0001:
        point = swept.intersection(copper).representative_point()
        (notices if allow_loss else findings).append({
            "message": "Zwężenie padów i ścieżek: frez usuwa część projektowanej miedzi.",
            "x": point.x, "y": point.y} if allow_loss else {
            "message": "Frez narusza chronioną miedź.", "x": point.x, "y": point.y})
    if inaccessible.length > .02:
        pieces = list(getattr(inaccessible, "geoms", [inaccessible]))
        for part in sorted(pieces, key=lambda item: -item.length)[:20]:
            point = part.interpolate(.5, normalized=True)
            (notices if allow_loss else findings).append({"message": "Frez nie mieści się przy tej "
                             "krawędzi lub w szczelinie.",
                             "x": point.x, "y": point.y})
    remaining = polygons(stock.difference(swept))
    targets = polygons(copper)
    owners = {}
    for index, target in enumerate(targets):
        matches = [number for number, region in enumerate(remaining)
                   if region.intersection(target).area > .0001]
        if len(matches) != 1 or matches[0] in owners:
            point = target.representative_point()
            findings.append({"message": "Pozostała miedź łączy oddzielne "
                             "obszary lub rozcina ścieżkę.",
                             "x": point.x, "y": point.y})
        else:
            owners[matches[0]] = index
    if edge_ground is not None and not any(
        region.covers(stock.boundary) and number in owners
        and targets[owners[number]].equals(edge_ground)
        for number, region in enumerate(remaining)
    ):
        findings.append({"message": "Krawędź PCB nie jest ciągłą częścią masy.",
                         "x": 0, "y": 0})
    return {"passed": not findings, "findings": findings[:30],
            "warnings": notices[:30],
            "protectedIslands": len(targets),
            "copperLossMm2": loss,
            "inaccessibleBoundaryMm": inaccessible.length,
            "toleranceMm": TOLERANCE,
            "scope": "Płaski model 2D; bez sprawdzenia mocowania i Z."}, swept


def isolation_policy(data, directory, copper, transform):
    """Resolve Tractor's checked GND witness after archive and datum validation."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        plan = json.loads(archive.read("copper-plan.json"))
        proof = json.loads(archive.read("copper-readback.json")).get("groundPour")
    policy = plan.get("isolationPolicy")
    if policy is None:
        # Versioned Tractor archives support simplification. Keep unversioned
        # reference patterns exact. Neither grants permission to extend GND.
        return (.004 if plan.get("schemaVersion") == 1 else 0), None
    if not isinstance(policy, dict) or policy.get("version") != 1:
        return 0, None
    epsilon = policy.get("simplifyMm")
    if type(epsilon) not in (int, float) or not 0 <= epsilon <= .004:
        return 0, None
    net = policy.get("groundNet")
    settings = plan["settings"]
    if (net not in ("GND", "/GND") or settings.get("clearanceGroups")
            or settings.get("keepIslands") is True
            or not isinstance(proof, dict) or proof.get("net") != net):
        return epsilon, None
    from monitor.stock_pours import verified_region
    digest = hashlib.sha256((directory / "copper.gbr").read_bytes()).hexdigest()
    return epsilon, verified_region(proof, polygons(copper), transform["matrix"], digest)


def ground_loop(paths, ground, radius, *, widening=False):
    """Only omit a unique, closed path following the entire external pour."""
    if ground is None or not paths:
        return None
    band = ground.exterior.buffer(radius + MARGIN + TOLERANCE)
    matches = []
    for i, path in enumerate(paths):
        if path[0] != path[-1]:
            continue
        line = LineString(path)
        if widening:
            # The expanded copper union can also wrap a nearby signal pad.
            # Only its complete outer shell is redundant, never a hole.
            if line.is_ring and Polygon(path).covers(ground):
                matches.append(i)
            continue
        if (band.covers(line) and line.distance(ground) >= radius - NC_GRID
                and line.hausdorff_distance(ground.exterior) <= 1.6 * radius + MARGIN):
            matches.append(i)
    return matches[0] if len(matches) == 1 else None


def simplify_paths(paths, epsilon):
    """Keep cut starts, exits and closed loops. Never collapse a short path."""
    if not epsilon:
        return paths
    result = []
    for path in paths:
        line = LineString(path)
        simple = line.simplify(epsilon, preserve_topology=True)
        if (len(simple.coords) < len(path) and simple.is_closed == line.is_closed
                and simple.coords[0] == tuple(path[0]) and simple.coords[-1] == tuple(path[-1])):
            result.append([list(p) for p in simple.coords])
        else:
            result.append(path)
    return result


def optimize_isolation(paths, content, program, checks, baseline, copper, stock, profile,
                       diameter, clearance, trimmed, epsilon, ground, emit=emit_program):
    """Try a bounded reduction, then retain the checked baseline on any regression."""
    fallback = paths, content, program, checks, baseline, None, 0
    if not checks["passed"] or checks["copperLossMm2"] > .0001:
        return fallback
    skip = ground_loop(paths, ground, diameter / 2) if len(paths) > 1 else None
    base = [path for i, path in enumerate(paths) if i != skip]
    ground = ground if skip is not None else None
    # Compare like-for-like coverage. A pre-existing inaccessible portion of
    # the outer boundary cannot pay for lost coverage at a signal pad.
    if (ground is None and not epsilon) or baseline.intersection(copper).area > .0001:
        return fallback
    limit = checks["inaccessibleBoundaryMm"]
    if ground is not None:
        required = copper.boundary.difference(ground.exterior)
        limit = required.difference(baseline.buffer(TOLERANCE + MARGIN)).length
    original_time = milling_motion(program)["fixedSeconds"]
    for tolerance in dict.fromkeys((epsilon, epsilon / 2, 0)):
        candidate = simplify_paths(base, tolerance)
        if candidate == paths:
            continue
        try:
            code, proposed = emit(candidate, profile, clearance)
            if (len(proposed["lines"]) >= len(program["lines"])
                    or milling_motion(proposed)["fixedSeconds"] > original_time + .01):
                continue
            test, sweep = _measure_sweep(copper, stock, proposed, diameter,
                                         allow_loss=trimmed, edge_ground=ground)
            if (not test["passed"] or test["inaccessibleBoundaryMm"] > limit + TOLERANCE
                    or sweep.intersection(copper).area > .0001):
                continue
        except ValueError:
            continue
        return candidate, code, proposed, test, sweep, ground, tolerance if candidate != base else 0
    return fallback


def mechanical_preview(data, project, clearance, directory):
    """Validate the board datum without computing or requiring V-bit paths."""
    copper, stock = read_archive(data, project, directory)
    copper, stock, transform = transform_geometry(
        copper, stock, project["side"])
    preview = {"bounds": list(stock.bounds), "paths": [],
               "copper": [[list(region.exterior.coords),
                            *[list(ring.coords) for ring in region.interiors]]
                           for region in polygons(copper)]}
    report = {"engine": ENGINE, "transform": transform,
              "clearanceMm": clearance,
              "checks": {"passed": True, "findings": [],
                         "scope": "mechanical board geometry only"},
              "operations": {"isolation": "not_requested",
                             "drilling": "not_prepared",
                             "outline": "not_prepared"}}
    return report, preview


def _has_mounting(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return "mounting-holes.json" in archive.namelist()


def _stock_owners(original, stock, swept, additions, cutouts, *, tangencies=None):
    """Recheck the rounded cutter sweep against the unmodified Gerber."""
    if tangencies is not None and swept.intersection(original).area >= .0001:
        return False
    remaining = polygons(stock.difference(swept))
    assigned = {}
    for conductor in polygons(original):
        # A common line is tangent on both sides. Decimal Gerber and NC
        # coordinates can differ by a few binary ulps after mirroring.
        # Resolve only round-off (one ten-thousandth of an NC grid unit).
        def covers(area):
            if area.covers(conductor) or area.buffer(1e-9).covers(conductor):
                return True
            # Only a verified thermal turn or exact-fit common line can
            # spend one NC grid unit. Recheck the actual rounded G-code.
            return (tangencies is not None and area.buffer(NC_GRID).covers(conductor)
                    and tangencies.covers(conductor.difference(area.buffer(1e-9))))

        hits = [i for i, area in enumerate(remaining)
                if area.intersects(conductor) and covers(area)]
        if len(hits) != 1 or hits[0] in assigned:
            return False
        assigned[hits[0]] = conductor
    for owner, is_ground, edge, piece in additions:
        if not any(original_part.equals(owner) and remaining[i].covers(piece)
                   and (not edge or is_ground and remaining[i].covers(stock.boundary))
                   for i, original_part in assigned.items()):
            return False
    return all(not remaining[i].intersects(cutouts) for i in assigned)


def generate(data, project, profile, clearance, directory, *, allow_pad_trim=False,
             isolation_passes=1, isolation_overlap_percent=None, overcut_mm=0):
    """Return evidence and NC only if every planar and format gate passes."""
    diameter = tool_parameters(profile)[0]
    return _plan(data, project, profile, clearance, directory, diameter, emit_program,
                 allow_pad_trim, isolation_passes, isolation_overlap_percent, overcut_mm)


def _plan(data, project, profile, clearance, directory, diameter, emit,
          allow_pad_trim, isolation_passes, isolation_overlap_percent, overcut_mm,
          grow=True, reuse=True):
    from monitor.stock_pours import grow_pours
    from monitor.pour_channels import fallback_reliefs, shared_pour
    depth, conditions = profile["depth"], profile["conditions"]
    schedule = cut_schedule(profile)
    levels = [row["depth"] for row in schedule]
    passes = validate_isolation_passes(isolation_passes)
    if isolation_overlap_percent is None:
        isolation_overlap_percent = 50 if passes == 2 else 0
    overlap = validate_isolation_overlap(passes, isolation_overlap_percent)
    stepover = diameter * ((100 - overlap) / 100) if passes == 2 else 0
    copper, stock = read_archive(data, project, directory)
    copper, stock, transform = transform_geometry(
        copper, stock, project["side"])
    original = copper
    from monitor.pad_isolation import audit, finish, fitted_attempts, read_policy
    rule = read_policy(data, directory, transform["matrix"])
    epsilon, ground = isolation_policy(data, directory, copper, transform)
    original_ground = ground
    growth = None
    channel = None
    joined = 0
    if grow and reuse and profile.get("outline_feed") is None:
        try:
            channel = shared_pour(data, project, directory, transform, copper,
                                  stock, diameter, ground, epsilon)
        except GEOSException:
            channel = None
            reuse = False
    if profile.get("outline_feed") is not None:
        ground = None
    elif grow and channel is None:
        try:
            growth = grow_pours(data, project, directory, transform, copper, stock,
                                copper.buffer(diameter + MARGIN), diameter, ground)
        except GEOSException:
            growth = None
    if growth:
        copper, ground, additions, cutouts = growth
    # A legacy outer loop can be skipped only when the pour encircles all
    # copper. On mechanical boards the expansion also guards mounting holes.
    if not channel and ground is not None and (not Polygon(ground.exterior).covers(copper)
                                               or not growth and _has_mounting(data)):
        ground = None
    # Solve the normal single-pass operation first. Widening may not change
    # that operation's cutter geometry, paths or accepted copper loss.
    if channel:
        shared, shared_mm = channel.paths, channel.common_mm
    else:
        contours = contour_paths(copper, diameter)
        shared, shared_mm = common_isolation(contours, copper, diameter)
    paths = order_isolation_paths(shared)
    content, program = emit(paths, profile, clearance)
    # Expanded pours can contain inaccessible concave corners. Reuse the
    # existing advisory check for these only if there is zero copper loss.
    trimmed = bool((growth or channel) and allow_pad_trim)
    border = channel.shared_border if channel else None
    edge_ground = ground if channel and channel.ground else None
    checks, swept = _measure_sweep(copper, stock, program, diameter, allow_loss=trimmed,
                                   edge_ground=edge_ground, shared_border=border)
    if not channel and shared is not contours and (
            not checks["passed"] or swept.intersection(copper).area > .0001):
        shared_mm = 0
        paths = order_isolation_paths(contours)
        content, program = emit(paths, profile, clearance)
        checks, swept = _measure_sweep(copper, stock, program, diameter,
                                       allow_loss=trimmed)
    if growth and (not checks["passed"] or swept.intersection(copper).area > .0001):
        return _plan(data, project, profile, clearance, directory, diameter, emit,
                     allow_pad_trim, isolation_passes, isolation_overlap_percent, overcut_mm,
                     grow=False, reuse=reuse)
    fitted = False
    fitted_turns, turn_witness = 0, None
    if (not channel and not checks["passed"] and allow_pad_trim
            and dense_contours(copper)):
        # A numerical margin can seal an otherwise machinable gap. Try
        # fitting the full cutter before the bounded Voronoi trim solver.
        from monitor.fitted_isolation import fitted_trials
        try:
            for trial, witness, turns in fitted_attempts(
                    fitted_trials(copper, stock, diameter), rule, data, project,
                    directory, transform["matrix"], copper, original_ground, diameter):
                ordered = order_isolation_paths(trial)
                code, proposed = emit(ordered, profile, clearance)
                test, cut = _measure_sweep(
                    copper, stock, proposed, diameter, allow_loss=True
                )
                if (test["passed"] and stock.covers(cut)
                        and cut.intersection(copper).area <= .0001
                        and (witness is None or cut.buffer(TOLERANCE).covers(witness))):
                    paths, content, program = ordered, code, proposed
                    checks, swept = test, cut
                    shared_mm = 0
                    fitted = trimmed = True
                    fitted_turns, turn_witness = turns, witness
                    break
        except (ValueError, GEOSException):
            # The original planner owns all failure and review decisions.
            pass
    if not channel and not checks["passed"] and allow_pad_trim:
        shared_mm = 0
        paths = order_isolation_paths(trimmed_contour_paths(copper, diameter))
        content, program = emit(paths, profile, clearance)
        checks, swept = _measure_sweep(copper, stock, program, diameter, allow_loss=True)
        trimmed = True
    before_paths, before_program, before_swept = paths, program, swept
    recovery = None
    if channel:
        used = epsilon
    else:
        used = 0
        if not fitted:
            paths, content, program, checks, swept, edge_ground, used = optimize_isolation(
                paths, content, program, checks, swept, copper, stock, profile, diameter,
                clearance, trimmed, epsilon, ground, emit)
        if checks["passed"]:
            recovery = fallback_reliefs(data, project, directory, transform, original,
                                        original_ground, diameter, swept, stock)
        if recovery:
            # A local trim elsewhere never authorizes shaving another land.
            # Test the extra cuts after feed splitting and NC rounding.
            extra, required, tangencies = recovery
            previous = swept
            paths = order_isolation_paths(paths + extra)
            content, program = emit(paths, profile, clearance)
            checks, swept = _measure_sweep(copper, stock, program, diameter,
                                           allow_loss=trimmed, edge_ground=edge_ground)
            added = swept.difference(previous.buffer(1e-9))
            # Ignore exact boundary contact, just as in _stock_owners.
            loss = added.intersection(copper.buffer(-1e-9))
            outside = added.difference(stock)
            if (not outside.is_empty or loss.area >= .0001 or
                    (loss.area > 1e-12 and (tangencies is None or not tangencies.covers(loss)))):
                point = (loss if outside.is_empty else outside).representative_point()
                checks["passed"] = False
                checks["findings"].append({"message": "Niebezpieczne cięcie przy padzie termicznym.",
                                           "x": point.x, "y": point.y})
            before_paths, before_program, before_swept = paths, program, swept
    additional = []
    if passes == 2 and checks["passed"]:
        first_swept = swept
        lanes = outward_isolation_paths(copper, diameter, stepover)
        skip = ground_loop(lanes, edge_ground, diameter/2 + stepover, widening=True)
        additional = [path for i, path in enumerate(lanes)
                      if i != skip and LineString(path).buffer(diameter/2, quad_segs=32)
                      .difference(first_swept).area > .0001
                      and not (channel and _retired_loop(path, channel.retired_hooks,
                                                        copper, diameter))]
        if channel and channel.bypasses:
            additional = _protect_bypasses(additional, channel.bypasses, diameter)
        additional = remaining_lanes(additional, first_swept, diameter)
        paths = paths + order_isolation_paths(additional)
        content, program = emit(paths, profile, clearance)
        checks, swept = _measure_sweep(copper, stock, program, diameter, allow_loss=trimmed,
                                       edge_ground=edge_ground, shared_border=border)
        extra_loss = swept.intersection(copper.difference(first_swept))
        checks["wideningCopperLossMm2"] = extra_loss.area
        if extra_loss.area > .0001:
            point = extra_loss.representative_point()
            checks["findings"].append({
                "message": "Dodatkowy przejazd narusza projektowaną miedź.",
                "x": point.x, "y": point.y})
            checks["passed"] = False
    extended = 0
    if overcut_mm and checks["passed"]:
        from monitor.cam_finishing import extend_grooves
        candidate, count = extend_grooves(paths, overcut_mm)
        code, proposed = emit(candidate, profile, clearance)
        verified, covered = _measure_sweep(copper, stock, proposed, diameter,
                                           allow_loss=trimmed, edge_ground=edge_ground,
                                           shared_border=border)
        if (verified["passed"] and covered.difference(swept).intersection(copper).area < .0001
                and swept.difference(covered.buffer(.0001)).is_empty):
            paths, content, program, extended = candidate, code, proposed, count
            checks.update(verified)
            swept = covered
    # Recovery, widening or a join extension must not convert a fitted
    # no-loss solution into an unreviewed trim or an out-of-stock cut.
    if fitted and checks["passed"] and (recovery or passes == 2 or overcut_mm):
        damage = swept.intersection(copper)
        outside = swept.difference(stock)
        if damage.area > .0001 or not outside.is_empty:
            point = (outside if not outside.is_empty
                     else damage).representative_point()
            checks["passed"] = False
            checks["findings"].append({
                "message": "Dodatkowy przejazd narusza miedź lub granicę PCB.",
                "x": point.x, "y": point.y})
    if recovery and not swept.buffer(TOLERANCE).covers(required):
        point = required.difference(swept.buffer(TOLERANCE)).representative_point()
        checks["passed"] = False
        checks["findings"].append({"message": "Niepełny rowek przy padzie termicznym.",
                                   "x": point.x, "y": point.y})
    if channel:
        try:
            joined = (channel.verify(original, stock, swept)
                      if checks["passed"] else None)
        except GEOSException:
            joined = None
        if joined is None:
            return _plan(data, project, profile, clearance, directory, diameter, emit,
                         allow_pad_trim, passes, overlap, overcut_mm, reuse=False)
    if growth:
        # All new copper is optional. Reject the entire candidate on loss,
        # a disconnected edge, out-of-stock travel or failed ownership.
        if (not checks["passed"] or swept.intersection(copper).area > .0001
                or not stock.covers(swept)
                or any(edge for _, _, edge, _ in additions) and edge_ground is None
                or not _stock_owners(original, stock, swept, additions, cutouts)):
            return _plan(data, project, profile, clearance, directory, diameter, emit,
                         allow_pad_trim, isolation_passes, isolation_overlap_percent, overcut_mm,
                         grow=False, reuse=reuse)
    # Preview, estimate and production share this stage. Original Gerber
    # ownership and the actual rounded cutter sweep remain authoritative.
    auto = None
    missed = []
    if rule and checks["passed"] and swept.intersection(original).area <= .0001:
        baseline = swept
        paths, content, program, candidate, auto = finish(
            rule, data, project, directory, transform["matrix"], original, stock,
            paths, content, program, swept, diameter, emit, profile, clearance,
            allow_growth=not (channel or growth or edge_ground or passes > 1 or
                              overcut_mm or profile.get("outline_feed") is not None))
        auto["thermalTurns"] = fitted_turns
        if auto["groundToEdge"]:
            edge_ground = original_ground
        if candidate is not baseline:
            if auto["mergedIslands"] or auto["singleLaneStrips"]:
                # Only a previously swept boundary in the validated growth
                # area can be retired. Keep all other accessibility warnings.
                border = baseline.difference(candidate).buffer(MARGIN + TOLERANCE)
            checks, swept = _measure_sweep(
                copper, stock, program, diameter, allow_loss=trimmed, edge_ground=edge_ground,
                shared_border=border, missed=missed)
            if (not stock.covers(swept) or swept.intersection(original).area > .0001
                    or (turn_witness is not None and not swept.buffer(TOLERANCE).covers(turn_witness))
                    or (recovery and not swept.buffer(TOLERANCE).covers(required))
                    or (channel and channel.verify(original, stock, swept) is None)
                    or (growth and not _stock_owners(original, stock, swept, additions, cutouts))):
                raise ValueError("Nie potwierdzono ochrony miedzi i połączeń termicznych.")
        residual = audit(rule, data, project, transform["matrix"], original, stock, swept, auto)
        if residual:
            point = residual[0][-1].representative_point()
            checks["passed"] = False
            checks["findings"].insert(0, {"message":
                "Pozostała wyspa między padami. Sprawdź odstępy i rowek przy " +
                ", ".join(auto["unresolved"][:16]) + ".", "x": point.x, "y": point.y})
    outline = None
    if checks["passed"] and profile.get("outline_feed") is not None:
        final_edge = v_outline_schedule(profile)[-1]
        edge_depth, edge_feed, edge_power = (final_edge[key] for key in ("depth", "feed", "power"))
        edge_diameter, _, _ = tool_parameters({**profile, "depth": edge_depth})
        outline = v_outline_path(stock, edge_diameter)
        outline_loss = LineString(outline).buffer(edge_diameter/2, quad_segs=32).intersection(copper)
        if outline_loss.area > .0001:
            point = outline_loss.representative_point()
            checks["findings"].append({"message": "Obrys frezem V narusza projektowaną miedź.",
                                       "x": point.x, "y": point.y})
            checks["passed"] = False
        else:
            content, program = emit(paths, profile, clearance, outline=outline)
    if checks["passed"] and (passes == 2 or outline):
        baseline_paths = before_paths
        if passes == 2:
            baseline_paths = before_paths + order_isolation_paths([
                path for path in lanes if LineString(path).buffer(diameter/2, quad_segs=32)
                .difference(before_swept).area > .0001])
        _, before_program = emit(baseline_paths, profile, clearance, outline=outline)
    review = None
    removed = GeometryCollection()
    if allow_pad_trim:
        removed = copper.intersection(swept)
        if removed.area <= .0001:
            removed = GeometryCollection()
        changes = []
        for target in polygons(copper):
            loss = target.intersection(swept)
            if loss.area > .0001:
                point = loss.representative_point()
                changes.append({"x": point.x, "y": point.y,
                    "areaMm2": loss.area, "percent": loss.area/target.area*100})
        if checks["passed"] and changes:
            review = {"kind": "pad-trim/v1", "removedAreaMm2": removed.area,
                      "affectedIslands": changes, "requiresAcceptance": True}
            review["id"] = hashlib.sha256(json.dumps({
                "source": project, "profile": profile["fingerprint"],
                "passes": passes, "overlapPercent": overlap,
                "program": content, "review": review}, sort_keys=True).encode()).hexdigest()
    preview = {"bounds": list(stock.bounds), "paths": paths + ([outline] if outline else []),
               "copper": [[list(region.exterior.coords),
                            *[list(ring.coords) for ring in region.interiors]]
                           for region in polygons(copper)],
               "removedCopper": [[list(region.exterior.coords),
                                  *[list(ring.coords) for ring in region.interiors]]
                                 for region in polygons(removed)],
               "padTrimReviewId": review["id"] if review else None}
    if missed and emit is _motion:
        preview["missedEdges"] = missed
    report = {"engine": ENGINE, "transform": transform,
              "autoIsolation": auto,
              "diameterMm": diameter, "depthMm": depth,
              "depthPasses": len(levels), "depthLevelsMm": levels,
              "cutPasses": schedule,
              "isolation": {"passes": passes, "overlapPercent": overlap,
                            "stepOverMm": stepover,
                            "nominalWidthMm": diameter + stepover,
                            "widthIsNominal": True,
                            "direction": "outward",
                            "additionalContours": len(additional)},
              "overcut": {"lengthMm": overcut_mm, "joins": extended},
              "clearanceMm": clearance, "conditions": conditions,
              "numerics": {"offsetMarginMm": MARGIN,
                           "voronoiUnionGridMm": NC_GRID,
                           "voronoiSitePerturbationMm": NC_GRID,
                           "trimPathGridMm": TRIM_PATH_GRID,
                           "simplificationMm": .004,
                           "gerberArcErrorMm": .001},
              "checks": checks, "boundsMm": program["bounds_mm"],
              "commands": len(program["lines"]),
              "optimization": {"beforeCommands": len(before_program["lines"]),
                               "commonLineMm": shared_mm,
                               "beforeMotion": profile_motion(before_program, profile),
                               "simplifyMm": used,
                               "groundToEdge": edge_ground is not None,
                               "sharedPour": channel is not None,
                               "fittedContours": fitted,
                               "sharedPourFallback": not reuse,
                               "recoveredThermalPaths": len(recovery[0]) if recovery else 0,
                               "mergedIslands": sum(not edge for _, _, edge, _ in additions) if growth else (
                                   joined + (auto["mergedIslands"] - int(auto["groundToEdge"]) if auto else 0)),
                               "mergedOtherPours": sum(not g for _, g, _, _ in additions) if growth else (
                                   joined if channel and not channel.ground else 0)},
              "millingMotion": profile_motion(program, profile) if checks["passed"] else None,
              "vOutline": {"feedMmMin": edge_feed, "depthMm": edge_depth, "power": edge_power,
                           "diameterMm": edge_diameter, "passes": v_outline_schedule(profile)}
                          if outline and checks["passed"] else None,
              "padTrimReview": review,
              "operations": {"isolation": "ready" if checks["passed"]
                             else "blocked", "drilling": "not_prepared",
                             "outline": "not_prepared"}}
    return report, preview, content if checks["passed"] else None

# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
