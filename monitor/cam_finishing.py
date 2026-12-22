"""Additional V-bit paths. All geometry is in the machining coordinate frame."""

import math
from collections import defaultdict

from shapely import STRtree, affinity, union_all
from shapely.geometry import LineString, box

from monitor.isolation import bounded, cleanup_profile
from monitor.jobs import parse_program
from monitor.milling_time import milling_motion


def extend_grooves(paths, length):
    """Continue only along an existing edge, including T joins within a trail."""
    bounded(length, 0, 1)
    if not length:
        return paths, 0
    graph = defaultdict(set)
    parts = []
    for path in paths:
        for a, b in zip(path, path[1:]):
            a, b = tuple(a), tuple(b)
            if a != b:
                graph[a].add(b)
                graph[b].add(a)
                parts.append(LineString((a, b)))
    tree = STRtree(parts)

    def tail(path):
        start, prev = path[-1], path[-2]
        options = set(graph[start])
        if len(options) == 1:
            from shapely.geometry import Point
            for index in tree.query(Point(start), predicate="dwithin", distance=.00001):
                options.update(parts[index].coords)
        result = []
        left = length
        while options and left > .00001:
            def alignment(p):
                return sum((s-a)*(x-s) for a, s, x in zip(prev, start, p)) / (
                    math.dist(start, p) * math.dist(start, prev))
            choices = [p for p in options if math.dist(start, p) > .00001 and p != prev
                       and alignment(p) > -.99999]
            if not choices:
                break
            end = max(sorted(choices), key=alignment)
            step = math.dist(start, end)
            if step >= left:
                result.append(tuple(a+(b-a)*left/step for a, b in zip(start, end)))
                break
            result.append(end)
            left -= step
            prev, start = start, end
            if len(graph[start]) != 2 or start == path[-1]:
                break
            options = graph[start]
        return result

    count, output = 0, []
    for path in paths:
        path = [tuple(p) for p in path]
        if path[0] == path[-1]:
            from shapely.ops import substring
            line = LineString(path)
            suffix = list(substring(line, 0, min(length, line.length/2)).coords)[1:]
            prefix = []
        else:
            prefix, suffix = tail(path[::-1])[::-1], tail(path)
        count += bool(prefix) + bool(suffix)
        output.append(prefix + path + suffix)
    return output, count


def stripes(region, allowed, radius):
    """Raster parallel to the long axis. Adjacent already-cut grooves are usable."""
    corners = list(region.minimum_rotated_rectangle.exterior.coords)
    a, b = max(zip(corners, corners[1:]), key=lambda pair: math.dist(*pair))
    angle = math.degrees(math.atan2(b[1]-a[1], b[0]-a[0]))
    origin = a
    x0, y0, x1, y1 = affinity.rotate(region, -angle, origin).bounds
    rows = max(1, math.ceil((y1-y0)/(1.4*radius)))
    if rows > 512:
        return []
    result = []
    for index in range(rows):
        y = y0+(y1-y0)*(index+.5)/rows
        line = LineString(((x0-radius*.35, y), (x1+radius*.35, y)))
        clipped = affinity.rotate(line, angle, origin).intersection(allowed)
        for part in getattr(clipped, "geoms", [clipped]):
            if part.geom_type == "LineString" and part.length >= .01 and part.distance(region) < radius:
                result.append(list(part.coords))
    return result


def cleanup_paths(stock, copper, grooves, diameter, settings):
    from monitor.cam_geometry import polygons, order_isolation_paths
    radius = diameter/2
    candidates, removed, paths = 0, [], []
    for region in polygons(stock.difference(grooves)):
        if (region.area < .000001 or region.intersects(stock.boundary)
                or region.intersects(copper)):
            continue
        if region.area > settings["maxAreaMm2"] and (
            not settings["maxWidthMm"] or not region.buffer(-settings["maxWidthMm"]/2).is_empty
        ):
            continue
        candidates += 1
        # Only the island and its already cleared surroundings may be cut.
        window = box(*region.bounds).buffer(3*radius+.05)
        free = grooves.intersection(window).union(region).intersection(stock)
        allowed = free.difference(copper.intersection(window)).buffer(-radius-.01, quad_segs=32)
        if allowed.is_empty:
            continue
        lines = stripes(region, allowed, radius)
        if not lines:
            continue
        coverage = union_all([LineString(p) for p in lines]).buffer(radius-.0001, quad_segs=32)
        if not coverage.covers(region):
            continue
        paths.extend(lines)
        removed.append(region)
        if len(paths) > 4000:
            raise ValueError("Za dużo torów czyszczenia. Zmniejsz limity.")
    return order_isolation_paths(paths), removed, candidates


def generate_cleanup(data, project, profile, clearance, directory, settings, original):
    from monitor.cam_geometry import (read_archive, tool_parameters, transform_geometry,
                                      emitted_paths, emit_program, ENGINE, polygons)
    from monitor.profiles import check_cam_program
    source = parse_program("isolation.nc", original)
    check_cam_program(profile, source, {})
    if "v_outline_start" in source:
        raise ValueError("Czyszczenie wymaga osobnego etapu Obrys.")
    copper, stock = read_archive(data, project, directory)
    copper, stock, transform = transform_geometry(copper, stock, project["side"])
    grooves = emitted_paths(source).buffer(tool_parameters(profile)[0]/2, quad_segs=32)
    recipe = cleanup_profile(profile, settings)
    diameter, depth, conditions = tool_parameters(recipe)
    paths, targets, count = cleanup_paths(stock, copper, grooves, diameter, settings)
    selected = union_all(targets)
    content, program = None, None
    if paths:
        content, program = emit_program(paths, recipe, clearance)
        swept = emitted_paths(program).buffer(diameter/2, quad_segs=32)
        if (swept.intersects(copper) or not stock.covers(swept)
                or not grooves.union(selected).covers(swept) or not swept.covers(selected)):
            raise ValueError("Kontrola toru czyszczenia nie potwierdziła odstępu od miedzi.")
    def rings(region):
        return [list(region.exterior.coords), *[list(r.coords) for r in region.interiors]]
    preview = {"bounds": list(stock.bounds), "paths": paths,
               "copper": [rings(r) for r in polygons(copper)],
               "cleanupCopper": [rings(r) for r in targets], "removedCopper": []}
    report = {"engine": ENGINE, "transform": transform, "diameterMm": diameter,
              "depthMm": depth, "conditions": conditions, "clearanceMm": clearance,
              "cleanup": {"candidates": count, "removed": len(targets),
                          "areaMm2": selected.area, "skipped": count-len(targets)},
              "checks": {"passed": bool(paths), "findings": []},
              "commands": len(program["lines"]) if program else 0,
              "boundsMm": program["bounds_mm"] if program else None,
              "millingMotion": milling_motion(program) if program else None}
    return report, preview, content
