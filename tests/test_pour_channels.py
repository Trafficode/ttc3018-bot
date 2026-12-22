"""Shared signal/pour grooves on a real in-memory Gerber, without machine I/O."""
import hashlib
import io
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from project_fixture import project_archive, zip_files
from test_cam import GEOMETRY, gerber, package, profile


def framed(*, net="/GND", keep=False, grouped=False, forged=False, width=.4,
           clearance=.34, include=True, pad=False, consent=True, pair=False, blind=False,
           thermal=False):
    """The signal follows two walls and leaves a corner inside a closed pour."""
    def rectangle(x, y, x1, y1):
        return [(x, y), (x, y1), (x1, y1), (x1, y), (x, y)]

    # Leave room for the second outer pass on a non-ground return fixture.
    inset = .75 if pair or blind else .5
    frame = gerber([rectangle(inset, inset, 20 - inset, 20 - inset)])
    openings = [rectangle(4, 4, 16, 16), rectangle(2, 8, 2.8, 9)]
    area = (20 - 2*inset)**2 - 144.8
    if thermal:
        # Faceted clearance from a zone, with straight walls at tool width.
        from shapely import box
        land = box(9.3, 1.5, 10.7, 2.5)
        outside = land.buffer(.34 / math.cos(math.pi/16), quad_segs=4)
        gap = outside.intersection(land.buffer(.34, join_style="mitre")).difference(land)
        gap = gap.difference(box(9.8, 1, 10.2, 3)).difference(box(8, 1.8, 12, 2.2))
        openings.extend(list(r.exterior.coords) for r in gap.geoms)
        area -= gap.area
    void = gerber(openings)
    # Two opposing cuts leave a strip under 0.4 mm between the lands.
    if pair or blind:
        traces = [rectangle(4.34, 4.34, 9.53, 15.66),
                  rectangle(10.47, 4.34, 15.66, 15.66)]
        if blind:
            traces.append(rectangle(4.34, 4.34, 15.66, 6))
    else:
        traces = [rectangle(4.34, 4.34, 10, 10)]
    trace = gerber(traces)
    artwork = (frame.split(b"M02")[0] + b"%LPC*%\nG36*" +
               void.split(b"G36*", 1)[1].split(b"M02")[0] +
               b"%LPD*%\nG36*" + trace.split(b"G36*", 1)[1])
    if pad:
        artwork = artwork.replace(b"M02*", b"%ADD10R,1.0X1.0*%\nD10*\nX16500000Y12000000D03*\nM02*")
    if thermal:
        artwork = artwork.replace(b"M02*", b"%ADD11R,1.4X1.0*%\nD11*\nX10000000Y2000000D03*\nM02*")
    with zipfile.ZipFile(io.BytesIO(project_archive(holes=[]))) as archive:
        files = {f: archive.read(f) for f in archive.namelist()}
    manifest = json.loads(files["machining-project.json"])
    tht = json.loads(files["tht-holes.json"])
    tht["excluded"] = {"mechanical": 0}
    files["tht-holes.json"] = json.dumps(tht).encode()
    files["fixture-B_Cu.gbl"] = artwork
    for stage in manifest["stages"].values():
        stage["sha256"] = hashlib.sha256(files[stage["file"]]).hexdigest()
    files["machining-project.json"] = json.dumps(manifest)
    plan = json.loads(files["copper-plan.json"])
    plan["settings"].update(clearanceMm=.34, keepIslands=keep,
                            clearanceGroups=[{}] if grouped else [])
    gnd = net == "/GND"
    plan["isolationPolicy"] = {"version": 1, "simplifyMm": .004,
                               "groundNet": net if gnd else None, "mergePours": consent}
    if include:
        plan["statistics"] = {"sharedPour": {
            "net": net, "clearanceMm": clearance, "minFillMm": width,
            "thermalGapMm": .34 if thermal else .4}}
    files["copper-plan.json"] = json.dumps(plan)
    witness = {"net": net, "pointMm": [1, 10], "areaMm2": area,
               "gerberSha256": "0"*64 if forged else hashlib.sha256(artwork).hexdigest()}
    files["copper-readback.json"] = json.dumps({
        "findings": [], **({"groundPour": witness} if gnd else {"pours": [witness]})})
    return zip_files(files)


