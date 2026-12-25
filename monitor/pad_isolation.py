"""Local stock decisions for checked Tractor packages, in machined-side mm.

A condition on the original PCB authorizes a trial, never an NC release.
Reclassify the actual emitted sweep, including gaps below the cleanup threshold.
"""
import hashlib
from functools import lru_cache
import io
import json
import math
from typing import NamedTuple
import zipfile

from gerbonara import GerberFile
from gerbonara.apertures import CircleAperture
from gerbonara.utils import MM
from shapely import (STRtree, affinity, buffer, get_parts, line_merge, union_all)
from shapely.geometry import LineString, Point, Polygon, box

from monitor.cam_geometry import (MARGIN, TOLERANCE, NC_GRID, emitted_paths,
                                  ground_loop, polygons)
from monitor.pour_channels import _classify_necks, _quarter_turn, _thermal_paths
from monitor.stock_pours import _cutouts, _pads, native_pour, verified_region
from monitor.project_bundle import read_bundle


class PadPolicy(NamedTuple):
    windows: list
    protected: object
    zone: dict | None
    auto: dict
    proof: dict
    policy: dict
    settings: dict


class OwnershipError(ValueError):
    """A proposed change joined or separated original conductor bodies."""


def read_policy(data, directory, matrix):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        plan = json.loads(archive.read("copper-plan.json"))
        proof = json.loads(archive.read("copper-readback.json"))
    auto = proof.get("autoIsolation")
    policy = plan.get("isolationPolicy")
    settings = plan["settings"]
    if (not auto or not isinstance(policy, dict) or policy.get("version") != 1
            or settings.get("keepIslands") is not False or settings.get("clearanceGroups")
            or proof.get("stockPointsMm")):
        return None
    if (not isinstance(auto, dict) or auto.get("version") != 1 or auto.get("gerberSha256") !=
            hashlib.sha256((directory / "copper.gbr").read_bytes()).hexdigest()):
        raise ValueError("Przelicz reguły izolacji dla aktualnego Gerbera.")
    windows = []
    for ref, axis, *coords in auto["windows"]:
        if (axis not in (0, 1) or len(coords) != 4 or
                not all(math.isfinite(x) and abs(x) < 1e5 for x in coords)):
            raise ValueError("Nieprawidłowa geometria odstępu między padami.")
        windows.append((ref, axis, affinity.affine_transform(box(*coords), matrix)))
    guards = [Polygon(r[0], r[1:]) for r in auto["protected"]]
    if any(not p.is_valid or p.is_empty for p in guards):
        raise ValueError("Nieprawidłowa strefa ochronna PCB.")
    protected = affinity.affine_transform(union_all(guards), matrix)
    zone = native_pour({"statistics": {"sharedPour": auto.get("zone")}})
    return PadPolicy(windows, protected, zone, auto, proof, policy, settings)


def classify(copper, stock, sweep):
    """Match components by area. Never use a representative point for shorts."""
    remaining = polygons(stock.difference(sweep))
    tree = STRtree(remaining)
    assigned = {}
    for i, conductor in enumerate(polygons(copper)):
        hits = [int(j) for j in tree.query(conductor, predicate="intersects")
                if remaining[j].intersection(conductor).area > 1e-7]
        if len(hits) != 1 or hits[0] in assigned:
            raise OwnershipError("Po izolacji lub wierceniu wykryto zwarcie lub przerwę w miedzi.")
        assigned[hits[0]] = i
    return ({i: remaining[j] for j, i in assigned.items()},
            [p for j, p in enumerate(remaining) if j not in assigned])


@lru_cache(maxsize=32)
def _tangent_points(r):
    """Choose integer NC points near the middle of each KiCad relief facet.

    Split the long tangent at an intermediate chord. The half-facet length
    lies between r*tan(pi/32) and r*tan(pi/16). Stay inside that interval
    and minimize outward rounding along the facet normal.
    """
    points = [(r, math.ceil(r * math.tan(math.pi / 32)))]
    for step, sign in ((1, 1), (3, -1), (3, 1)):
        angle = step * math.pi / 16
        c, s = math.cos(angle), math.sin(angle)
        candidates = []
        for offset in range(math.ceil(.11 * r), math.floor(.16 * r)):
            y = round(r * s + sign * offset * c)
            x = math.ceil((r - y * s) / c)
            candidates.append((x * c + y * s - r, x, y))
        _, x, y = min(candidates)
        points.append((x, y))
    return points + [(y, x) for x, y in reversed(points)]


