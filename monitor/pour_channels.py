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

from shapely import STRtree, get_parts, line_merge, union_all
from shapely.geometry import LineString, Polygon, box
from shapely.prepared import prep

from monitor.stock_pours import _cutouts, _pads, native_pour, verified_region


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
        weak, _ = _classify_necks(land, self.owner, self.width, joined, copper=copper)
        if weak:
            return None
        return len(joined)


def _reachable(land, owner, width):
    """Regions reachable from existing metal through a full-width neck."""
    return union_all([p for p in get_parts(land.buffer(-width / 2))
                      if p.intersects(owner)]).buffer(width / 2)


def _classify_necks(land, owner, width, joined, *, copper=None):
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
        mouth = contacts[0].buffer(MARGIN + TOLERANCE)
        return original.covers(native) and mouth.covers(native)

    isolate, bypasses = [], {}
    for pocket in weak:
        hits = index.query(pocket, predicate="intersects")
        if len(hits) == 1 and optional(strips[hits[0]], pocket):
            bypasses[hits[0]] = strips[hits[0]]
        else:
            isolate.append(pocket)
    return isolate, tuple(bypasses.values())


def _required_arcs(arcs, fixed, pad_guard, pad_gap, radius):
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


def _slot_ends(corners, slots, radius):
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
                        and math.dist(a, base) < radius / 2
                        and (b[1-axis] - base[1-axis]) * (sy, sx)[axis] < -radius / 2):
                    key = k, axis
                    arms[key] = (i, b) if key not in arms else None
    return arms


def _thermal_paths(pads, slots, contours, owner, signals, fixed, holes, strips, radius):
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
        curves = [list(_quarter_turn(*c, radius)) for c in corners]
        arms = _slot_ends(corners, ((i, remaining[i]) for i in near if i < len(slots)), radius)
        if not arms:
            continue
        # Restrict numerical tangencies to the outer quadrants, away from
        # the rectangular pad and from every spoke on its straight sides.
        quadrants = union_all([box(x, y, x + 3*sx*radius, y + 3*sy*radius)
                               for x, y, sx, sy in corners])

        def join(first, last, points, side=None):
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
            old = union_all([remaining[i] for i in ids]).buffer(radius, quad_segs=32)
            keep = old
            if side is not None:
                # Never drop part of another pad's relief or an adjacent
                # mechanical cut when retiring the redundant curved ends.
                if old.intersects(pads.difference(pad).buffer(2 * radius)) or old.intersects(holes):
                    return
                keep = old.intersection(gap)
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
            for i in ids:
                remaining[i] = None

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

    if not turns:
        return [*contours, *slots], [], [], None
    return ([p for p in remaining if p is not None], turns, required,
            union_all(errors).buffer(1e-8) if errors else None)


def _contour(ring, blocked, tolerance):
    """Simplify open chords only where the complete tool still fits."""
    line = LineString(ring.coords).simplify(.00015)
    pts = [(round(x, 5), round(y, 5)) for x, y in line.coords]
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
                    and not blocked.intersects(LineString((a, b)))):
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
    return owner, is_ground, width, thermal


def shared_pour(data, project, directory, transform, copper, stock, diameter,
                ground, tolerance):
    """Derive one first lane; return None for the conservative contour planner."""
    from monitor.cam_geometry import (MARGIN, TOLERANCE, common_isolation,
                                      common_separators, polygons, unique_cut_paths)

    verified = _owner(data, directory, transform, copper, ground, diameter)
    if verified is None:
        return None
    owner, is_ground, width, thermal = verified
    signals = union_all([p for p in polygons(copper) if not p.equals(owner)])
    if signals.is_empty or owner.distance(signals) < diameter - 1e-8:
        return None
    masks = _cutouts(data, project, transform["matrix"], diameter + .025, copper)
    if masks is None:
        return None
    holes, protected = masks
    pads = union_all([p for p in _pads(directory / "copper.gbr", transform["matrix"])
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
    blocked = prep(copper.buffer(radius - 1e-8, quad_segs=48))
    contours = [_contour(k, blocked, tolerance)
                for p in polygons(channel) for k in [p.exterior, *p.interiors]]
    if not contours or any(len(p) < 4 for p in contours):
        return None
    tracks, common = common_isolation(contours, signals, diameter)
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
    retained = list(_required_arcs(arcs, mandatory, pad_guard, pad_gap, radius))
    islands = [p for p in polygons(stock.difference(copper.buffer(diameter + MARGIN)))
               if p.area >= .04 and p.disjoint(stock.boundary)
               and p.distance(owner.boundary) <= diameter + .025]
    if len(islands) > 512:
        return None
    bypasses = ()
    if islands:
        trial = union_all([lines, *retained]).buffer(radius, quad_segs=32)
        land = next((p for p in polygons(stock.difference(trial))
                     if p.contains(owner.representative_point())), None)
        if land is None:
            return None
        joined = [p for p in islands if p.intersects(land)]
        weak, bypasses = _classify_necks(land, owner, width, joined, copper=copper)
        if weak:
            mandatory = mandatory.union(union_all(weak).buffer(diameter + MARGIN))
            retained = list(_required_arcs(arcs, mandatory, pad_guard, pad_gap, radius))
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
    reliefs = [slot for slot in common_separators(owner, diameter, stop_at_spokes=True)
               if fixed.intersects(slot) and slot.distance(signals) >= radius - 1e-8]
    turns, required, tangencies = [], [], None
    if reliefs:
        common = round(common + union_all(reliefs).length, 4)
        if abs(thermal - diameter) < 1e-8:
            retained, turns, required, tangencies = _thermal_paths(
                pads, reliefs, retained, owner, signals, mandatory, holes, bypasses, radius)
        else:
            retained.extend(reliefs)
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
                      shared, islands, width, bypasses, tangencies)
