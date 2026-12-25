"""One cutter groove between verified fill and conductors inside it.

The Gerber remains immutable. Only a native uncut zone can cede its internal
border to the signal contour. All program checks use the emitted, rounded XY.
"""
from dataclasses import dataclass
import hashlib
import io
import json
import math
import zipfile

from shapely import STRtree, get_parts, line_merge, minimum_bounding_radius, union_all
from shapely.geometry import LineString, Polygon, box
from shapely.ops import substring
from shapely.prepared import prep

from monitor.stock_pours import (_cutouts, _pads, native_pour, pour_obstacles,
                                 routed_centers, verified_region)


@dataclass
class SharedPour:
    paths: list
    common_mm: float
    owner: Polygon
    ground: bool
    protected: object
    witness: tuple
    shared_border: object
    islands: list
    width: float
    bypasses: tuple = ()
    tangencies: object = None
    obstacles: object = None
    retired_hooks: tuple = ()

    def verify(self, copper, stock, sweep):
        """Check tool coverage, stock ownership and every new island join."""
        from monitor.cam_geometry import _stock_owners, polygons, TOLERANCE

        cover = prep(sweep.buffer(TOLERANCE))
        if (not stock.covers(sweep)
                or not _stock_owners(copper, stock, sweep, [], self.protected,
                                     tangencies=self.tangencies)
                or any(not cover.covers(area) for area in self.witness)):
            return None
        land = next((p for p in polygons(stock.difference(sweep))
                     if p.contains(self.owner.representative_point())), None)
        if (land is None or any(not land.covers(p) for p in self.bypasses)
                or (self.ground and not land.covers(stock.boundary))
                or (not self.ground and land.intersects(stock.boundary))):
            return None
        # Rounding, widening and overcuts can change a strip's attachment.
        joined = [p for p in self.islands if p.intersects(land)]
        weak, _ = _classify_necks(land, self.owner, self.width, joined, copper=copper,
                                  obstacles=self.obstacles)
        if weak:
            return None
        return len(joined)


def _reachable(land, owner, width):
    """Regions reachable from existing metal through a full-width neck."""
    return union_all([p for p in get_parts(land.buffer(-width / 2))
                      if p.intersects(owner)]).buffer(width / 2)


def _classify_necks(land, owner, width, joined, *, copper=None, obstacles=None):
    """Keep return strips and proven dead ends made of unused copper."""
    from monitor.cam_geometry import MARGIN, TOLERANCE

    if not joined:
        return [], ()
    full = _reachable(land, owner, width)
    weak = [p for p in joined if p.disjoint(full)]
    if not weak:
        return [], ()

    # Discard point contacts and sub-tolerance cusps for this proof only.
    # Remove all narrow parts at once. One weak piece cannot anchor another.
    stable = land.buffer(-TOLERANCE)
    boundaries = [p.boundary for p in get_parts(stable.intersection(full))
                  if p.area and p.intersects(owner)]
    strips = get_parts(stable.difference(full))
    index = STRtree(strips)
    # Intersecting both sides of the same Gerber edge can leave roundoff
    # slivers. This allowance is far below the program's coordinate grid.
    original = prep(owner.buffer(1e-9))

    def optional(strip, pocket):
        contacts = []
        for boundary in boundaries:
            contact = line_merge(strip.boundary.intersection(boundary))
            ends = [arc for arc in get_parts(contact) if arc.length > TOLERANCE]
            if not ends:
                continue
            if contacts:  # Never bridge two different full-width bodies.
                return False
            contacts = ends
        if len(contacts) >= 2:
            return any(contacts[0].distance(end) > TOLERANCE for end in contacts[1:])
        # A single attachment may end only in surplus stock. Reject a pad,
        # a track, a second body or an unverified pocket. The morphological
        # opening can round the mouth slightly inside the original pour.
        if (len(contacts) != 1 or copper is None or not pocket.disjoint(copper)
                or not strip.intersection(pocket).area):
            return False
        native = strip.intersection(copper)
        if native.is_empty:
            return True
        if not original.covers(native):
            return False
        mouth = contacts[0].buffer(MARGIN + TOLERANCE)
        if mouth.covers(native):
            return True
        # Opening a rounded bank with a fill-width disk can leave a small
        # cap of the verified pour on the stock side. Prove a single root,
        # bounded by one fill disk and free of flashed or drawn features.
        # Do not shrink the opening or relax the width for an actual feed.
        return (obstacles is not None and native.geom_type == "Polygon"
                and not native.interiors and minimum_bounding_radius(native) <= width / 2
                and native.intersection(contacts[0]).length > TOLERANCE
                and not len(obstacles.query(native, predicate="intersects")))

    isolate, bypasses = [], {}
    for pocket in weak:
        hits = index.query(pocket, predicate="intersects")
        if len(hits) == 1 and optional(strips[hits[0]], pocket):
            bypasses[hits[0]] = strips[hits[0]]
        else:
            isolate.append(pocket)
    return isolate, tuple(bypasses.values())