def _fitted_corner(x, y, sx, sy, radius):
    r = round(radius / NC_GRID)
    if r < 100 or any(abs(v - round(v, 5)) > 1e-9 for v in (x, y, radius)):
        return _quarter_turn(x, y, sx, sy, radius)
    return [(round(x + sx * u * NC_GRID, 5), round(y + sy * v * NC_GRID, 5))
            for u, v in _tangent_points(r)]


def fitted_attempts(trials, rule, data, project, directory, matrix, copper, owner, diameter):
    """Try continuous thermal turns before the unmodified fitted fallback."""
    zone = rule.zone if rule else None
    valid = (zone and zone["net"] in ("GND", "/GND")
             and abs(zone["thermalGapMm"] - diameter) < 1e-8)
    masks = _cutouts(data, project, matrix, diameter + .025, copper) if valid else None
    if masks:
        radius = diameter / 2
        holes = masks[0].union(rule.protected)
        regions = polygons(copper)
        bodies = []
        for proof in rule.auto.get("groundBodies", []):
            part = verified_region(proof, regions, matrix, rule.auto["gerberSha256"])
            if part is not None and proof.get("net") == zone["net"]:
                bodies.append(part)
        if not bodies and owner is not None:
            bodies.append(owner)
        flashes = list(_pads(directory / "copper.gbr", matrix))
    for paths in trials:
        original = paths
        witnesses = []
        count = 0
        for part in bodies if masks else ():
            pads = union_all([p for p in flashes if p.intersects(part)])
            if pads.is_empty:
                continue
            signals = union_all([p for p in regions if not p.equals(part)])
            slots, loops, keep = [], [], []
            for path in paths:
                line = LineString(path)
                if (len(path) == 2 and line.dwithin(pads, radius + NC_GRID)
                        and not line.dwithin(signals, radius - 1e-9)):
                    slots.append(line)
                elif line.is_closed and line.length < diameter:
                    loops.append(line)
                else:
                    keep.append(path)
            arms, turns, required, _ = _thermal_paths(
                pads, slots, loops, part, signals, holes, holes, (), radius,
                corner=_fitted_corner)
            if turns:
                # Check the whole displaced sweep after NC emission, including
                # faceted loops. A failed trial always retains the original.
                surviving = {id(line) for line in arms}
                removed = [line for line in slots + loops if id(line) not in surviving]
                witnesses.extend([*required, *buffer(removed, radius, quad_segs=32)])
                paths = keep + [list(p.coords) for p in arms + turns]
                count += len(turns)
        if count:
            yield paths, union_all(witnesses), count
        yield original, None, 0


def remnants(windows, floating):
    tree = STRtree(floating)
    for ref, axis, gap in windows:
        for i in sorted(tree.query(gap, predicate="intersects")):
            for patch in polygons(gap.intersection(floating[i])):
                if patch.area > 1e-7:
                    yield ref, axis, gap, floating[i], patch


def _crossings(filename, matrix):
    for obj in GerberFile.open(filename).objects:
        if (type(obj).__name__ != "Line" or not obj.polarity_dark
                or not obj.attrs or not obj.attrs.get(".N")
                or not isinstance(obj.aperture, CircleAperture) or obj.aperture.hole_dia):
            continue
        t = obj.converted(MM)
        line = LineString([(t.x1, t.y1), (t.x2, t.y2)])
        yield affinity.affine_transform(line, matrix), t.aperture.diameter / 2


def _strip(axis, gap, island, tracks, regions, diameter):
    """Retire only the trace-side cut of a contained strip. Keep the pad-side
    lane intact. No connection to a remote island or a second track is allowed.
    """
    if not gap.buffer(MARGIN * 2).covers(island):
        return None
    coord = 1 - axis
    lo, hi = gap.bounds[coord], gap.bounds[coord + 2]
    if hi - lo < 2 * diameter:
        return None
    left, right = island.bounds[axis], island.bounds[axis + 2]
    if right - left > diameter or island.area < .1 * diameter * (hi - lo):
        return None
    for line, radius in tracks:
        b = line.bounds
        if (b[axis] != b[axis+2] or b[coord] > lo or b[coord+2] < hi
                or not gap.intersects(line)):
            continue
        center = b[axis]
        sign = 1 if left > center else -1
        face = center + sign * radius
        if abs((left if sign == 1 else right) - face - sign * diameter) > .025:
            continue
        start = face + sign * diameter / 2
        a, b = start - diameter / 4, start + diameter / 4
        clip = box(a, lo, b, hi) if not axis else box(lo, a, hi, b)
        owners = [i for i, region in enumerate(regions) if region.covers(line)]
        if len(owners) == 1 and clip.distance(regions[owners[0]]) >= diameter / 4 - 1e-8:
            return clip, owners[0]
    return None


