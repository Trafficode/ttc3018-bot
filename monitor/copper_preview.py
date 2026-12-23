"""Read-only, offline Tractor view of the same isolation planner as the mill."""
import argparse
import io
import json
from pathlib import Path
import tempfile
import zipfile

from shapely import affinity, union_all
from shapely.geometry import LineString, Point, Polygon, box

from monitor.cam_geometry import (_motion, _plan, emitted_paths, polygons,
                                  read_archive, transform_geometry)
from monitor.cam_finishing import cleanup_paths
from monitor.isolation import isolation_settings
from monitor.milling_time import milling_motion
from monitor.jobs import parse_program
from monitor.project_bundle import read_bundle


def _openings(bundle, matrix):
    cuts = []
    for h in bundle["holes"]:
        cuts.append(Point(h["x"], h["y"]).buffer(h["diameterMm"]/2))
    for h in bundle["mounting"]:
        cuts.append(affinity.scale(Point(h["x"], h["y"]).buffer(1),
                                   h["size"][0]/2, h["size"][1]/2))
    for h in bundle["slots"]:
        cuts.append(LineString(h["slotEnds"]).buffer(h["diameterMm"]/2))
    return affinity.affine_transform(union_all(cuts), matrix)


def _path(shape):
    return "".join("M" + "L".join(f"{x:.5f},{y:.5f}" for x, y in ring.coords) + "Z"
                   for p in polygons(shape) for ring in [p.exterior, *p.interiors])


def reference_motion(program):
    """Same travel model as ProjectOperation, without an assumed first XY move."""
    distances = {}
    motion = milling_motion(program, cut_by_feed=distances)
    clearance = 3
    travel_xy = motion["xyTravelMm"] * 60 / 100
    travel_z = (motion["fixedRapidZMm"] + motion["entries"] * clearance) * 60 / 300
    fixed = (motion["fixedSeconds"] - sum(mm * 60 / feed for feed, mm in distances.items())
             + motion["entrySecondsPerMm"] * clearance + travel_xy + travel_z)
    return {"fixedSeconds": fixed, "straightMm": distances.get(40, 0),
            "cornerMm": distances.get(20, 0), "cornerFeed": 20}


def cleanup_preview(stock, copper, grooves, diameter, model, back):
    """Use the same bounded cleanup and rounded-motion checks as the mill."""
    try:
        paths, islands, _ = cleanup_paths(
            stock, copper, grooves, diameter, {"maxWidthMm": 0, "maxAreaMm2": 10})
    except ValueError as exc:
        return {"error": str(exc)}
    if paths:
        _, program = _motion(paths, {**model, "corner_feed": None}, 3)
        swept = emitted_paths(program).buffer(diameter / 2, quad_segs=32)
        selected = union_all(islands)
        if (swept.intersects(copper) or not stock.covers(swept)
                or not grooves.union(selected).covers(swept) or not swept.covers(selected)):
            return {"error": "Nie potwierdzono bezpiecznych przejazdów czyszczenia."}
    _, _, w, h = stock.bounds
    flip = [-1 if back else 1, 0, 0, -1, w if back else 0, h]
    return {"size": [w, h], "targets": [
        {"area": piece.area, "path": _path(affinity.affine_transform(piece, flip))}
        for piece in sorted(islands, key=lambda p: p.area)]}