def _required_arcs(arcs, fixed, pad_guard, pad_gap, radius, *, clipped_ends=None):
    """Keep entire mechanical contours but only the local pad relief cuts."""
    from monitor.cam_geometry import TOLERANCE

    for arc in arcs:
        if arc.intersects(fixed):
            yield arc
            continue
        if not arc.intersects(pad_guard):
            continue
        if arc.is_closed or pad_guard.covers(arc):
            yield arc
            continue
        # A pad and a neighbouring track may share one long contour.
        # Compare the swept disks in the original relief, including corners.
        clipped = line_merge(arc.intersection(pad_guard))
        required = arc.buffer(radius, quad_segs=32).intersection(pad_gap)
        if (clipped.is_empty or any(p.length <= TOLERANCE for p in get_parts(clipped))
                or not clipped.buffer(radius, quad_segs=32).buffer(1e-9).covers(required)):
            yield arc
        else:
            if clipped_ends is not None:
                # Only a synthetic endpoint may be retired. A real junction
                # can also happen to sit exactly on the guard boundary.
                clipped_ends.update(p.coords[0] for p in get_parts(clipped.boundary)
                                    if p.distance(arc.boundary) > TOLERANCE)
            yield from get_parts(clipped)


def _quarter_turn(x, y, sx, sy, radius):
    """Intersections of tangents to a cutter-radius turn around a pad corner.

    The straight sides are tangent at 0 and 90 degrees. The intermediate
    normals bisect four equal sectors, as on a faceted KiCad zone corner.
    A chord through points on the circle would shave the pad.
    """
    from monitor.cam_geometry import NC_GRID

    normals = [i * math.pi / 16 for i in (0, 1, 3, 5, 7, 8)]
    for a, b in zip(normals, normals[1:]):
        half = (a + b) / 2
        length = radius / math.cos((b - a) / 2)
        u = round(x + sx * length * math.cos(half), 5)
        v = round(y + sy * length * math.sin(half), 5)
        # Round away from the pad if the nearest grid point would turn
        # either of the two tangent segments into a chord.
        candidates = []
        for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1)):
            px, py = u + sx * dx * NC_GRID, v + sy * dy * NC_GRID
            distances = [sx * (px-x) * math.cos(t) + sy * (py-y) * math.sin(t)
                         for t in (a, b)]
            if min(distances) >= radius - 1e-9:
                candidates.append((max(distances), round(px, 5), round(py, 5)))
        _, px, py = min(candidates)
        yield px, py


def _slot_ends(corners, slots, radius, *, tip_fraction=.5):
    """Map each pad corner and outward axis to a unique arm and its far end."""
    from monitor.cam_geometry import NC_GRID

    arms = {}
    for i, slot in slots:
        if slot is None or len(slot.coords) != 2:
            continue
        for k, (x, y, sx, sy) in enumerate(corners):
            for axis in (0, 1):
                base = (x + sx * radius, y) if axis == 0 else (x, y + sy * radius)
                a, b = sorted(slot.coords, key=lambda p: math.dist(p, base))
                if (max(abs(p[axis] - base[axis]) for p in (a, b)) <= NC_GRID
                        and math.dist(a, base) < radius * tip_fraction
                        and (b[1-axis] - base[1-axis]) * (sy, sx)[axis] < -radius / 2):
                    key = k, axis
                    arms[key] = (i, b) if key not in arms else None
    return arms


def _clipped_end(line, boundary, clipped_ends, corner, axis, radius, reach):
    """Split off a single guard-clipped hook without moving the far junction."""
    from monitor.cam_geometry import NC_GRID

    if line.is_closed or not line.is_simple:
        return None
    ends = [p for p in get_parts(line.boundary) if boundary.covers(p)]
    if len(ends) != 1 or ends[0].coords[0] not in clipped_ends:
        return None
    # Work in the corner's local frame. The slot is normal to 'axis',
    # the adjoining contour crosses the gate one tool diameter inboard.
    x, y, sx, sy = corner

    def point(u, v):
        a, b = (u, v) if axis == 0 else (v, u)
        return x + sx * a, y + sy * b

    if ends[0].distance(LineString([point(-radius, reach), point(reach, reach)])) > NC_GRID:
        return None
    gate = LineString([point(-2*radius, radius - NC_GRID),
                       point(-2*radius, reach - radius)])
    hit = line.intersection(gate)
    if hit.is_empty or hit.geom_type != "Point":
        return None
    if line.coords[0] != ends[0].coords[0]:
        line = line.reverse()
    cut = line.project(hit)
    if cut < radius or line.length - cut < radius:
        return None
    hook = substring(line, 0, cut)
    local = box(*point(-2*radius, 0), *point(reach, reach))
    if not local.buffer(NC_GRID).covers(hook):
        return None
    return hook, substring(line, cut, line.length)


