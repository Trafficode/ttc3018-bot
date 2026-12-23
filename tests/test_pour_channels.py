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
           thermal=False, diagonal=None, phase=.000001):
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
    if diagonal is not None:
        # Two parallel 45-degree edges. Their perpendicular separation is
        # diagonal / sqrt(2). Translate both to vary NC rounding independently.
        def slope(offset):
            x = 6 + phase + offset
            return [(x, 13), (x + 7, 6), (x + 8, 6), (x + 1, 13), (x, 13)]

        traces = [slope(-1), slope(diagonal)]
    elif pair or blind:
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

    def test_rounded_bank_can_reach_only_unused_stock(self):
        from monitor.pour_channels import _classify_necks
        from monitor.stock_pours import pour_obstacles
        from shapely import Point, box, union_all

        # A fill-width opening rounds off the tip of a faceted bank.
        # The narrow mouth still has just one root and feeds no circuit.
        base = box(0, 0, 3, 5)
        bank = base.union(Point(3.04, 2.5).buffer(.2, quad_segs=8))
        stock = box(4, 0, 6, 5)
        land = union_all([bank, stock, box(2.9, 2.315, 4.1, 2.685)])
        artwork = gerber([bank.exterior.coords])
        flash = b"%ADD10R,0.10X0.10*%\nD10*\nX3200000Y2500000D03*\n"
        trace = b"%ADD10C,0.1*%\nD10*\nX3150000Y2500000D02*\nX3300000Y2500000D01*\n"
        extra = gerber([box(3.15, 2.45, 3.25, 2.55).exterior.coords])
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "bank.gbr"
            for feature, keep in ((b"", True), (flash, False), (trace, False),
                                  (extra[extra.index(b"G36"):extra.index(b"M02")], False)):
                with self.subTest(feature=feature):
                    path.write_bytes(artwork.replace(b"M02*", feature + b"M02*"))
                    guard = pour_obstacles(path, [1, 0, 0, 1, 0, 0])
                    weak, strips = _classify_necks(land, bank, .4, [stock],
                                                   copper=bank, obstacles=guard)
                    self.assertEqual(bool(weak), not keep)
                    self.assertEqual(bool(strips), keep)
                    other = bank.union(box(3.6, 2.42, 3.72, 2.56))
                    self.assertEqual(_classify_necks(land, bank, .4, [stock], copper=other,
                                                     obstacles=guard), ([stock], ()))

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

    def test_faceted_offset_must_not_approve_shortcut_at_a_pour_corner(self):
        from shapely import LineString, Polygon
        from monitor.pour_channels import _contour
        copper = Polygon([(0, 0), (.01, -.06), (.15, -.06), (.15, .2), (0, .2)])
        route = LineString([(-.1202, 0), (-.1202, -.01), (-.11634, -.0667)])
        chord = LineString([route.coords[0], route.coords[-1]])
        self.assertTrue(copper.buffer(.12, quad_segs=48).disjoint(chord))
        self.assertLess(chord.distance(copper), .12)
        for line in (route, route.reverse()):
            safe = _contour(line, copper, .12, .004)
            self.assertGreaterEqual(LineString(safe).distance(copper), .12)
            # A larger gap still allows the single straight cut.
            self.assertEqual(len(_contour(line, copper, .119, .004)), 2)

    def test_preview_reports_rejected_shared_plan_but_not_disabled_reuse(self):
        from monitor.copper_preview import render
        with patch("monitor.pour_channels.SharedPour.verify", return_value=None):
            _, rejected = render(framed(), .34, 1, 0, 0)
        self.assertFalse(rejected["sharedPour"])
        self.assertTrue(rejected["sharedPourFallback"])
        for consent in (True, False):
            _, result = render(framed(consent=consent), .34, 1, 0, 0)
            self.assertEqual(result["sharedPour"], consent)
            self.assertFalse(result["sharedPourFallback"])

    def test_diagonal_one_groove_gap_survives_nc_rounding(self):
        from monitor.copper_preview import render
        # 0.480833 / sqrt(2) = 0.340000275... mm. The ideal cutter fits,
        # but rounding a coordinate to 5 decimals can nick either side.
        for phase in range(10):
            with self.subTest(phase=phase):
                report, cuts = self.plan(thermal=True, diagonal=.480833, phase=phase * 1e-6)
                self.assertTrue(report["optimization"]["sharedPour"])
                self.assertIsNone(report["padTrimReview"])
                self.assertEqual(report["checks"]["copperLossMm2"], 0)
                self.assert_thermal_turns(cuts)
        _, preview = render(framed(thermal=True, diagonal=.480833), .34, 1, 0, 0, details=True)
        self.assertTrue(preview["sharedPour"])
        self.assertFalse(preview["padTrim"])
        self.assertNotIn("error", preview["cleanup"])

    def assert_thermal_turns(self, cuts):
        from shapely import box, get_parts, line_merge
        slots = line_merge(cuts.intersection(box(8.9, 1.1, 11.1, 2.9)))
        self.assertEqual(len(get_parts(slots)), 4)
        for turn in get_parts(slots):
            self.assertTrue(turn.is_simple)
            self.assertGreaterEqual(len(turn.coords), 5)
        sweep = slots.buffer(.17, quad_segs=32)
        self.assertAlmostEqual(sweep.intersection(box(9.3, 1.5, 10.7, 2.5)).area, 0)
        self.assertFalse(sweep.intersects(box(9.8, 1, 10.2, 3)))
        self.assertFalse(sweep.intersects(box(8, 1.8, 12, 2.2)))

    def test_real_undercut_still_requires_review_and_recovers_remote_thermals(self):
        for net in ("/GND", "VCC"):
            for lanes, overlap in ((1, 0), (2, 50)):
                with self.subTest(net=net, lanes=lanes):
                    report, cuts = self.plan(net=net, thermal=True, diagonal=.44,
                                             lanes=lanes, overlap=overlap)
                    self.assertFalse(report["optimization"]["sharedPour"])
                    self.assertTrue(report["padTrimReview"]["requiresAcceptance"])
                    self.assertGreater(report["checks"]["copperLossMm2"], .01)
                    self.assertEqual(report["optimization"]["recoveredThermalPaths"], 4)
                    self.assert_thermal_turns(cuts)

    def test_rejected_shared_route_cannot_silently_drop_reliefs(self):
        with patch("monitor.pour_channels.shared_pour", return_value=None):
            report, cuts = self.plan(thermal=True)
        self.assertFalse(report["optimization"]["sharedPour"])
        self.assertEqual(report["optimization"]["recoveredThermalPaths"], 4)
        self.assert_thermal_turns(cuts)

    def test_incomplete_or_intrusive_recovery_blocks_nc_even_with_trim_review(self):
        from monitor.cam_geometry import generate
        from monitor.pour_channels import fallback_reliefs
        data = framed(thermal=True, diagonal=.44)
        for fault in ("omit", "damage"):
            def faulty(*args):
                paths, witness, turns = fallback_reliefs(*args)
                if fault == "omit":
                    paths.pop()
                else:
                    # The centre stays outside the pad, but the cutter
                    # touches it. An unrelated trim cannot authorize it.
                    paths.append([(9.16, 1.6), (9.16, 1.7)])
                return paths, witness, turns

            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as work, \
                    patch("monitor.pour_channels.fallback_reliefs", side_effect=faulty):
                report, _, code = generate(data, package(data)["project"], profile(),
                                           3, Path(work), allow_pad_trim=True)
                self.assertIsNone(code)
                self.assertFalse(report["checks"]["passed"])
                self.assertTrue(any("termicznym" in f["message"]
                                    for f in report["checks"]["findings"]))

    def test_rail_rounding_budget_is_local_and_never_licenses_a_narrow_gap(self):
        from monitor.pour_channels import _rail_contacts
        from monitor.cam_geometry import NC_GRID, _stock_owners
        from shapely import LineString, Polygon, box
        pad = box(2, 2, 5, 6)
        mid = LineString([(1.88, 2.5), (1.88, 3.5)])
        guard = _rail_contacts([mid], pad, pad, .12)
        stock = box(0, 0, 8, 8)
        contact = box(1.7, 2.5, 2 + NC_GRID/3, 3.5)
        self.assertTrue(_stock_owners(pad, stock, contact, [], Polygon(), tangencies=guard))
        elsewhere = box(1.7, 4, 2 + NC_GRID/3, 5)
        self.assertFalse(_stock_owners(pad, stock, elsewhere, [], Polygon(), tangencies=guard))
        tight = pad.union(box(1, 2, 1.76 + NC_GRID/3, 6))
        self.assertIsNone(_rail_contacts([mid], tight, tight, .12))
        long_pad = box(2, 2, 5, 60)
        shallow = box(1.7, 3, 2 + NC_GRID/2, 58)
        self.assertFalse(_stock_owners(long_pad, box(0, 0, 8, 64), shallow, [], Polygon(),
                                       tangencies=long_pad))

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
        for net in ("/GND", "VCC"):
            with self.subTest(net=net):
                report, cuts = self.plan(net=net, thermal=True)
                self.assertTrue(report["optimization"]["sharedPour"])
                self.assertIsNone(report["padTrimReview"])
                self.assertEqual(report["checks"]["copperLossMm2"], 0)
                self.assert_thermal_turns(cuts)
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

    def test_one_clipped_hook_meets_a_blind_slot_in_all_orientations(self):
        from monitor.cam_geometry import MARGIN, TOLERANCE, unique_cut_paths
        from monitor.pour_channels import _required_arcs, _thermal_paths
        from shapely import LineString, Point, Polygon, box, union_all
        from shapely.affinity import rotate, scale

        empty = Polygon()
        for r in (.12, .17):
            for angle in (0, 90, 180, 270):
                for mirror in (1, -1):
                    with self.subTest(radius=r, angle=angle, mirror=mirror):
                        def orient(g):
                            return rotate(scale(g, mirror, 1, origin=(0, 0)), angle, origin=(0, 0))

                        pad = orient(box(-2, -2, 0, 0))
                        arm = orient(LineString([(r, -.75), (r, .01)]))
                        side = orient(LineString([(-1.85, r + MARGIN), (0, r + MARGIN),
                                                  (.05, r - .01), (.03, 1)]))
                        gap = pad.buffer(2*r, join_style="mitre")
                        guard = pad.buffer(2*r + MARGIN + TOLERANCE, join_style="mitre")
                        ends = set()
                        parts = list(_required_arcs([side], empty, guard, gap, r, clipped_ends=ends))
                        self.assertEqual(len(ends), 1)
                        if mirror < 0:
                            parts[0] = parts[0].reverse()
                        kept, turns, required, _ = _thermal_paths(
                            pad, [arm], parts, pad, empty, empty, empty, (), r, clipped_ends=ends)
                        self.assertEqual(len(turns), 1)
                        paths = unique_cut_paths([list(p.coords) for p in kept + turns])
                        self.assertEqual(len(paths), 1)
                        path = LineString(paths[0])
                        self.assertTrue(path.is_simple)
                        self.assertGreaterEqual(path.distance(pad), r - 1e-9)
                        self.assertLess(path.distance(Point(side.coords[0])), 1e-9)
                        self.assertLess(path.distance(Point(arm.coords[0])), 1e-9)
                        self.assertGreater(path.distance(Point(next(iter(ends)))), r)
                        swept = path.buffer(r, quad_segs=32).buffer(TOLERANCE)
                        old = union_all(parts + [arm]).buffer(r, quad_segs=32)
                        self.assertTrue(swept.covers(old.intersection(pad.buffer(2*r, quad_segs=32))))
                        self.assertTrue(swept.covers(required[0]))

    def test_blind_relief_finishes_on_verified_signal_separator(self):
        from monitor.pour_channels import _thermal_paths
        from shapely import affinity, LineString, Point, Polygon, box, union_all

        for angle in (0, 90, 180, 270):
            for mirror in (1, -1):
                def orient(shape):
                    return affinity.rotate(affinity.scale(shape, mirror, 1, origin=(0, 0)),
                                           angle, origin=(0, 0))

                pad, empty = orient(box(-2, -2, 0, 0)), Polygon()
                arm = orient(LineString([(.12, -.20), (.12, -.066)]))
                hook = orient(LineString([(.045, .12), (.093, .093), (.123, .045),
                                          (.128, -.03), (.253, .10)]))
                rail = orient(LineString([(-1, .12), (.045, .12)]))
                signal = orient(box(-1, .24, .05, 1))
                clips = {hook.coords[-1]}
                kept, turns, witness, _ = _thermal_paths(
                    pad, [arm], [hook], pad, signal, empty, empty, (), .12,
                    rails=rail, clipped_ends=clips)
                self.assertFalse(kept)
                self.assertEqual(len(turns), 1)
                self.assertEqual(turns[0].coords[0], arm.coords[0])
                self.assertLess(Point(turns[0].coords[-1]).distance(rail), 1e-9)
                sweep = union_all([rail, *turns]).buffer(.12, quad_segs=32)
                self.assertLess(sweep.intersection(pad.union(signal)).area, 1e-12)
                self.assertTrue(sweep.buffer(.005).covers(witness[0]))
                for track, ends, guard in ((None, clips, empty), (rail, set(), empty),
                        (rail, clips, hook), (orient(LineString([(.045, .12), (.045, .5)])), clips, empty)):
                    kept, turns, _, _ = _thermal_paths(
                        pad, [arm], [hook], pad, signal, guard, empty, (), .12,
                        rails=track, clipped_ends=ends)
                    self.assertFalse(turns)
                    self.assertCountEqual(kept, [arm, hook])

    def test_clipped_side_can_reach_a_verified_spoke_without_a_second_slot(self):
        from monitor.pour_channels import _thermal_paths
        from shapely import LineString, Polygon, box

        pad, empty = box(-2, -2, 0, 0), Polygon()
        arm = LineString([(-.6, .12), (.011, .12)])
        side = LineString([(.253, -.08), (.128, .01), (.128, -.272),
                           (.2, -.272), (.253, -.24)])
        owner = pad.union(box(-.1, -.6, .3, -.4))
        ends = {side.coords[0], side.coords[-1]}
        for metal, clips, accepted in ((owner, ends, True), (owner, set(), False),
                                        (pad, ends, False), (pad.union(box(0, -.6, .16, -.4)), ends, False)):
            kept, turns, _, _ = _thermal_paths(
                pad, [arm], [side], metal, empty, empty, empty, (), .12, clipped_ends=clips)
            self.assertEqual(len(turns), int(accepted))
            if accepted:
                self.assertFalse(kept)
                self.assertIn((.12, -.279), turns[0].coords)
                self.assertGreaterEqual(turns[0].distance(metal), .12 - 1e-9)
            else:
                self.assertCountEqual(kept, [arm, side])

    def test_tiny_closed_corner_loop_requires_the_same_thermal_opening(self):
        from monitor.pour_channels import _thermal_paths
        from shapely import LineString, Polygon, box

        pad, empty = box(-2, -2, 0, 0), Polygon()
        slot = LineString([(-.6, .12), (.01, .12)])
        arm = LineString([(.12, -.6), (.12, .01)])
        loop = LineString([(.055, .112), (.08, .097), (.07, .114), (.055, .112)])
        pocket = box(-.8, -.8, .24, .24).difference(pad)
        owner = box(-3, -3, 1, 1).difference(pocket)
        for metal, hole, drop in ((owner, empty, True), (pad, empty, False),
                                   (owner, box(.17, .14, .2, .15), False)):
            kept, turns, _, _ = _thermal_paths(
                pad, [slot, arm], [loop], metal, empty, pocket, hole, (), .12)
            self.assertEqual(loop not in kept, drop)

    def test_obround_fragments_join_only_with_real_spokes_and_clear_sweep(self):
        from monitor.pour_channels import _join_obrounds
        from shapely import affinity, LineString, Polygon, box, union_all

        stock, empty = box(-5, -5, 5, 5), Polygon()
        axis = LineString([(-.5, 0), (.5, 0)])
        pad = axis.buffer(1.3, quad_segs=96)
        outside = stock.difference(axis.buffer(1.55, quad_segs=96))
        owner = union_all([pad, outside, box(-.2, -2, .2, 2), box(-2, -.2, 2, .2)])
        slots = [LineString([(.321*x, 1.42*y), (.48*x, 1.42*y)])
                 for x in (-1, 1) for y in (-1, 1)]
        for angle in (0, 90):
            def rotate(g):
                return affinity.rotate(g, angle, origin=(0, 0))

            for metal, obstacle, accepted in ((owner, empty, True), (pad, empty, False),
                    (owner, box(1.81, .4, 2.1, .9), False), (outside, empty, False)):
                retained = list(map(rotate, slots))
                turns, required = [], []
                land = rotate(pad.envelope)
                _join_obrounds([land], land, retained, turns, required, rotate(metal),
                               rotate(obstacle), empty, (), .12, stock, None)
                if accepted:
                    self.assertFalse(retained)
                    self.assertEqual(len(turns), 4)
                    self.assertTrue(all(p.length > 1 for p in turns))
                    self.assertGreaterEqual(union_all(turns).distance(rotate(axis)), 1.42 - 1e-9)
                    self.assertTrue(union_all(turns).buffer(.125).covers(required[0]))
                else:
                    self.assertFalse(turns)
                    self.assertEqual(len(retained), 4)

    def test_lands_require_matching_flash_net_and_native_evidence(self):
        from monitor.stock_pours import _pads, routed_centers
        from shapely import box

        matrix = [-1, 0, 0, 1, 20, 1]
        artwork = """%FSLAX46Y46*%
%MOMM*%
%LPD*%
%ADD10R,1.0X1.2*%
%ADD11C,0.4*%
%ADD12O,3.0X2.0*%
%TO.N,GND*%
%TO.P,U3,2*%
D10*
X5000000Y3000000D03*
D12*
X8000000Y3000000D03*
%TD*%
%TO.N,GND*%
D11*
X5000000Y3000000D02*
X8000000Y3000000D01*
M02*
"""
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "copper.gbr"
            path.write_text(artwork, encoding="ascii")
            owner = box(10, 0, 20, 6)
            zone = {"net": "GND", "routedLandCentersMm": [[5, 3], [8, 3]]}
            self.assertEqual(routed_centers(zone, path, matrix, owner), {(15, 4)})
            self.assertFalse(routed_centers(zone, path, matrix, box(14, 0, 20, 6)))
            self.assertFalse(routed_centers({"net": "GND"}, path, matrix, owner))
            for net, expected in (("GND", 1), ("VCC", 0)):
                ovals = []
                self.assertEqual(len(list(_pads(path, matrix, obrounds=ovals, net=net))), 2)
                self.assertEqual(len(ovals), expected)
            path.write_text(artwork.replace("%TO.N,GND*%", "%TO.N,VCC*%", 1), encoding="ascii")
            self.assertFalse(routed_centers(zone, path, matrix, owner))

    def test_direct_land_keeps_unproven_and_separate_return_cuts(self):
        from monitor.pour_channels import _share_routed_edges
        from shapely import LineString, Polygon, box

        pad, empty = box(0, 0, 1, .6), Polygon()
        arc = LineString([(1.2, -.2), (-.12, -.12), (-.12, .72), (1.2, .8)])
        rail = [(1.2, -.2), (-.2, -.2), (-.2, .8), (1.2, .8)]
        mark = {(.5, .3)}
        for direct, cut, fixed, drop in (
                (mark, rail, empty, True), (set(), rail, empty, False),
                (mark, rail[:-1], empty, False), (mark, rail, arc, False),
                (mark, [rail[0], (-.5, -.2), (-.5, .8), rail[-1]], empty, False)):
            self.assertEqual(_share_routed_edges([arc], pad, direct, pad, [cut], fixed, .24),
                             [] if drop else [arc])

    def test_two_clipped_ends_and_short_arm_form_one_turn(self):
        from monitor.cam_geometry import MARGIN, TOLERANCE
        from monitor.pour_channels import _required_arcs, _thermal_paths
        from shapely import LineString, Polygon, box, union_all
        from shapely.affinity import rotate, scale

        empty = Polygon()
        for r in (.12, .17):
            for angle in (0, 90, 180, 270):
                for mirror in (1, -1):
                    with self.subTest(radius=r, angle=angle, mirror=mirror):
                        def orient(g):
                            return rotate(scale(g, mirror, 1, origin=(0, 0)), angle, origin=(0, 0))

                        pad = orient(box(-2, -2, 0, 0))
                        arm = orient(LineString([(r, -.6), (r, .01)]))
                        short = orient(LineString([(-.34, r), (-.8, r)]))
                        side = orient(LineString([(-.28, 1), (-.28, r + MARGIN),
                                                  (0, r + MARGIN), (.35*r, r), (.25*r, 1)]))
                        guard = pad.buffer(2*r + MARGIN + TOLERANCE, join_style="mitre")
                        ends = set()
                        parts = list(_required_arcs([side], empty, guard,
                                     pad.buffer(2*r, join_style="mitre"), r, clipped_ends=ends))
                        self.assertEqual(len(ends), 2)
                        if mirror < 0:
                            short, parts[0] = short.reverse(), parts[0].reverse()
                        retired = []
                        kept, turns, required, _ = _thermal_paths(
                            pad, [arm, short], parts, pad, empty, empty, empty, (), r,
                            clipped_ends=ends, retired_hooks=retired)
                        self.assertEqual(len(retired), 1)
                        self.assertTrue(retired[0].disjoint(pad))
                        self.assertFalse(kept)
                        self.assertEqual(len(turns), 1)
                        path = turns[0]
                        self.assertEqual({path.coords[0], path.coords[-1]},
                                         {arm.coords[0], short.coords[-1 if mirror > 0 else 0]})
                        self.assertTrue(path.is_simple)
                        self.assertGreaterEqual(path.distance(pad), r - 1e-9)
                        self.assertTrue(pad.buffer(r + 1e-6, join_style="mitre").covers(path))
                        old = union_all(parts + [arm, short]).buffer(r, quad_segs=32)
                        sweep = path.buffer(r, quad_segs=32).buffer(TOLERANCE)
                        self.assertTrue(sweep.covers(old.intersection(pad.buffer(2*r, quad_segs=32))))
                        self.assertTrue(sweep.covers(required[0]))

    def test_only_local_empty_widening_loops_can_be_skipped(self):
        from monitor.cam_geometry import _retired_loop
        from shapely import box
        pad = box(0, 0, 2, 1)
        hook = box(.1, 1.24, .45, 1.37)
        loop = list(box(.17, 1.45, .18, 1.46).exterior.coords)
        self.assertTrue(_retired_loop(loop, [hook], pad, .24))
        self.assertFalse(_retired_loop(loop, [], pad, .24))
        self.assertFalse(_retired_loop(loop[:-1], [hook], pad, .24))
        self.assertFalse(_retired_loop(loop, [hook], pad.union(box(.172, 1.452, .178, 1.456)), .24))
        self.assertFalse(_retired_loop(loop, [box(.1, 1.24, .45, 1.26)], pad, .24))
        longer = list(box(.17, 1.45, 1.85, 1.46).exterior.coords)
        self.assertFalse(_retired_loop(longer, [hook], pad, .24))

    def test_clipped_return_requires_two_proven_ends_and_a_unique_safe_slot(self):
        from monitor.pour_channels import _thermal_paths
        from shapely import LineString, Polygon, box
        empty, pad = Polygon(), box(-2, -2, 0, 0)
        arm = LineString([(.12, -.6), (.12, .01)])
        short = LineString([(-.34, .12), (-.8, .12)])
        side = LineString([(-.28, .253), (-.28, .128), (0, .128), (.05, .12), (.04, .253)])
        ends = {side.coords[0], side.coords[-1]}
        obstacle = box(-.33, .18, -.31, .23)

        def verify(slots=(arm, short), contours=(side,), clips=ends, fixed=empty,
                   signal=empty, holes=empty, strips=()):
            kept, turns, _, _ = _thermal_paths(pad, slots, contours, pad, signal, fixed,
                                                holes, strips, .12, clipped_ends=clips)
            self.assertFalse(turns)
            self.assertEqual(kept, [*contours, *slots])

        verify(clips={side.coords[0]})
        verify(clips=set())
        verify(slots=(arm,))
        verify(slots=(arm, short, short.reverse()))
        verify(contours=(side, side.reverse()))
        verify(fixed=side)
        verify(holes=obstacle)
        verify(signal=obstacle)
        verify(strips=(obstacle,))

    def test_preserve_real_junctions_obstacles_and_ambiguous_clips(self):
        from monitor.pour_channels import _thermal_paths
        from shapely import LineString, Polygon, box
        pad, empty = box(-2, -2, 0, 0), Polygon()
        arm = LineString([(.12, -.75), (.12, .01)])
        side = LineString([(-1.85, .128), (0, .128), (.05, .11), (.03, .253)])
        obstacle = box(.145, .145, .16, .16)

        def verify(signal=empty, holes=empty, fixed=empty, strips=(), ends=((.03, .253),),
                   contours=(side,), slots=(arm,)):
            kept, turns, _, _ = _thermal_paths(pad, slots, contours, pad, signal, fixed,
                                                holes, strips, .12, clipped_ends=ends)
            self.assertFalse(turns)
            self.assertEqual(kept, [*contours, *slots])

        verify(ends=())
        verify(contours=(side, side.reverse()))
        verify(slots=(arm, arm))
        verify(signal=obstacle)
        verify(holes=obstacle)
        verify(fixed=side)
        verify(strips=(obstacle,))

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