def _pocket(patch, diameter):
    """One continuous, symmetric zigzag over just the unassigned patch."""
    x, y, a, b = patch.bounds
    flip = a - x > b - y
    if flip:
        x, y, a, b = y, x, b, a
    width = a - x
    # Cover the end corners with round caps, allowing for NC quantization.
    count = max(1, math.ceil(width / (.96 * diameter)))
    if count > 128:
        return None
    route = []
    for i in range(count):
        u = x + (i + .5) * width / count
        pair = [(u, y), (u, max(y + .001, b))]
        route.extend(pair[::-1] if i % 2 else pair)
    return [(v, u) for u, v in route] if flip else route


def _cut(paths, mask):
    """Split only through cuts. Preserve coincident rails and their order."""
    for path in paths:
        line = LineString(path)
        if not mask.intersects(line):
            yield path
            continue
        for part in get_parts(line_merge(line.difference(mask))):
            if part.length > NC_GRID:
                yield list(part.coords)


def _trial_sweep(program, radius):
    # Buffer each connected path separately. GEOS rotates the polygonal
    # end caps differently for an entire MultiLineString. Compare like
    # with like here and recheck the complete NC in _measure_sweep.
    return union_all(buffer(get_parts(emitted_paths(program)), radius, quad_segs=32))


def _emit(paths, emit, model, clearance, radius):
    code, program = emit(paths, model, clearance)
    sweep = _trial_sweep(program, radius)
    return code, program, sweep

def _grow(paths, sweep, copper, stock, owner, pads, excluded, radius,
          width, thermal, edge, emit, model, clearance):
    """Reuse the already cut opposite bank of a redundant pour closure."""
    before, free = classify(copper, stock, sweep)
    regions = polygons(copper)
    index = next(i for i, p in enumerate(regions) if p.equals(owner))
    other = union_all([p for i, p in enumerate(regions) if i != index])
    skip = ground_loop(paths, owner, radius) if edge else None
    tree = STRtree(free)
    removed = set()
    for i, path in enumerate(paths):
        line = LineString(path)
        # Keep the entire relief, even at thermal corners opening to the edge.
        if (line.dwithin(pads, radius + thermal + MARGIN + TOLERANCE)
                or line.dwithin(excluded, radius + TOLERANCE)):
            continue
        if i == skip:
            removed.add(i)
        elif (not line.is_closed and line.length <= 32 * radius and
              line.dwithin(owner, radius + MARGIN + TOLERANCE)):
            near = tree.query(line, predicate="dwithin", distance=radius + .001)
            if len(near) and all(free[j].disjoint(excluded) for j in near):
                removed.add(i)
    if not removed or len(paths) == len(removed):
        return None
    trial = [p for i, p in enumerate(paths) if i not in removed]
    code, program, cut = _emit(trial, emit, model, clearance, radius)
    try:
        after, _ = classify(copper, stock, cut)
    except OwnershipError:
        return None
    land = after[index]
    joined = [p for p in free if land.intersection(p).area > 1e-7]
    added = land.difference(before[index])
    # Never use an existing connection to justify growth into a keepout,
    # an unassigned neck that feeds another body, or loss of signal coverage.
    tolerance = MARGIN + TOLERANCE
    if (not joined or added.intersects(excluded)
            or (skip in removed and not land.covers(stock.boundary))
            or (skip not in removed and added.intersects(stock.boundary))
            or (not other.is_empty and added.distance(other) < 2 * radius - TOLERANCE)
            or any(not before[i].buffer(TOLERANCE).covers(p)
                   for i, p in after.items() if i != index)
            or other.boundary.intersection(sweep.buffer(tolerance)).difference(
                cut.buffer(tolerance)).length > TOLERANCE
            or _classify_necks(land, owner, width, joined, copper=copper)[0]):
        return None
    return trial, code, program, cut, len(joined), skip in removed