def _clipped_bridge(corner, axis, pad, arm, near, paths, slot_count, clipped_ends,
                    fixed, radius, reach, owner):
    """Find a guard-clipped return between a corner arm and a shorter blind slot."""
    from monitor.cam_geometry import NC_GRID

    # axis is normal to the missing slot. Work on this half of this pad
    # only. A second possible slot or return makes the join ambiguous.
    x, y, sx, sy = corner
    sign = (sx, sy)[axis]
    half = abs(pad.centroid.coords[0][1-axis] - corner[1-axis])

    def local(point):
        return (sign * (point[axis] - corner[axis]),
                -(sy, sx)[axis] * (point[1-axis] - corner[1-axis]))

    stubs, returns = [], []
    for i in near:
        line = paths[i]
        if line is None or line.is_closed or not line.is_simple:
            continue
        ends = (line.coords[0], line.coords[-1])
        if i < slot_count:
            if (len(line.coords) == 2
                    and all(abs(u - radius) <= NC_GRID and 0 < v <= half
                            for u, v in map(local, ends))):
                stubs.append((i, max(ends, key=lambda p: local(p)[1])))
        elif (all(p in clipped_ends for p in ends)
              and all(abs(u - reach) <= NC_GRID for u, _ in map(local, ends))
              and all(0 <= u <= reach + NC_GRID and -reach <= v <= half
                      for u, v in map(local, line.coords))
              and line.disjoint(fixed)):
            returns.append(i)
    if len(stubs) > 1 or len(returns) != 1:
        return None
    bridge = paths[returns[0]]
    if bridge.distance(paths[arm[0]]) >= 2 * radius:
        return None
    if stubs:
        if bridge.distance(paths[stubs[0][0]]) >= 2 * radius:
            return None
        return stubs[0], returns[0], None

    # A wider opening can leave only the clipped return. Reconstruct the
    # missing half-slot only if a real, flat spoke spans the entire gap.
    def point(u, v):
        a, b = (u, -v) if axis == 0 else (-v, u)
        return x + sx*a, y + sy*b

    ray = LineString([point(radius, 0), point(radius, half)])
    hit = ray.intersection(owner)
    if hit.is_empty:
        return None
    wall = hit.distance(ray.interpolate(0))
    if (wall < 2 * radius or not owner.buffer(1e-9).covers(
            LineString([point(0, wall), point(2 * radius, wall)]))):
        return None
    end = wall - radius - .001
    if not bridge.buffer(radius / 2).covers(LineString([point(radius, 0), point(radius, end)])):
        return None
    # The outer half of the round tool cap is allowed to leave extra
    # attached fill at the spoke, as on a normal blind slot.
    cap = box(*point(radius, end), *point(2 * radius, wall))
    return (returns[0], point(radius, end)), None, cap


def _shared_return(corner, axis, target, near, paths, slot_count, clipped_ends, fixed,
                   rails, radius, reach):
    """Recognize a short hooked return onto an existing signal separator."""
    from monitor.cam_geometry import NC_GRID, TOLERANCE
    from shapely.geometry import Point

    x, y, sx, sy = corner
    # Follow the perpendicular shared groove for one radius into the
    # straight side. Merely touching a crossing line is not a match.
    if axis == 0:
        inside = x - sx*radius, y + sy*radius
    else:
        inside = x + sx*radius, y - sy*radius
    local = box(x - sx*radius, y - sy*radius, x + sx*reach, y + sy*reach).buffer(NC_GRID)
    rail = LineString([target, inside])
    if not rails.intersection(rail.envelope.buffer(radius)).buffer(1e-8).covers(rail):
        return None
    matches = []
    for i in near:
        line = paths[i]
        if (i < slot_count or line is None or line.is_closed or not line.is_simple
                or not local.covers(line) or not line.disjoint(fixed)):
            continue
        ends = [line.coords[0], line.coords[-1]]
        if (any(Point(p).distance(rails) <= NC_GRID for p in ends)
                and all(p in clipped_ends or Point(p).distance(rails) <= TOLERANCE
                        for p in ends)):
            matches.append((i, target))
    return matches[0] if len(matches) == 1 else None


