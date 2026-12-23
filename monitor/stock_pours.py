"""Grow verified pours into unused stock, never into another conductor.

This operates on a disposable planar target, before either isolation lane.
Gerber pads, tracks, clearances and original component ownership stay authoritative.
"""
import io
import json
import math
import zipfile
import hashlib

from gerbonara import GerberFile
from gerbonara.apertures import ObroundAperture, RectangleAperture
from gerbonara.utils import MM
from shapely import STRtree, affinity, get_parts, set_precision, union_all
from shapely.geometry import Point, Polygon, box


def verified_region(proof, regions, matrix, digest):
    if not isinstance(proof, dict) or proof.get("gerberSha256") != digest:
        return None
    xy, area = proof.get("pointMm"), proof.get("areaMm2")
    if not isinstance(xy, list) or len(xy) != 2 or not all(
        type(v) in (float, int) and math.isfinite(v) for v in [*xy, area]
    ):
        return None
    p = affinity.affine_transform(Point(xy), matrix)
    return next((r for r in regions if r.contains(p) and abs(r.area-area) < .0001), None)


def _pads(filename, matrix, *, obrounds=None, net=None):
    # Preserve the entire flash envelope, including round/oblong pad corners.
    for obj in GerberFile.open(filename).objects:
        if type(obj).__name__ == "Flash":
            a, b = obj.bounding_box(unit=MM)
            land = affinity.affine_transform(box(*a, *b), matrix)
            if (obrounds is not None and obj.polarity_dark
                    and isinstance(obj.attrs, dict) and obj.attrs.get(".N") == (net,)
                    and obj.attrs.get(".P")
                    and isinstance(obj.aperture, ObroundAperture)
                    and not obj.aperture.hole_dia):
                obrounds.append(land)
            yield land


def pour_obstacles(filename, matrix):
    """Conservative feature bounds for proving a bare edge of a single pour."""
    features = []
    regions = 0
    for obj in GerberFile.open(filename).objects:
        if type(obj).__name__ == "Region":
            # A second region could be a custom pad or a separate land.
            regions += 1
            if regions > 1 or not obj.polarity_dark:
                return None
        else:
            a, b = obj.bounding_box(unit=MM)
            features.append(affinity.affine_transform(box(*a, *b), matrix))
    return STRtree(features) if regions == 1 else None


def routed_centers(zone, filename, matrix, owner):
    """Confirm explicit non-thermal lands against Gerber flashes and traces."""
    from shapely.geometry import LineString

    marks = zone.get("routedLandCentersMm")
    if not isinstance(marks, list) or not 0 < len(marks) <= 512:
        return set()

    def key(x, y):
        return round(x, 6), round(y, 6)

    marked = set()
    for pair in marks:
        if not isinstance(pair, list) or len(pair) != 2 or not all(
                type(v) in (float, int) and math.isfinite(v) and abs(v) < 1e5 for v in pair):
            return set()
        marked.add(key(*pair))
    flashes, strokes = set(), set()
    for obj in GerberFile.open(filename).objects:
        if (not obj.polarity_dark or not isinstance(obj.attrs, dict)
                or obj.attrs.get(".N") != (zone["net"],)):
            continue
        if (type(obj).__name__ == "Flash" and obj.attrs.get(".P")
                and isinstance(obj.aperture, RectangleAperture) and not obj.aperture.hole_dia):
            flash = obj.converted(MM)
            flashes.add(key(flash.x, flash.y))
        if type(obj).__name__ == "Line":
            trace = obj.converted(MM)
            line = LineString([(trace.x1, trace.y1), (trace.x2, trace.y2)])
            if line.length > 0 and owner.covers(affinity.affine_transform(line, matrix)):
                strokes.update(key(*p) for p in line.coords)
    return {key(*affinity.affine_transform(Point(p), matrix).coords[0])
            for p in marked & flashes & strokes}


def _cutouts(data, project, matrix, gap, copper):
    from monitor.project_bundle import read_bundle
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        keys = archive.namelist()
    if "machining-project.json" not in keys:
        return None
    bundle = read_bundle(data, project, required=True)
    if bundle["unsupported"]:
        return None
    if not bundle["mounting"]:
        # v1 does not have a dedicated mounting file. Require an explicit
        # empty mechanical inventory, including for plated-slot-only boards.
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            tht = json.loads(archive.read("tht-holes.json"))
        excluded = tht.get("excluded")
        if not isinstance(excluded, dict) or excluded.get("mechanical") != 0:
            return None
    blocked, protected = [], []
    for hole in bundle["mounting"]:
        width, height = hole["size"]
        if abs(width-height) > .00001:
            return None
        p = affinity.affine_transform(Point(hole["x"], hole["y"]), matrix)
        # Equal chord errors can resolve to opposite vertices on ARM/x86.
        # Snap the circular guard to the NC grid before simplification.
        blocked.append(set_precision(p.buffer(width/2+gap, quad_segs=24), .00001))
        # Existing thermal/mechanical antipads may be closer than the new
        # pour clearance. Retain their full original gap minus NC tolerance.
        limit = min(p.distance(copper), width/2 + gap)
        if limit < width/2 + .05:
            return None
        protected.append(p.buffer(limit - .02, quad_segs=32))
    return union_all(blocked), union_all(protected)