def finish(rule, data, project, directory, matrix, copper, stock, paths,
           code, program, sweep, diameter, emit, model, clearance, *, allow_growth):
    """Only alter unused stock. All paths run through the production emitter."""
    windows, protected, zone, auto, proof, policy, settings = rule
    radius = diameter / 2
    regions = polygons(copper)
    filename = directory / "copper.gbr"
    masks = _cutouts(data, project, matrix, diameter + .025, copper)
    stats = {"windows": len(windows), "mergedIslands": 0, "groundToEdge": False,
             "singleLaneStrips": 0, "pockets": 0, "unresolved": []}
    original_program, original_sweep = program, sweep
    sweep = _trial_sweep(program, radius)
    before, floating = classify(copper, stock, sweep)
    stats["before"] = len(floating)
    stats["affected"] = sorted({r for r, *_ in remnants(windows, floating)})
    if masks is None:
        return paths, code, program, original_sweep, {**stats, "unresolved": stats["affected"]}
    excluded = protected.union(masks[0])
    matching = (policy.get("mergePours") is True
                and abs(settings["clearanceMm"] - diameter) < 1e-8
                and (not zone or abs(zone["clearanceMm"] - diameter) < 1e-8))
    if matching and allow_growth and zone:
        witnesses = auto if auto["protected"] else proof
        gnd = zone["net"] in ("GND", "/GND")
        targets = ([witnesses.get("groundPour")] if gnd else witnesses.get("pours", []))
        for witness in targets:
            if not witness or witness.get("net") != zone["net"]:
                continue
            owner = verified_region(witness, regions, matrix, auto["gerberSha256"])
            if owner is None:
                continue
            pads = union_all([p for p in _pads(filename, matrix) if p.intersects(owner)])
            edge = (gnd and policy.get("groundNet") == zone["net"] and
                    Polygon(owner.exterior).covers(copper) and protected.is_empty)
            trial = _grow(paths, sweep, copper, stock, owner, pads, excluded,
                          radius, zone["minFillMm"], zone["thermalGapMm"],
                          edge, emit, model, clearance)
            if trial:
                paths, code, program, sweep, joins, edge = trial
                stats["mergedIslands"] += joins
                stats["groundToEdge"] |= edge
                before, floating = classify(copper, stock, sweep)

    if matching and allow_growth:
        tracks = list(_crossings(filename, matrix))
        clips = []
        allowed = {}
        for ref, axis, gap, island, patch in remnants(windows, floating):
            if gap.dwithin(excluded, diameter):
                continue
            match = _strip(axis, gap, island, tracks, regions, diameter)
            if match:
                clip, index = match
                clips.append(clip)
                allowed.setdefault(index, []).append(gap.buffer(MARGIN * 2))
        if clips:
            trial = list(_cut(paths, union_all(clips)))
            proposed, result, cut = _emit(trial, emit, model, clearance, radius)
            try:
                owners, free = classify(copper, stock, cut)
            except OwnershipError:
                owners, free = {}, floating
            if len(free) < len(floating) and all(p.difference(before[i]).difference(
                    union_all(allowed.get(i, []))).area < 1e-7 for i, p in owners.items()):
                paths, code, program, sweep = trial, proposed, result, cut
                stats["singleLaneStrips"] = len(floating) - len(free)
                before, floating = owners, free

    routes = []
    for ref, axis, gap, island, patch in remnants(windows, floating):
        route = _pocket(patch, diameter)
        if not route or patch.intersects(protected):
            continue
        line = LineString(route)
        if (line.distance(copper) > radius + MARGIN and not line.dwithin(excluded, radius)
                and stock.covers(line.buffer(radius + MARGIN))):
            routes.append(route)
    if routes:
        from monitor.cam_geometry import order_isolation_paths
        trial = paths + order_isolation_paths(routes)
        proposed, result, cut = _emit(trial, emit, model, clearance, radius)
        extra = cut.difference(sweep)
        if (extra.intersection(copper).area < 1e-10 and extra.disjoint(excluded)
                and all(extra.intersection(p).area < 1e-7 for p in before.values())):
            paths, code, program, sweep = trial, proposed, result, cut
            stats["pockets"] = len(routes)
    _, floating = classify(copper, stock, sweep)
    stats["after"] = len(floating)
    stats["unresolved"] = sorted({r for r, *_ in remnants(windows, floating)})
    return paths, code, program, original_sweep if program is original_program else sweep, stats


def openings(bundle, matrix):
    """Use the same mechanical inventory in the preview and the NC gate."""
    cuts = [Point(h["x"], h["y"]).buffer(h["diameterMm"]/2) for h in bundle["holes"]]
    for h in bundle["mounting"]:
        cuts.append(affinity.scale(Point(h["x"], h["y"]).buffer(1),
                                   h["size"][0]/2, h["size"][1]/2))
    for h in bundle["slots"]:
        cuts.append(LineString(h["slotEnds"]).buffer(h["diameterMm"]/2))
    return affinity.affine_transform(union_all(cuts), matrix)


def audit(rule, data, project, matrix, copper, stock, sweep, stats):
    _, free = classify(copper, stock, sweep)
    stats["after"] = len(free)
    residual = list(remnants(rule.windows, free))
    bundle = read_bundle(data, project, required=True)
    if not bundle["unsupported"]:
        holes = openings(bundle, matrix)
        drilled, free = classify(copper, stock.difference(holes), sweep)
        stats["afterDrilling"] = len(drilled)
        residual.extend(remnants(rule.windows, free))
    stats["unresolved"] = sorted({r for r, *_ in residual})
    return residual