@unittest.skipUnless(GEOMETRY, "Install the CAM dependencies")
class PourChannelTests(unittest.TestCase):
    def plan(self, *, lanes=1, overlap=0, overcut=0, **kw):
        from monitor.cam_geometry import generate, emitted_paths
        from monitor.jobs import parse_program
        data = framed(**kw)
        with tempfile.TemporaryDirectory() as work:
            report, _, code = generate(data, package(data)["project"], profile(),
                                       3, Path(work), allow_pad_trim=True,
                                       isolation_passes=lanes, isolation_overlap_percent=overlap,
                                       overcut_mm=overcut)
        self.assertIsNotNone(code, report["checks"])
        return report, emitted_paths(parse_program("isolation.nc", code))

    def test_one_groove_and_connected_inside_corner_on_both_pour_types(self):
        from shapely import LineString, Point, box
        from monitor.copper_preview import render
        for net in ("/GND", "VCC"):
            with self.subTest(net=net):
                report, cuts = self.plan(net=net)
                opt = report["optimization"]
                self.assertTrue(opt["sharedPour"])
                self.assertEqual(opt["mergedIslands"], 1)
                self.assertEqual(opt["mergedOtherPours"], int(net == "VCC"))
                self.assertEqual(report["checks"]["copperLossMm2"], 0)
                self.assertIsNone(report["padTrimReview"])
                remaining = box(0, 0, 20, 20).difference(cuts.buffer(.17, quad_segs=32))
                owner = next(p for p in remaining.geoms if p.contains(Point(19, 10)))
                self.assertEqual(owner.covers(box(0, 0, 20, 20).boundary), net == "/GND")
                self.assertTrue(owner.contains(Point(5, 14)))
                self.assertFalse(owner.contains(Point(12, 8)))
                self.assertFalse(owner.contains(Point(17.6, 8.5)))  # closed void
                cross = cuts.intersection(LineString([(15, 7), (17, 7)]))
                self.assertEqual(cross.geom_type, "Point")
                self.assertAlmostEqual(cross.x, 15.83, places=4)
                _, preview = render(framed(net=net), .34, 1, 0, 0)
                self.assertTrue(preview["sharedPour"])
                self.assertEqual(preview["mergedIslands"], 1)

    def test_protect_pad_and_do_not_reclaim_an_unverified_or_stricter_pour(self):
        from shapely import LineString
        report, cuts = self.plan(pad=True)
        self.assertTrue(report["optimization"]["sharedPour"])
        self.assertTrue(cuts.intersects(LineString([(3.95, 12), (4.4, 12)])))
        for option in (dict(keep=True), dict(grouped=True), dict(forged=True),
                       dict(include=False), dict(consent=False), dict(clearance=.4),
                       dict(width=False)):
            with self.subTest(option=option):
                report, _ = self.plan(**option)
                self.assertFalse(report["optimization"]["sharedPour"])

    def test_wider_native_spacing_can_join_but_keeps_signal_clearance(self):
        from shapely import Point, box
        report, cuts = self.plan(clearance=.5, net="VCC")
        self.assertFalse(report["optimization"]["sharedPour"])
        self.assertEqual(report["optimization"]["mergedIslands"], 1)
        remaining = box(0, 0, 20, 20).difference(cuts.buffer(.17, quad_segs=32))
        fill = next(p for p in remaining.geoms if p.contains(Point(19, 10)))
        self.assertTrue(fill.contains(Point(5, 14)))
        # New material must stay back where there is room. Original
        # Gerber lands on the other two sides have a tighter local gap.
        self.assertGreaterEqual(fill.distance(Point(10, 7)), .5)
        self.assertFalse(fill.contains(Point(17.6, 8.5)))
        legacy, _ = self.plan(include=False)
        self.assertEqual(legacy["optimization"]["mergedIslands"], 0)

    def test_missing_segment_in_candidate_reverts_to_normal_cam(self):
        from monitor.pour_channels import shared_pour

        def incomplete(*args):
            result = shared_pour(*args)
            result.paths = result.paths[:-1]
            return result

        with patch("monitor.pour_channels.shared_pour", side_effect=incomplete):
            report, _ = self.plan()
        self.assertFalse(report["optimization"]["sharedPour"])

    def test_only_unused_stock_may_hang_from_a_single_narrow_neck(self):
        from monitor.pour_channels import _reachable, _classify_necks
        from shapely import box
        origin, pocket = box(0, 0, 3, 5), box(4, 0, 6, 5)
        for width, allowed in ((.1, False), (.39, False), (.41, True)):
            land = origin.union(pocket).union(box(2, 2, 5, 2+width))
            self.assertEqual(_reachable(land, origin, .4).intersects(pocket), allowed)
            for copper in (None, origin.union(pocket), origin.union(box(3.6, 2, 3.8, 2.1))):
                weak, bypasses = _classify_necks(land, origin, .4, [pocket], copper=copper)
                self.assertEqual(bool(weak), not allowed)
                self.assertFalse(bypasses)
            weak, bypasses = _classify_necks(land, origin, .4, [pocket], copper=origin)
            self.assertFalse(weak)
            self.assertEqual(bool(bypasses), not allowed)
        # A contact lost at CAM precision is never sufficient.
        pinch = origin.union(pocket).union(box(2, 2, 5, 2.002))
        self.assertEqual(_classify_necks(pinch, origin, .4, [pocket], copper=origin),
                         ([pocket], ()))

    def test_narrow_return_cannot_be_the_only_path_between_banks(self):
        from monitor.pour_channels import _classify_necks
        from shapely import box, union_all
        banks = union_all([box(0, 0, 3, 7), box(8, 0, 11, 7)])
        body = banks.union(box(2, 0, 9, 1))
        for width in (.054, .15, .256, .39):
            with self.subTest(width=width):
                strip = box(2, 5, 9, 5 + width)
                pocket = box(3.24, 5.001, 7.76, 5 + width - .001)
                land = body.union(strip)
                weak, bypasses = _classify_necks(land, body, .4, [pocket])
                self.assertFalse(weak)
                self.assertEqual(len(bypasses), 1)
                # With no return path, this strip would be the sole link.
                self.assertEqual(_classify_necks(banks.union(strip), banks, .4, [pocket],
                                                 copper=banks), ([pocket], ()))
                # Without a stock witness, a single contact cannot suffice.
                for remnant in (0, .002):
                    cut = box(7.85, 4.9, 7.95, 5 + width - remnant)
                    self.assertEqual(_classify_necks(land.difference(cut), body, .4, [pocket]),
                                     ([pocket], ()))

    def test_blind_stock_branch_stays_attached_in_program_and_out_of_cleanup(self):
        from monitor.copper_preview import render
        from shapely import LineString, Point, box
        for net in ("/GND", "VCC"):
            for lanes, overlap, overcut in ((1, 0, 0), (2, 50, 0), (2, 75, .2)):
                with self.subTest(net=net, lanes=lanes, overlap=overlap):
                    report, cuts = self.plan(net=net, blind=True, lanes=lanes,
                                             overlap=overlap, overcut=overcut)
                    self.assertTrue(report["optimization"]["sharedPour"])
                    self.assertEqual(report["optimization"]["mergedIslands"], 1)
                    self.assertEqual(report["checks"]["copperLossMm2"], 0)
                    self.assertIsNone(report["padTrimReview"])
                    remaining = box(0, 0, 20, 20).difference(cuts.buffer(.17, quad_segs=32))
                    owner = next(p for p in remaining.geoms if p.contains(Point(19, 10)))
                    self.assertTrue(owner.contains(LineString([(10, 7), (10, 17)])))
                    self.assertFalse(owner.contains(Point(10, 5)))
                    _, preview = render(framed(net=net, blind=True), .34, lanes,
                                        overlap, overcut, details=True)
                    self.assertEqual(preview["mergedIslands"], 1)
                    self.assertFalse(preview["padTrim"])
                    self.assertTrue(all(t["area"] < .04 for t in preview["cleanup"]["targets"]))

    def test_partly_shared_open_contour_keeps_the_entire_pad_relief(self):
        from monitor.pour_channels import _required_arcs
        from shapely import LineString, Polygon, box, union_all
        pad = box(3.12, 1, 4, 4)
        gap = pad.buffer(.24, join_style="mitre")
        guard = pad.buffer(.253, join_style="mitre")
        contour = LineString([(1, 1), (3, 1), (3, 4), (1, 4)])

        def retained(arc, fixed=Polygon()):
            return union_all(list(_required_arcs([arc], fixed, guard, gap, .12)))

        kept = retained(contour)
        self.assertLess(kept.length, contour.length)
        self.assertTrue(kept.buffer(.12, quad_segs=32).buffer(1e-9).covers(
            contour.buffer(.12, quad_segs=32).intersection(gap)))
        self.assertTrue(retained(contour, box(.5, .5, 1.5, 1.5)).equals(contour))
        closed = LineString([*contour.coords, (1, 1)])
        self.assertTrue(retained(closed).equals(closed))
        # Removing the sloping tail here would also cut away part of the relief.
        diagonal = LineString([(3, 3), (3, 2), (2.5, 1)])
        self.assertTrue(retained(diagonal).equals(diagonal))

    def test_return_strip_survives_rounded_program_preview_and_cleanup(self):
        from monitor.copper_preview import render
        from shapely import LineString, Point, box
        for net in ("/GND", "VCC"):
            with self.subTest(net=net):
                report, cuts = self.plan(net=net, pair=True)
                self.assertTrue(report["optimization"]["sharedPour"])
                self.assertEqual(report["optimization"]["mergedIslands"], 1)
                self.assertEqual(report["checks"]["copperLossMm2"], 0)
                self.assertIsNone(report["padTrimReview"])
                sweep = cuts.buffer(.17, quad_segs=32)
                owner = next(p for p in box(0, 0, 20, 20).difference(sweep).geoms
                             if p.contains(Point(19, 10)))
                self.assertTrue(owner.contains(LineString([(10, 3), (10, 17)])))
                self.assertFalse(owner.intersects(Point(8, 10)))
                self.assertFalse(owner.intersects(Point(12, 10)))
                _, preview = render(framed(net=net, pair=True), .34, 1, 0, 0, details=True)
                self.assertEqual(preview["mergedIslands"], 1)
                self.assertFalse(preview["padTrim"])
                # Only the small unconnected stock in the closed void is removable.
                self.assertEqual(len(preview["cleanup"]["targets"]), 1)
                self.assertLess(preview["cleanup"]["targets"][0]["area"], .04)
                for overlap, overcut in ((50, 0), (75, .2)):
                    two, widened = self.plan(net=net, pair=True, lanes=2, overlap=overlap,
                                             overcut=overcut)
                    self.assertTrue(two["optimization"]["sharedPour"])
                    self.assertEqual(two["optimization"]["mergedIslands"], 1)
                    self.assertEqual(two["checks"]["wideningCopperLossMm2"], 0)
                    self.assertIsNone(two["padTrimReview"])
                    self.assertTrue(widened.buffer(.0001).covers(cuts))
                    self.assertFalse(widened.buffer(.17).intersects(LineString([(10, 3), (10, 17)])))

    def test_final_verification_rejects_an_extra_crosscut_through_the_strip(self):
        from monitor.pour_channels import shared_pour

        def crosscut(*args):
            candidate = shared_pour(*args)
            self.assertEqual(len(candidate.bypasses), 1)
            # The original conductors would still pass connectivity checks.
            candidate.paths.append([(9.85, 10), (10.15, 10)])
            return candidate

        for shape in (dict(pair=True), dict(blind=True)):
            with self.subTest(shape=shape), patch("monitor.pour_channels.shared_pour",
                                                  side_effect=crosscut):
                report, _ = self.plan(**shape)
                self.assertFalse(report["optimization"]["sharedPour"])
                self.assertEqual(report["checks"]["copperLossMm2"], 0)

    def test_blind_thermal_channel_stops_at_the_spoke(self):
        from monitor.cam_geometry import common_separators
        from shapely import box, union_all
        copper = union_all([box(0, 0, 1, 3), box(1.24, 0, 2.24, 3),
                            box(1, 1.3, 1.24, 1.7)])
        slots = list(common_separators(copper, .24, stop_at_spokes=True))
        self.assertEqual(len(slots), 2)
        cuts = union_all(slots).buffer(.12, quad_segs=32)
        self.assertFalse(cuts.intersects(box(1, 1.3, 1.24, 1.7)))
        self.assertAlmostEqual(cuts.intersection(copper).area, 0)
        self.assertTrue(cuts.covers(box(1.01, .1, 1.23, 1.1)))

    def test_four_connected_thermal_turns_survive_program_rounding(self):
        from monitor.copper_preview import render
        from shapely import box, get_parts, line_merge
        for net in ("/GND", "VCC"):
            with self.subTest(net=net):
                report, cuts = self.plan(net=net, thermal=True)
                self.assertTrue(report["optimization"]["sharedPour"])
                self.assertIsNone(report["padTrimReview"])
                self.assertEqual(report["checks"]["copperLossMm2"], 0)
                slots = line_merge(cuts.intersection(box(8.9, 1.1, 11.1, 2.9)))
                self.assertEqual(len(get_parts(slots)), 4)
                for turn in get_parts(slots):
                    self.assertTrue(turn.is_simple)
                    self.assertGreaterEqual(len(turn.coords), 5)
                sweep = slots.buffer(.17, quad_segs=32)
                self.assertAlmostEqual(sweep.intersection(box(9.3, 1.5, 10.7, 2.5)).area, 0)
                self.assertFalse(sweep.intersects(box(9.8, 1, 10.2, 3)))
                self.assertFalse(sweep.intersects(box(8, 1.8, 12, 2.2)))
                _, preview = render(framed(net=net, thermal=True), .34, 1, 0, 0)
                self.assertEqual(preview["entries"], report["millingMotion"]["entries"])
                self.assertAlmostEqual(preview["cuttingMm"], report["millingMotion"]["cuttingMm"])

    def test_open_thermal_side_loses_hooks_but_keeps_clearance_and_spokes(self):
        from monitor.pour_channels import _thermal_paths
        from shapely import LineString, Polygon, box
        pad = box(0, 0, 1.8, 1.15)
        slots = [LineString([(-.01, y), (.57, y)]) for y in (-.12, 1.27)]
        side = LineString([(-.253, .10), (-.128, 0), (-.128, 1.15), (-.253, 1.26)])
        empty = Polygon()

        def optimized(*, signal=empty, holes=empty, fixed=empty, strips=(), ends=slots,
                      contour=side):
            return _thermal_paths(pad, ends, [contour], pad, signal, fixed, holes, strips, .12)

        remaining, joined, _, _ = optimized()
        self.assertFalse(remaining)
        self.assertEqual(len(joined), 1)
        path = joined[0]
        self.assertEqual(set((path.coords[0], path.coords[-1])), {(.57, -.12), (.57, 1.27)})
        self.assertAlmostEqual(path.distance(pad), .12)
        self.assertTrue(path.covers(LineString([(-.12, 0), (-.12, 1.15)])))
        self.assertAlmostEqual(path.buffer(.12).bounds[0], -.24)
        # A nearby open contour with independent ends is not a clipped side.
        extra = LineString([(-.18, .1), (-.128, 0), (-.128, 1.15), (-.18, 1.2)])
        self.assertIn(extra, optimized(contour=extra)[0])
        blocked = box(-.22, .45, -.21, .5)
        for options in (dict(signal=blocked), dict(holes=blocked), dict(strips=(blocked,)),
                        dict(fixed=side), dict(ends=slots[:1]), dict(ends=slots + slots[:1])):
            with self.subTest(options=options):
                kept, joined, _, _ = optimized(**options)
                self.assertFalse(joined)
                self.assertIn(side, kept)

    def test_tangents_stay_outside_every_pad_corner_at_project_grooves(self):
        from monitor.pour_channels import _quarter_turn
        from shapely import LineString, Point
        for width in (.18, .2, .22, .24, .26, .3, .34, .4, .5):
            radius = width/2
            for sx, sy in ((1, 1), (-1, 1), (-1, -1), (1, -1)):
                with self.subTest(width=width, sx=sx, sy=sy):
                    coords = list(_quarter_turn(0, 0, sx, sy, radius))
                    self.assertEqual(len(coords), 5)
                    self.assertAlmostEqual(coords[0][0], sx * radius)
                    self.assertAlmostEqual(coords[-1][1], sy * radius)
                    self.assertGreaterEqual(LineString(coords).distance(Point(0, 0)),
                                            radius - 1e-9)

    def test_tangent_rounding_cannot_exempt_a_cut_elsewhere(self):
        from monitor.cam_geometry import _stock_owners, NC_GRID
        from shapely import Polygon, box
        stock, conductor = box(0, 0, 8, 8), box(2, 2, 6, 6)
        mark = box(1, 1, 2 + NC_GRID/2, 2.1)
        allowed = mark.intersection(conductor)
        self.assertFalse(_stock_owners(conductor, stock, mark, [], Polygon()))
        self.assertTrue(_stock_owners(conductor, stock, mark, [], Polygon(), tangencies=allowed))
        other = box(1, 3, 2 + NC_GRID/2, 4)
        self.assertFalse(_stock_owners(conductor, stock, mark.union(other), [], Polygon(),
                                       tangencies=allowed))
        deeper = box(1, 1, 2 + 2*NC_GRID, 2.1)
        self.assertFalse(_stock_owners(conductor, stock, deeper, [], Polygon(), tangencies=deeper))

    def test_widening_and_joins_keep_the_original_lane(self):
        from monitor.cam_geometry import generate, emitted_paths
        from monitor.jobs import parse_program
        _, lines = self.plan()
        data = framed()
        with tempfile.TemporaryDirectory() as work:
            for overlap in (50, 75):
                report, _, code = generate(
                    data, package(data)["project"], profile(), 3, Path(work),
                    allow_pad_trim=True, isolation_passes=2,
                    isolation_overlap_percent=overlap, overcut_mm=.2)
                self.assertIsNotNone(code, report["checks"])
                self.assertTrue(report["optimization"]["sharedPour"])
                self.assertEqual(report["checks"]["copperLossMm2"], 0)
                newer = emitted_paths(parse_program("isolation.nc", code))
                self.assertTrue(newer.buffer(.0001).covers(lines))