def _thermal_paths(pads, slots, contours, owner, signals, fixed, holes, strips, radius,
                   *, clipped_ends=(), retired_hooks=None, rails=None, corner=_quarter_turn):
    """Join matching slot ends only at verified rectangular thermal lands."""
    from monitor.cam_geometry import MARGIN, NC_GRID, TOLERANCE

    # Keep every untouched path, including the ends against the spokes.
    remaining = list(slots) + list(contours)
    index = STRtree(remaining)
    turns, required, errors = [], [], []
    error_area = 0.0
    blocked = union_all([signals, holes, *strips])
    native = prep(owner.buffer(1e-9))
    for pad in get_parts(pads):
        if not pad.equals(pad.envelope) or not native.covers(pad):
            continue
        gap = pad.buffer(2 * radius, quad_segs=32)
        near = sorted(index.query(gap, predicate="intersects"))
        if len(near) < 2:
            continue
        # A corner has two possible slot ends. Axis is the outward normal.
        corners = [(x, y, sx, sy) for x, sx in ((pad.bounds[0], -1), (pad.bounds[2], 1))
                   for y, sy in ((pad.bounds[1], -1), (pad.bounds[3], 1))]
        curves = [list(corner(*c, radius)) for c in corners]
        slots_here = [(i, remaining[i]) for i in near if i < len(slots)]
        arms = _slot_ends(corners, slots_here, radius)
        short = (_slot_ends(corners, slots_here, radius, tip_fraction=2/3)
                 if rails is not None else {})
        if not arms and not short:
            continue
        # Restrict numerical tangencies to the outer quadrants, away from
        # the rectangular pad and from every spoke on its straight sides.
        quadrants = union_all([box(x, y, x + 3*sx*radius, y + 3*sy*radius)
                               for x, y, sx, sy in corners])

        before = len(turns)

        def join(first, last, points, side=None, split=None, cap=None, shared=False):
            nonlocal error_area
            if not first or not last:
                return
            ids = [first[0], last[0]] + ([] if side is None else [side])
            if len(set(ids)) != len(ids) or any(remaining[i] is None for i in ids):
                return
            path = LineString([(round(x, 5), round(y, 5))
                               for x, y in (first[1], *points, last[1])])
            if (not path.is_simple or path.distance(pads) < radius - 1e-9
                    or path.distance(blocked) < radius - 1e-9
                    or path.distance(owner) < radius - NC_GRID):
                return
            sweep = path.buffer(radius, quad_segs=32)
            # Only the specified radial gap belongs to this pad. The ends
            # of a clipped neighbouring contour outside it can be omitted.
            replaced = [remaining[i] for i in ids]
            if split is not None:
                replaced[1] = split[0]
            old = union_all(replaced).buffer(radius, quad_segs=32)
            keep = old
            clipped = shared or side is not None or split is not None or cap is not None
            if clipped:
                # Never drop part of another pad's relief or an adjacent
                # mechanical cut when retiring the redundant curved ends.
                if old.intersects(pads.difference(pad).buffer(2 * radius)) or old.intersects(holes):
                    return
                keep = old.intersection(gap)
                if cap is not None:
                    keep = keep.difference(cap)
            if not sweep.buffer(TOLERANCE).covers(keep):
                return
            # A tangent and the faceted pour edge can round to opposite
            # sides of one NC coordinate. Never spend that grid on a pad.
            error = sweep.intersection(owner)
            if error.area > 1e-12:
                if error_area + error.area >= .0001 or error.difference(quadrants).area > 1e-12:
                    return
                errors.append(error.intersection(quadrants))
                error_area += error.area
            turns.append(path)
            required.append(keep)
            if retired_hooks is not None and clipped:
                # The optional wider offset is made from the original Gerber.
                # Do not let it plunge back into the return we just retired.
                excess = old.difference(gap.union(sweep.buffer(TOLERANCE)))
                if not excess.is_empty:
                    retired_hooks.append(excess)
            for i in ids:
                remaining[i] = None
            if split is not None:
                remaining[last[0]] = split[1]

        for k, curve in enumerate(curves):
            join(arms.get((k, 0)), arms.get((k, 1)), curve)

        # One open side can have two short hooks left by the old contour.
        # Replace that side together with its two adjacent thermal arms.
        reach = 2 * radius + MARGIN + TOLERANCE
        boundary = pad.buffer(reach, join_style="mitre").boundary.buffer(NC_GRID)
        for k, j, axis in ((0, 1, 0), (2, 3, 0), (0, 2, 1), (1, 3, 1)):
            if (k, axis) in arms or (j, axis) in arms:
                continue
            a, b = curves[k], curves[j]
            if axis == 0:
                a = a[::-1]
            else:
                b = b[::-1]
            edge = LineString([a[-1], b[0]])
            candidates = [i for i in near if i >= len(slots) and remaining[i] is not None
                          and not remaining[i].is_closed and remaining[i].disjoint(fixed)
                          and edge.hausdorff_distance(remaining[i]) <= reach
                          and boundary.covers(remaining[i].boundary)]
            if len(candidates) == 1:
                join(arms.get((k, 1-axis)), arms.get((j, 1-axis)), a + b, candidates[0])

        # A pad facing a signal at one groove width already has a separator
        # on that side. Finish the blind arm on it in one tangent move.
        if short:
            for (k, axis), arm in short.items():
                if not arm or remaining[arm[0]] is None or (k, 1-axis) in short:
                    continue
                curve = list(curves[k] if axis == 0 else curves[k][::-1])
                match = _shared_return(corners[k], axis, curve[-1], near, remaining, len(slots),
                                       clipped_ends, fixed, rails, radius, reach)
                if match is not None:
                    # The exact separator nodes the last tangent. Extend the
                    # incoming tangent by one NC unit so that its rounded
                    # inner offset stays outside the rectangular corner.
                    start = list(curve[0])
                    start[1-axis] += corners[k][3-axis] * NC_GRID
                    curve[0] = tuple(start)
                    join(arm, match, curve[:-1], shared=True)

        # A long contour can meet a shared cut at its other end. Only
        # replace the local hook and its one perpendicular blind slot.
        for (k, axis), arm in arms.items():
            if not clipped_ends or not arm or remaining[arm[0]] is None or (k, 1-axis) in arms:
                continue
            # Two synthetic ends on the same guard can leave a U-shaped
            # detour and a separate blind slot. Keep both spoke ends and
            # prove coverage of all three original sweeps inside the gap.
            bridge = _clipped_bridge(corners[k], 1-axis, pad, arm, near, remaining,
                                     len(slots), clipped_ends, fixed, radius, reach, owner)
            if bridge is not None:
                stub, side, cap = bridge
                first, last = (arm, stub) if axis == 0 else (stub, arm)
                join(first, last, curves[k], side, cap=cap)
                continue
            matches = []
            for i in near:
                line = remaining[i]
                if i < len(slots) or line is None or not line.disjoint(fixed):
                    continue
                split = _clipped_end(line, boundary, clipped_ends, corners[k], axis, radius, reach)
                if split is not None:
                    matches.append((i, split))
            if len(matches) == 1:
                i, split = matches[0]
                # Stay tangent through the exact corner before blending
                # into the offset contour, including on mirrored turns.
                x, y, sx, sy = corners[k]
                curve = ([*curves[k], (x, y + sy*radius)] if axis == 0 else
                         [*curves[k][::-1], (x + sx*radius, y)])
                join(arm, (i, split[1].coords[0]), curve, split=split)

        # Facet intersections can leave a closed micro-loop at a corner
        # already swept by the tangent turn. Protect all other lands.
        for i in near:
            loop = remaining[i]
            if (loop is None or not loop.is_closed or loop.length >= 2 * radius
                    or not quadrants.covers(loop) or not gap.covers(loop)):
                continue
            sweep = loop.buffer(radius, quad_segs=32)
            # Only a single opening bordering this very land can be
            # retired. Never drop a separate mandatory pocket.
            if (sweep.intersects(blocked) or sweep.intersects(pads.difference(pad))
                    or not any(Polygon(ring).covers(loop) and ring.intersects(pad)
                               for ring in getattr(owner, "interiors", ()))):
                continue
            keep = sweep.intersection(gap)
            if any(path.buffer(radius, quad_segs=32).covers(loop)
                   and path.buffer(radius + TOLERANCE, quad_segs=32).covers(keep)
                   for path in turns[before:]):
                required.append(keep)
                remaining[i] = None

    if not turns:
        return [*contours, *slots], [], [], None
    return ([p for p in remaining if p is not None], turns, required,
            union_all(errors).buffer(1e-8) if errors else None)