def render(data, width, lanes, overlap, overcut, *, details=False):
    if not .01 <= width <= 2:
        raise ValueError("Szerokość rowka musi wynosić od 0,01 do 2 mm.")
    isolation_settings({"isolationPasses": lanes, "isolationOverlapPercent": overlap,
                        "overcutMm": overcut})
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        manifest = json.loads(archive.read("machining-project.json"))
    project = {"boardHash": manifest["sourceHash"], "side": manifest["side"]}
    bundle = read_bundle(data, project, required=True)
    # XY only. No machine profile, calibration, serial access or NC export.
    # A single level suffices because the cut schedule repeats the same XY.
    # The reference pass subdivides straights 0.2 mm before corners.
    # This affects XY rounding at the fifth decimal place only.
    model = {"id": "0"*16, "fingerprint": "0"*64, "depth": .1,
             "corner_feed": 20, "corner_distance_mm": .2,
             "conditions": {"feed": 40, "power": 1000, "plunge": 20}}
    with tempfile.TemporaryDirectory() as work:
        report, view, content = _plan(data, project, model, 3, Path(work), width,
                                      _motion, True, lanes, overlap, overcut)
        if details and content and not report["padTrimReview"]:
            # The cleanup stage protects the original verified Gerber regions.
            source, raw_stock = read_archive(data, project, Path(work))
            original, _, _ = transform_geometry(source, raw_stock, project["side"])
    if not content:
        raise ValueError(report["checks"]["findings"][0]["message"])
    program = parse_program("isolation.nc", content)
    sweep = emitted_paths(program).buffer(width/2, quad_segs=32)
    target = union_all([Polygon(p[0], p[1:]) for p in view["copper"]])
    stock = box(*view["bounds"])
    holes = _openings(bundle, report["transform"]["matrix"])
    # Explicitly retained no-net Gerber regions also count as isolated
    # stock even though the cutter must protect them like other lands.
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        points = json.loads(archive.read("copper-readback.json")).get("stockPointsMm", [])
    stock_points = [affinity.affine_transform(Point(p), report["transform"]["matrix"])
                    for p in points]
    circuit, floating = [], []
    for piece in polygons(stock.difference(sweep)):
        active = piece.intersection(target).area > .0001
        group = circuit if active and not any(piece.contains(p) for p in stock_points) else floating
        group.append(piece)
    _, _, w, h = view["bounds"]
    # Show the same native board orientation as the Tractor canvas.
    flip = f"translate({w} {h}) scale(-1 -1)" if project["side"] == "B.Cu" else (
        f"translate(0 {h}) scale(1 -1)")
    layers = [("#293236", stock), ("#a26b49", union_all(floating)),
              ("#f3b974", union_all(circuit)), ("#fb6464", target.intersection(sweep)),
              ("#10171b", holes)]
    body = "".join(f'<path fill="{color}" d="{_path(shape)}"/>'
                   for color, shape in layers if shape.area > .000001)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}">'
           f'<g transform="{flip}" fill-rule="evenodd">{body}</g></svg>')
    extra = {}
    if details:
        extra["timing"] = reference_motion(program)
        extra["cleanup"] = ({"error": "Dobierz rowek bez ubytku miedzi."}
                            if report["padTrimReview"] else
                            cleanup_preview(stock, original, sweep, width, model, project["side"] == "B.Cu"))
    return svg, {"engine": report["engine"], **report["isolation"], **extra,
                 "commonLineMm": report["optimization"]["commonLineMm"],
                 "sharedPour": report["optimization"]["sharedPour"],
                 "sharedPourFallback": report["optimization"]["sharedPourFallback"],
                 "cuttingMm": report["millingMotion"]["cuttingMm"],
                 "entries": report["millingMotion"]["entries"],
                 "mergedIslands": report["optimization"]["mergedIslands"],
                 "mergedOtherPours": report["optimization"]["mergedOtherPours"],
                 "groundToEdge": report["optimization"]["groundToEdge"],
                 "floating": len(floating), "padTrim": bool(report["padTrimReview"])}


def main():
    from importlib.metadata import version
    if version("gerbonara") != "1.6.3" or version("shapely") != "2.2.0":
        print(json.dumps({"error": "Sprawdź wersje bibliotek CAM w requirements-gerber.txt."}))
        return
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("width", type=float)
    parser.add_argument("lanes", type=int)
    parser.add_argument("overlap", type=int)
    parser.add_argument("overcut", type=float)
    parser.add_argument("--details", type=Path)
    args = parser.parse_args()
    try:
        svg, stats = render(args.archive.read_bytes(), args.width, args.lanes,
                            args.overlap, args.overcut, details=bool(args.details))
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}))
        return
    args.output.write_text(svg, encoding="utf-8")
    if args.details:
        args.details.write_text(json.dumps(stats), encoding="utf-8")
        print(json.dumps({"details": True}))
    else:
        print(json.dumps(stats))


if __name__ == "__main__":
    main()