def native_pour(plan):
    """Return the single native zone's constraints when Tractor supplied them."""
    stats = plan.get("statistics")
    zone = stats.get("sharedPour") if isinstance(stats, dict) else None
    if not isinstance(zone, dict):
        return None
    net = zone.get("net")
    if not isinstance(net, str) or not net.strip():
        return None
    if not all(type(zone.get(key)) in (float, int) and .01 <= zone[key] <= 10
               for key in ("clearanceMm", "minFillMm", "thermalGapMm")):
        return None
    return zone


def grow_pours(data, project, directory, transform, copper, stock, sweep, diameter, ground):
    """Offer one owner per residual component. The caller must revalidate NC."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        plan = json.loads(archive.read("copper-plan.json"))
        readback = json.loads(archive.read("copper-readback.json"))
    policy = plan.get("isolationPolicy") or {}
    settings = plan["settings"]
    if (not isinstance(policy, dict) or policy.get("version") != 1
            or settings.get("clearanceGroups")
            or settings.get("keepIslands") is not False):
        return None
    edge_gap = settings.get("edgeMm", .6)
    if type(edge_gap) not in (int, float) or not 0 <= edge_gap <= 10:
        return None
    clearance = settings.get("clearanceMm")
    if type(clearance) not in (int, float) or not .01 <= clearance <= 2:
        return None
    matrix = transform["matrix"]
    regions = list(get_parts(copper))
    filename = directory / "copper.gbr"
    digest = hashlib.sha256(filename.read_bytes()).hexdigest()
    targets = []
    if ground is not None:
        targets.append((ground, True, policy.get("groundNet")))
    if policy.get("mergePours") is True:
        proofs = readback.get("pours", [])
        if not isinstance(proofs, list) or len(proofs) > 32:
            return None
        for proof in proofs:
            owner = verified_region(proof, regions, matrix, digest)
            if (owner is not None and isinstance(proof.get("net"), str)
                    and proof["net"].strip() not in ("", "GND", "/GND")
                    and not any(owner.equals(r) for r, _, _ in targets)):
                targets.append((owner, False, proof["net"]))
    if not targets or len(targets) > 32:
        return None
    # Leave space for the actual groove even for a wider calibrated tool.
    zone = native_pour(plan)
    gap = max(clearance, diameter, zone["clearanceMm"] if zone else 0) + .025
    cutouts = _cutouts(data, project, matrix, gap, copper)
    if cutouts is None:
        return None
    holes, protected = cutouts
    pads = list(_pads(filename, matrix))
    free = [p for p in get_parts(stock.difference(sweep))
            if p.area > .04 and p.disjoint(copper)]
    if not free or len(free) > 512:
        return None
    taken, added, owners = set(), [], []
    for owner, is_ground, net in targets:
        others = union_all([p for p in regions if not p.equals(owner)])
        # A different tool width can still reclaim stock at an internal
        # border, but cannot replace both contours with one groove. Leave
        # standalone apertures, reliefs and legacy archives untouched.
        inside = bool(zone and zone["net"] == net and policy.get("mergePours") is True)
        boundary = owner.boundary if inside else owner.exterior
        pad_gap = max(gap, zone["thermalGapMm"] + .025) if inside else gap
        neck = max(.15, diameter/2, zone["minFillMm"]/2 if inside else 0)
        avoid = union_all([others.buffer(gap), holes,
                           *[Polygon(r) for r in owner.interiors
                             if not inside or Polygon(r).disjoint(others)],
                           *[p.buffer(pad_gap) for p in pads if p.intersects(owner)],
                           *[p.buffer(gap) for p in added]])
        for i, island in enumerate(free):
            if i in taken or island.distance(boundary) > diameter + .025:
                continue
            edge = island.intersects(stock.boundary)
            if edge and not is_ground:
                continue
            fill = island.simplify(.01).buffer(diameter + .12, quad_segs=6).intersection(stock)
            fill = fill.difference(avoid).simplify(.004)
            # Clearance clipping can split one residual into several lobes.
            # Assess each lobe against the original owner, independently of
            # the order GEOS returns them in. Never chain through new fills.
            accepted = []
            for piece in get_parts(fill):
                if (piece.area < .04 or not piece.intersects(island)
                        or piece.intersection(owner).area < .035):
                    continue
                # A non-ground pour must not grow onto an exposed board edge.
                if not is_ground and piece.distance(stock.boundary) < max(.025, edge_gap):
                    continue
                local = owner.intersection(piece.envelope.buffer(1))
                if not any(p.intersects(island) and p.intersects(owner)
                           for p in get_parts(piece.union(local).buffer(-neck))):
                    continue
                accepted.append(piece)
            if accepted:
                # One ownership entry and one final NC coverage check for
                # the entire island, even when it has multiple attachments.
                attachment = union_all(accepted)
                taken.add(i)
                added.append(attachment)
                owners.append((owner, is_ground, edge, attachment))
    if not added:
        return None
    expanded = union_all([copper, *added])
    pieces = list(get_parts(expanded))
    # Bijection of connected areas, including two separate pours of the same net.
    if len(pieces) != len(regions) or not all(
        sum(p.contains(r.representative_point()) for r in regions) == 1 for p in pieces
    ):
        return None
    new_ground = None
    if ground is not None:
        new_ground = next(p for p in pieces if p.contains(ground.representative_point()))
    return expanded, new_ground, owners, protected