def _capsule_turns(axis, end_radius, radius, owner):
    """Circumscribe a flashed obround, stopping at its actual copper spokes."""
    from monitor.cam_geometry import TOLERANCE, NC_GRID

    tangent = end_radius + radius
    step = math.acos(tangent / (tangent + TOLERANCE))
    count = math.ceil(math.pi / (4 * step))
    if not 2 <= count <= 96:
        return
    direction = math.atan2(axis.coords[1][1] - axis.coords[0][1],
                           axis.coords[1][0] - axis.coords[0][0])
    blocked = owner.buffer(radius - 1.5 * NC_GRID, quad_segs=32)
    # Facets must stay outside the actual land even after NC rounding.
    # Retry a small outward bias only if both walls can accommodate it.
    for bias in (0, .2, .4, .6):
        half = math.pi / (4 * count)
        length = (tangent + bias * NC_GRID) / math.cos(half)
        pts = []
        for j in (1, 0):
            x, y = axis.coords[j]
            for k in range(-count, count):
                angle = direction + (1-j)*math.pi + (2*k+1)*half
                pts.append((x + length*math.cos(angle), y + length*math.sin(angle)))
        line = LineString([*pts, pts[0]])
        parts = get_parts(line_merge(line.difference(blocked)))
        if not 2 <= len(parts) <= 4 or any(p.length < radius for p in parts):
            continue
        paths = [LineString([(round(x, 5), round(y, 5))
                             for x, y in substring(p, .001, p.length-.001).coords])
                 for p in parts]
        if all(p.distance(axis) >= tangent - 1e-9
               and p.distance(owner) >= radius - NC_GRID for p in paths):
            yield paths


def _join_obrounds(obrounds, pads, retained, turns, required, owner, signals,
                    holes, strips, radius, stock, tangencies):
    """Replace straight fragments and local return loops only at proven oval lands."""
    from monitor.cam_geometry import MARGIN, NC_GRID, TOLERANCE

    for pad in obrounds:
        if not any(pad.equals(p) for p in get_parts(pads)):
            continue
        x, y, u, v = pad.bounds
        r = min(u-x, v-y) / 2
        axis = LineString([(x+r, y+r), (u-r, v-r)])
        if (axis.length < 2 * radius or r <= TOLERANCE
                or not owner.covers(axis.buffer(r - TOLERANCE, quad_segs=96))):
            continue
        gap = axis.buffer(r + 2*radius, quad_segs=96)
        guard = pad.buffer(2*radius + MARGIN + TOLERANCE + NC_GRID, join_style="mitre")
        # A long contour continuing elsewhere must never be shortened here.
        local = [line for line in retained if guard.covers(line)
                 and line.distance(axis) <= r + radius + MARGIN + NC_GRID]
        if len(local) < 2:
            continue
        old = union_all(local).buffer(radius, quad_segs=32)
        blocked = union_all([holes, signals, *strips,
                             pads.difference(pad).buffer(2 * radius)])
        if old.intersects(blocked):
            continue
        keep = old.intersection(gap)
        for arcs in _capsule_turns(axis, r, radius, owner):
            sweep = union_all(arcs).buffer(radius, quad_segs=32)
            if (not stock.covers(sweep) or sweep.intersects(blocked)
                    or not sweep.buffer(TOLERANCE).covers(keep)):
                continue
            # Only the outer faceted wall can spend the NC rounding budget.
            # The inner land and the spokes stay outside it at both ends.
            outside = axis.buffer(r + 2*radius - TOLERANCE, quad_segs=96)
            error = sweep.intersection(owner)
            if error.area >= .0001 or error.intersection(outside).area > 1e-12:
                continue
            band = sweep.buffer(NC_GRID).difference(outside)
            tangencies = band if tangencies is None else tangencies.union(band)
            retained[:] = [line for line in retained if line not in local]
            turns.extend(arcs)
            required.append(keep)
            break
    return tangencies


def _contour(ring, copper, radius, tolerance):
    """Test every shortcut against the Gerber, on the emitted XY grid."""
    # Even a tiny preliminary simplification can remove a needed waypoint.
    # The facets of a polygonal buffer lie inside the true tool radius at
    # corners, so testing a chord against that buffer can miss a collision.
    pts = [(round(x, 5), round(y, 5)) for x, y in ring.coords]
    result = [pts[0]]
    pending = [(0, len(pts) - 1)]
    while pending:
        i, j = pending.pop()
        a, b = pts[i], pts[j]
        if j - i <= 1:
            if b != result[-1]:
                result.append(b)
            continue
        if a == b:
            k = (i + j) // 2
        else:
            x, y = a
            dx, dy = b[0] - x, b[1] - y

            def deviation(index):
                px, py = pts[index]
                return abs(dx * (py - y) - dy * (px - x))

            k = max(range(i + 1, j), key=deviation)
            if (deviation(k) <= tolerance * math.hypot(dx, dy)
                    and not copper.dwithin(LineString((a, b)), radius - 1e-9)):
                result.append(b)
                continue
        pending.extend(((k, j), (i, k)))
    return result


def _owner(data, directory, transform, copper, ground, diameter):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        plan = json.loads(archive.read("copper-plan.json"))
        proof = json.loads(archive.read("copper-readback.json"))
    policy = plan.get("isolationPolicy")
    settings = plan["settings"]
    zone = native_pour(plan)
    if (not isinstance(policy, dict) or policy.get("version") != 1
            or policy.get("mergePours") is not True or not isinstance(zone, dict)
            or settings.get("keepIslands") is not False
            or settings.get("clearanceGroups") or proof.get("stockPointsMm")):
        return None
    gap, width, thermal = (zone.get(key) for key in
                           ("clearanceMm", "minFillMm", "thermalGapMm"))
    if (type(settings.get("clearanceMm")) not in (float, int)
            or not .01 <= settings["clearanceMm"] <= 2
            or abs(gap - diameter) > 1e-8
            or abs(settings["clearanceMm"] - gap) > 1e-8):
        return None
    net = zone["net"]
    is_ground = net in ("GND", "/GND")
    if is_ground:
        if ground is None or policy.get("groundNet") != net:
            return None
        owner = ground
    else:
        proofs = proof.get("pours")
        if (not isinstance(proofs, list) or len(proofs) != 1
                or not isinstance(proofs[0], dict) or proofs[0].get("net") != net):
            return None
        digest = hashlib.sha256((directory / "copper.gbr").read_bytes()).hexdigest()
        owner = verified_region(proofs[0], list(get_parts(copper)),
                                transform["matrix"], digest)
    if owner is None or not owner.interiors:
        return None
    # A peripheral signal pad can make a dent in the outer GND loop.
    # The entire board edge must still belong to that same verified GND.
    limit = owner.convex_hull if is_ground else Polygon(owner.exterior)
    if not limit.covers(copper):
        return None
    return owner, is_ground, width, thermal, zone


def _relief_slots(owner, signals, guard, diameter):
    """A blind thermal slot needs a centreline even when its offset vanishes."""
    from monitor.cam_geometry import common_separators

    return [slot for slot in common_separators(owner, diameter, stop_at_spokes=True)
            if guard.intersects(slot)
            and (signals.is_empty or slot.distance(signals) >= diameter / 2 - 1e-8)]


def fallback_reliefs(data, project, directory, transform, copper, ground, diameter, sweep, stock):
    """Recover missing pad cuts independently of routing and pour expansion."""
    from monitor.cam_geometry import MARGIN, TOLERANCE, polygons, unique_cut_paths

    verified = _owner(data, directory, transform, copper, ground, diameter)
    if verified is None or abs(verified[3] - diameter) > 1e-8:
        return None
    owner = verified[0]
    matrix = transform["matrix"]
    masks = _cutouts(data, project, matrix, diameter + .025, copper)
    if masks is None:
        return None
    holes, _ = masks
    obrounds = []
    pads = union_all([p for p in _pads(directory / "copper.gbr", matrix,
                                       obrounds=obrounds, net=verified[4]["net"])
                      if p.intersects(owner)])
    if pads.is_empty:
        return None
    signals = union_all([p for p in polygons(copper) if not p.equals(owner)])
    guard = pads.buffer(diameter + MARGIN + TOLERANCE, join_style="mitre")
    radius = diameter / 2
    slots = [slot for slot in _relief_slots(owner, signals, guard, diameter)
             if slot.disjoint(holes) and slot.distance(pads) >= radius - 1e-9]
    if not slots:
        return None
    # Keep blind ends and join adjacent arms just as on the primary route.
    # The fallback owns no optional stock and cannot retire existing contours.
    arms, turns, required, tangencies = _thermal_paths(
        pads, slots, [], owner, signals, holes, holes, (), radius)
    tangencies = _join_obrounds(obrounds, pads, arms, turns, required, owner,
                                signals, holes, (), radius, stock, tangencies)
    covered = prep(sweep.buffer(TOLERANCE))
    missing = [list(line.coords) for line in (*arms, *turns)
               if not covered.covers(line.buffer(radius, quad_segs=32))]
    if not missing:
        return None
    witness = union_all([union_all(arms + turns).buffer(radius, quad_segs=32), *required])
    return unique_cut_paths(missing), witness, tangencies


def _rail_contacts(rails, copper, signals, radius):
    """Local rounding budget only along a proven full-width straight cut."""
    from monitor.cam_geometry import NC_GRID

    bands = []
    for rail in rails:
        # Use the actual Gerber, including the pour and neighbours, before
        # snapping or splitting at feed changes. Never forgive a narrow gap.
        distance = rail.distance(copper)
        if radius - 1e-9 <= distance < radius + NC_GRID:
            # Include the disk at a noded endpoint, not just its sidewalls.
            bands.append(rail.buffer(radius + NC_GRID, quad_segs=32))
    if bands:
        contact = signals.intersection(union_all(bands))
        if not contact.is_empty:
            # Match the ownership check's binary roundoff guard on the
            # original copper edge after polygon intersection/union.
            return contact.buffer(1e-9)
    return None


def _share_routed_edges(arcs, pads, direct, owner, tracks, fixed, diameter):
    """One signal contour can already isolate all exposed sides of a routed pad."""
    from monitor.cam_geometry import TOLERANCE

    if not direct:
        return arcs
    candidates = []
    for pad in get_parts(pads):
        key = round(pad.centroid.x, 6), round(pad.centroid.y, 6)
        if key in direct and pad.equals(pad.envelope) and owner.buffer(1e-9).covers(pad):
            candidates.append(pad)
    if not candidates:
        return arcs
    rails = [LineString(p) for p in tracks]
    index = STRtree(rails)

    def redundant(arc):
        if arc.is_closed or not arc.is_simple or arc.intersects(fixed):
            return False
        near = [p for p in candidates if p.buffer(2*diameter, join_style="mitre").covers(arc)]
        if len(near) != 1 or arc.distance(pads.difference(near[0])) < 1.5*diameter:
            return False
        # Both ends must already land on the same continuous signal cut.
        # Its disk must overlap every disk of the redundant return.
        for i in index.query(arc, predicate="dwithin", distance=TOLERANCE):
            rail = rails[i]
            if (all(p.distance(rail) <= TOLERANCE for p in get_parts(arc.boundary))
                    and rail.buffer(diameter - TOLERANCE).covers(arc)):
                return True
        return False

    return [arc for arc in arcs if not redundant(arc)]


def shared_pour(data, project, directory, transform, copper, stock, diameter,
                ground, tolerance):
    """Derive one first lane; return None for the conservative contour planner."""
    from monitor.cam_geometry import (MARGIN, TOLERANCE, common_isolation,
                                      polygons, unique_cut_paths)

    verified = _owner(data, directory, transform, copper, ground, diameter)
    if verified is None:
        return None
    owner, is_ground, width, thermal, zone = verified
    signals = union_all([p for p in polygons(copper) if not p.equals(owner)])
    if signals.is_empty or owner.distance(signals) < diameter - 1e-8:
        return None
    masks = _cutouts(data, project, transform["matrix"], diameter + .025, copper)
    if masks is None:
        return None
    holes, protected = masks
    obrounds = []
    pads = union_all([p for p in _pads(directory / "copper.gbr", transform["matrix"],
                                       obrounds=obrounds, net=zone["net"])
                      if p.intersects(owner)])
    radius = diameter / 2
    # In a one-tool gap two ordinary offsets collide. Keep the usual
    # allowance wherever possible, then clamp it to the opposing pour.
    # Split the submicron KiCad clearance budget between the two sides.
    outer = signals.buffer(radius + MARGIN, quad_segs=32)
    close = signals.buffer(radius + .00022, quad_segs=48)
    touch = owner.buffer(radius, join_style="mitre")
    channel = outer.difference(owner.buffer(radius + .0002, quad_segs=48))
    channel = channel.union(close.difference(touch))
    # A straight common line must stay tangent up to the end of a pad.
    channel = channel.difference(pads.buffer(radius, join_style="mitre"))
    contours = [_contour(k, copper, radius, tolerance)
                for p in polygons(channel) for k in [p.exterior, *p.interiors]]
    if not contours or any(len(p) < 4 for p in contours):
        return None
    rails = []
    tracks, common = common_isolation(contours, signals, diameter, exact_rails=rails)
    lines = union_all([LineString(p) for p in tracks])

    # Work on interior rings only. Isolated openings, mounting holes and
    # reliefs at flashed pads keep their own cuts, including the spoke ends.
    rings = [Polygon(ring) for ring in owner.interiors]
    mandatory = union_all([holes, *[p for p in rings if p.disjoint(signals)]])
    pad_gap = pads.buffer(thermal, join_style="mitre")
    pad_guard = pads.buffer(thermal + MARGIN + TOLERANCE, join_style="mitre")
    inward = union_all(rings).buffer(-radius - MARGIN, quad_segs=32)
    arcs = [p for p in get_parts(line_merge(inward.boundary.difference(outer)))
            if p.length > TOLERANCE]
    direct = routed_centers(zone, directory / "copper.gbr", transform["matrix"], owner)
    arcs = _share_routed_edges(arcs, pads, direct, owner, tracks, mandatory, diameter)
    clipped_ends = set()
    retained = list(_required_arcs(arcs, mandatory, pad_guard, pad_gap, radius,
                                   clipped_ends=clipped_ends))
    islands = [p for p in polygons(stock.difference(copper.buffer(diameter + MARGIN)))
               if p.area >= .04 and p.disjoint(stock.boundary)
               and p.distance(owner.boundary) <= diameter + .025]
    if len(islands) > 512:
        return None
    bypasses = ()
    obstacles = None
    if islands:
        trial = union_all([lines, *retained]).buffer(radius, quad_segs=32)
        land = next((p for p in polygons(stock.difference(trial))
                     if p.contains(owner.representative_point())), None)
        if land is None:
            return None
        joined = [p for p in islands if p.intersects(land)]
        obstacles = pour_obstacles(directory / "copper.gbr", transform["matrix"])
        weak, bypasses = _classify_necks(land, owner, width, joined, copper=copper,
                                         obstacles=obstacles)
        if weak:
            mandatory = mandatory.union(union_all(weak).buffer(diameter + MARGIN))
            clipped_ends.clear()
            retained = list(_required_arcs(arcs, mandatory, pad_guard, pad_gap, radius,
                                           clipped_ends=clipped_ends))
    fixed = mandatory.union(pad_guard)
    outside = Polygon(owner.exterior).buffer(radius + MARGIN, quad_segs=32).exterior
    if is_ground:
        # Preserve reliefs that open towards the board edge (e.g. USB tabs).
        edges = outside.intersection(fixed).difference(outer)
        retained.extend(p for p in get_parts(line_merge(edges)) if p.length > TOLERANCE)
    else:
        retained.append(outside)
    # Opposite sides of an exact-width thermal slot can belong to the same
    # pour. Its ordinary inward offset is empty, but a single line still fits.
    reliefs = _relief_slots(owner, signals, fixed, diameter)
    turns, required, tangencies = [], [], None
    retired_hooks = []
    if reliefs:
        common = round(common + union_all(reliefs).length, 4)
        if abs(thermal - diameter) < 1e-8:
            retained, turns, required, tangencies = _thermal_paths(
                pads, reliefs, retained, owner, signals, mandatory, holes, bypasses, radius,
                clipped_ends=clipped_ends, retired_hooks=retired_hooks, rails=lines)
        else:
            retained.extend(reliefs)
    if obrounds and abs(thermal - diameter) < 1e-8:
        tangencies = _join_obrounds(obrounds, pads, retained, turns, required, owner,
                                    signals, holes, bypasses, radius, stock, tangencies)
    contacts = _rail_contacts(rails, copper, signals, radius)
    if contacts is not None:
        tangencies = contacts if tangencies is None else tangencies.union(contacts)
    # Simplification must not replace the small tangent turns by chords.
    cuts = [list(p.simplify(tolerance).coords) for p in retained]
    cuts.extend(list(p.coords) for p in turns)
    paths = unique_cut_paths([*tracks, *cuts])
    # Validate that no mandatory centreline or turn was lost to the
    # traversal, simplification, corner-feed splitting or G-code rounding.
    # Buffer independently. Noding nearly coincident full-resolution and
    # simplified contours first creates a quadratic number of tiny faces.
    witness = tuple(p.buffer(radius, quad_segs=32)
                    for p in (channel.boundary, lines, union_all(retained), union_all(turns))
                    if not p.is_empty) + tuple(required)
    shared = union_all([p.boundary for p in rings]).difference(fixed)
    return SharedPour(paths, common, owner, is_ground, protected, witness,
                      shared, islands, width, bypasses, tangencies, obstacles, tuple(retired_hooks))
