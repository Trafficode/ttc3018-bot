# ---------------------------------------------------------------------------
# test_cam.py
# 2026-11-08
# - Real Gerber fixtures, independent sweep rejection and collection contracts.
# ---------------------------------------------------------------------------
"""All tests are offline and never construct a serial controller."""

import base64
import copy
import io
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile
from http.server import ThreadingHTTPServer
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from monitor.cam import CamCollection, write_json
from monitor.library import PackageLibrary, digest
from monitor.profiles import fingerprint
from monitor.server import Handler

try:
    from monitor.cam_geometry import (
        contour_paths, emit_program, generate, read_copper,
        transform_geometry, verify_sweep)
    from shapely.geometry import box
    GEOMETRY = True
except ImportError:
    GEOMETRY = False


def profile():
    """A fixed calibrated width, separate from nominal tip geometry."""
    result = {"id": "1234567890abcdef", "name": "Measured fixture",
              "depth": .08, "model": {"intercept_mm": .3, "slope": .5,
                                       "min_depth": .01, "max_depth": .3},
              "conditions": {"tip": .1, "angle": 30, "feed": 60,
                             "plunge": 5, "power": 1000}}
    result["fingerprint"] = fingerprint(result)
    return result


def gerber(regions):
    """Real RS-274-X regions; input coordinates are millimetres."""
    lines = ["%FSLAX46Y46*%", "%MOMM*%", "%LPD*%", "G01*"]
    for points in regions:
        lines.append("G36*")
        for index, (x, y) in enumerate(points):
            lines.append(f"X{round(x * 1e6)}Y{round(y * 1e6)}"
                         f"D{'02' if index == 0 else '01'}*")
        lines.append("G37*")
    return ("\n".join(lines) + "\nM02*\n").encode()


def archive(gap=2):
    """Two known rectangular copper lands, with a variable gap."""
    first = [(2, 2), (4, 2), (4, 4), (2, 4), (2, 2)]
    x = 4 + gap
    second = [(x, 2), (x+2, 2), (x+2, 4), (x, 4), (x, 2)]
    outline = ("%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\n"
               "%ADD10C,0.05*%\nD10*\nG01*\nX0Y0D02*\n"
               "X20000000Y0D01*\nX20000000Y20000000D01*\n"
               "X0Y20000000D01*\nX0Y0D01*\nM02*\n")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as result:
        result.writestr("fixture-F_Cu.gtl", gerber([first, second]))
        result.writestr("fixture-B_Cu.gbl", gerber([first, second]))
        result.writestr("fixture-Edge_Cuts.gm1", outline)
        result.writestr("copper-plan.json", json.dumps({
            "sourceHash": "a" * 64, "settings": {"layer": "B.Cu"}}))
        result.writestr("validation.json", '{"issues":0,"findings":[]}')
        result.writestr("copper-readback.json", '{"findings":[]}')
    return output.getvalue()


def package(data):
    """Collection payload with the exact shared datum declared by Tractor."""
    return {"schemaVersion": 1, "camConfirmed": False,
            "project": {"id": "fixture", "name": "Fixture PCB",
                        "revision": "fixture", "boardHash": "a" * 64,
                        "side": "B.Cu", "datum": "KiCad absolute board "
                        "datum; shared copper, drills and outline"},
            "files": [{"kind": "cad", "name": "cad.zip",
                       "content": base64.b64encode(data).decode(),
                       "sha256": digest(data)}]}


@unittest.skipUnless(GEOMETRY, "Install requirements-cam.txt for geometry")
class GeometryTests(unittest.TestCase):
    """Exercise real parser offsets and independent emitted-path checks."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.project = package(archive())["project"]

    def ground_archive(self, *, witness=True, mode="/GND", tampered=False):
        frame = gerber([[(.5, .5), (19.5, .5), (19.5, 19.5), (.5, 19.5), (.5, .5)]])
        hole = gerber([[(4, 4), (16, 4), (16, 16), (4, 16), (4, 4)]])
        pad = gerber([[(8, 8), (12, 8), (12, 12), (8, 12), (8, 8)]])
        copper = (frame.split(b"M02")[0] + b"%LPC*%\nG36*" +
                  hole.split(b"G36*")[1].split(b"M02")[0] +
                  b"%LPD*%\nG36*" + pad.split(b"G36*")[1])
        output = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(archive())) as source, zipfile.ZipFile(output, "w") as dest:
            for name in source.namelist():
                data = source.read(name)
                if name.endswith((".gtl", ".gbl")):
                    data = copper
                elif name == "copper-plan.json":
                    plan = json.loads(data)
                    plan["settings"]["layer"] = self.project["side"]
                    plan["isolationPolicy"] = {"version": 1, "simplifyMm": .004, "groundNet": mode}
                    data = json.dumps(plan).encode()
                elif name == "copper-readback.json" and witness:
                    data = json.dumps({"findings": [], "groundPour": {
                        "net": "/GND", "pointMm": [1, 10], "areaMm2": 217,
                        "gerberSha256": "0"*64 if tampered else digest(copper)}}).encode()
                dest.writestr(name, data)
        return output.getvalue()

    def test_only_outer_ground_is_omitted_on_both_sides_and_lane_counts(self):
        for side in ("B.Cu", "F.Cu"):
            self.project["side"] = side
            for passes in (1, 2):
                report, view, nc = generate(self.ground_archive(), self.project,
                    profile(), 3, self.directory, isolation_passes=passes, allow_pad_trim=True)
                self.assertIsNotNone(nc, report["checks"])
                self.assertTrue(report["optimization"]["groundToEdge"])
                self.assertGreater(report["optimization"]["beforeCommands"], report["commands"])
                self.assertEqual(report["checks"]["protectedIslands"], 2)
                self.assertEqual(report["checks"]["copperLossMm2"], 0)
                self.assertTrue(all(3 < x < 17 for path in view["paths"] for x, _ in path))

    def test_edge_preserved_without_matching_consent_and_readback(self):
        for options in ({"mode": None}, {"mode": "VCC"}, {"witness": False}, {"tampered": True}):
            report, view, nc = generate(self.ground_archive(**options), self.project,
                                        profile(), 3, self.directory, allow_pad_trim=True)
            self.assertIsNotNone(nc)
            self.assertFalse(report["optimization"]["groundToEdge"])
            self.assertLess(min(x for path in view["paths"] for x, _ in path), 1)

    def test_simplification_keeps_fixed_ends_and_rejects_bad_candidate(self):
        from monitor.cam_geometry import simplify_paths
        path = [[2, 1], [3, 1.003], [4, 1]]
        self.assertEqual(simplify_paths([path], .004), [[[2, 1], [4, 1]]])
        self.assertEqual(simplify_paths([path], .002), [path])
        with patch("monitor.cam_geometry.simplify_paths",
                   return_value=[[[1, 1], [17, 3]]]):
            report, _, nc = generate(self.ground_archive(), self.project, profile(),
                                     3, self.directory, allow_pad_trim=True)
        self.assertIsNotNone(nc)
        self.assertEqual(report["commands"], report["optimization"]["beforeCommands"])
        self.assertFalse(report["optimization"]["groundToEdge"])
        self.assertEqual(report["optimization"]["simplifyMm"], 0)

    def test_informational_silkscreen_notices_allow_cam_but_other_findings_block(self):
        from monitor.cam_geometry import read_archive
        def revised(findings, issues=0, source_hash='a'*64):
            result=io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(archive())) as original, zipfile.ZipFile(result,'w') as out:
                for name in original.namelist():
                    data=original.read(name)
                    if name=='validation.json':data=json.dumps({'issues':issues,'findings':findings}).encode()
                    if name=='copper-plan.json':data=json.dumps({'sourceHash':source_hash,'settings':{'layer':'B.Cu'}}).encode()
                    out.writestr(name,data)
            return result.getvalue()
        notice={'type':'silk_overlap','severity':'warning','informational':True}
        copper,stock=read_archive(revised([notice,{**notice,'type':'silk_over_copper'}]),self.project,self.directory)
        self.assertFalse(copper.is_empty);self.assertEqual(stock.area,400)
        for findings,issues in (([{**notice,'type':'clearance'}],0),([{**notice,'severity':'error'}],0),([{**notice,'informational':False}],0),([notice],1),([],False),(None,0)):
            with self.subTest(findings=findings,issues=issues),self.assertRaises(ValueError):
                read_archive(revised(findings,issues),self.project,self.directory)
        with self.assertRaisesRegex(ValueError,'nie odpowiada'):
            read_archive(revised([notice],source_hash='b'*64),self.project,self.directory)

    def test_real_gerber_generates_calibrated_linear_program(self):
        report, preview, content = generate(
            archive(), self.project, profile(), 3, self.directory)
        self.assertTrue(report["checks"]["passed"])
        self.assertEqual(report["checks"]["protectedIslands"], 2)
        self.assertAlmostEqual(report["diameterMm"], .34)
        self.assertTrue(content.startswith("; BARK_BEETLE_PROFILE"))
        self.assertIn("G1 Z-0.08000 F5", content)
        self.assertIn("M3 S1000", content)
        self.assertEqual(preview["bounds"], [0, 0, 20, 20])
        self.assertEqual(report["operations"]["drilling"], "not_prepared")

    def test_production_caps_45_and_90_degree_approaches_at_each_depth(self):
        tool = profile()
        tool.update(corner_feed=25, corner_distance_mm=.75, cut_passes=[
            {"depth": .04, "feed": 20, "power": 1000},
            {"depth": .08, "feed": 60, "power": 1000},
        ])
        tool["fingerprint"] = fingerprint(tool)
        path = [(0, 0), (1.5, 0), (2, 0), (3, 1), (3, 3), (4, 3)]
        _, nc = emit_program([path], tool, 3)
        codes = [line["code"] for line in nc["lines"]]
        # 0.75 mm before the 45-degree turn is on the earlier collinear segment.
        self.assertIn("G1X1.25000Y0.00000F60", codes)
        self.assertIn("G1X1.50000Y0.00000F20", codes)
        self.assertIn("G1X1.50000Y0.00000F25", codes)
        self.assertIn("G1X2.00000Y0.00000F25", codes)
        self.assertIn("G1X3.00000Y2.25000F60", codes)
        self.assertIn("G1X3.00000Y3.00000F25", codes)
        self.assertEqual(codes[-4], "G1X4.00000Y3.00000F60")

    def test_production_caps_the_approach_and_every_chord_of_a_rounded_turn(self):
        tool = profile()
        tool.update(corner_feed=25, corner_distance_mm=1)
        tool["fingerprint"] = fingerprint(tool)
        arc = [(math.cos(math.radians(degree)), math.sin(math.radians(degree)))
               for degree in range(0, 91, 10)]
        _, nc = emit_program([[(1, -3), *arc, (-3, 1)]], tool, 3)
        xy = [line["code"] for line in nc["lines"] if line["code"].startswith("G1X")]
        self.assertEqual(xy, ["G1X1.00000Y-1.00000F60", *(
            f"G1X{x:.5f}Y{y:.5f}F25" for x, y in arc), "G1X-3.00000Y1.00000F60"])

    def test_production_caps_shallow_arcs_without_a_radius_limit(self):
        tool = profile()
        tool["corner_feed"] = 25
        tool["fingerprint"] = fingerprint(tool)
        arc = [(100 * math.sin(math.radians(step / 4)),
                100 * (1 - math.cos(math.radians(step / 4)))) for step in range(12)]
        _, nc = emit_program([arc], tool, 3)
        xy = [line["code"] for line in nc["lines"] if line["code"].startswith("G1X")]
        self.assertEqual(xy, [f"G1X{x:.5f}Y{y:.5f}F25" for x, y in arc[1:]])

    def test_production_uses_each_pass_corner_settings_on_the_same_xy_path(self):
        from monitor.jobs import parse_program
        from monitor.profiles import check_cam_program

        tool = profile()
        tool.update(corner_feed=55, cut_passes=[
            {"depth": .03, "feed": 40, "power": 1000, "corner_feed": 10, "corner_distance_mm": .25},
            {"depth": .05, "feed": 50, "power": 1000, "corner_feed": 20, "corner_distance_mm": .75},
            {"depth": .08, "feed": 60, "power": 1000, "corner_feed": None},
        ])
        tool["fingerprint"] = fingerprint(tool)
        path = [(0, 0), (3, 0), (3, 3)]
        content, nc = emit_program([path], tool, 3)
        starts = [mark["index"] for mark in nc["pass_starts"]]
        ends = starts[1:] + [len(nc["lines"])]
        moves = [[line["code"] for line in nc["lines"][first:last] if line["code"].startswith("G1X")]
                 for first, last in zip(starts, ends)]
        self.assertEqual(moves, [
            ["G1X2.25000Y0.00000F40", "G1X2.75000Y0.00000F40", "G1X3.00000Y0.00000F10", "G1X3.00000Y3.00000F40"],
            ["G1X2.25000Y0.00000F50", "G1X2.75000Y0.00000F20", "G1X3.00000Y0.00000F20", "G1X3.00000Y3.00000F50"],
            ["G1X2.25000Y0.00000F60", "G1X2.75000Y0.00000F60", "G1X3.00000Y0.00000F60", "G1X3.00000Y3.00000F60"],
        ])
        tampered = content.replace("Y0.00000 F10", "Y0.00000 F20", 1)
        with self.assertRaisesRegex(ValueError, "posuwu XY"):
            check_cam_program(tool, parse_program("wrong-pass-feed.nc", tampered), {})

    def test_too_narrow_gap_returns_location_and_no_program(self):
        report, preview, content = generate(
            archive(.1), self.project, profile(), 3, self.directory)
        self.assertFalse(report["checks"]["passed"])
        self.assertIsNone(content)
        self.assertTrue(all("x" in value and "y" in value
                            for value in report["checks"]["findings"]))
        self.assertTrue(preview["paths"])

    def test_sweep_detects_tampered_nc_crossing_a_land(self):
        copper = box(2, 2, 4, 4).union(box(7, 2, 9, 4))
        paths = contour_paths(copper, .34)
        paths.append([[1, 3], [10, 3]])
        content, program = emit_program(paths, profile(), 3)
        report = verify_sweep(copper, box(0, 0, 20, 20), program, .34)
        self.assertFalse(report["passed"])
        self.assertGreater(report["copperLossMm2"], 1)

    def test_trim_candidate_enters_gap_and_quantifies_real_copper_loss(self):
        from monitor.cam_geometry import emitted_paths
        from shapely.geometry import Point
        report, preview, content = generate(archive(.1), self.project,
            profile(), 3, self.directory, allow_pad_trim=True)
        self.assertTrue(report["checks"]["passed"], report["checks"])
        self.assertTrue(content)
        self.assertGreater(report["checks"]["copperLossMm2"], .01)
        self.assertTrue(preview["removedCopper"])
        review = report["padTrimReview"]
        self.assertTrue(review["requiresAcceptance"])
        self.assertEqual(preview["padTrimReviewId"], review["id"])
        self.assertEqual(len(review["affectedIslands"]), 2)
        from monitor.jobs import parse_program
        paths = emitted_paths(parse_program('fixture.nc', content))
        self.assertLess(paths.distance(Point(15.95, 3)), .003)
        changed = profile();changed["depth"] = .06
        changed["fingerprint"] = fingerprint(changed)
        other, _, _ = generate(archive(.1), self.project, changed, 3,
            self.directory, allow_pad_trim=True)
        self.assertNotEqual(other["padTrimReview"]["id"], review["id"])

    def test_two_pass_band_uses_actual_stepover_in_generated_toolpaths(self):
        from monitor.cam_geometry import emitted_paths
        from monitor.jobs import parse_program
        from shapely.geometry import LineString
        # Mirrored first land is X=16..18, Y=2..4. Cross its lower band.
        probe_line = LineString([(17, 0), (17, 1.999)])
        for overlap, step in ((50, .17), (75, .085)):
            with self.subTest(overlap=overlap):
                report, preview, content = generate(archive(), self.project,
                    profile(), 3, self.directory, isolation_passes=2,
                    isolation_overlap_percent=overlap)
                self.assertTrue(report["checks"]["passed"], report["checks"])
                self.assertAlmostEqual(report["diameterMm"], .34)
                self.assertEqual(report["isolation"]["overlapPercent"], overlap)
                self.assertAlmostEqual(report["isolation"]["stepOverMm"], step)
                self.assertAlmostEqual(report["isolation"]["nominalWidthMm"], .34 + step)
                centre = emitted_paths(parse_program("two.nc", content))
                section = centre.buffer(.17, quad_segs=32).intersection(probe_line)
                self.assertAlmostEqual(section.length, .34 + step, delta=.004)
                hits = centre.intersection(probe_line)
                self.assertEqual(len(hits.geoms), 2)
                offsets = sorted(hit.y for hit in hits.geoms)
                self.assertAlmostEqual(offsets[1], 2 - .17 - .008, delta=.002)
                self.assertAlmostEqual(offsets[1] - offsets[0], step, delta=.002)
                self.assertEqual(preview["removedCopper"], [])

    def test_two_pass_tight_gap_keeps_loss_review_and_nc_validation(self):
        from monitor.jobs import parse_program
        from monitor.cam_geometry import emitted_paths
        from shapely.geometry import Point
        report, preview, content = generate(archive(.1), self.project,
            profile(), 3, self.directory, isolation_passes=2,
            allow_pad_trim=True)
        self.assertTrue(report["checks"]["passed"], report["checks"])
        self.assertTrue(report["padTrimReview"]["requiresAcceptance"])
        self.assertTrue(preview["removedCopper"])
        centre = emitted_paths(parse_program("two.nc", content))
        self.assertAlmostEqual(centre.distance(Point(15.95, 3)),
                               0, delta=.003)
        self.assertAlmostEqual(report["checks"]["wideningCopperLossMm2"], 0)

    def test_depth_passes_keep_xy_and_reject_skipped_or_changed_levels(self):
        from monitor.jobs import parse_program
        from monitor.profiles import check_cam_program
        selected = {**profile(), "depth_passes": 3}
        selected["fingerprint"] = fingerprint(selected)
        source = archive(.1)
        report, preview, content = generate(source, self.project, selected, 3, self.directory,
            allow_pad_trim=True, isolation_passes=2, isolation_overlap_percent=75)
        self.assertTrue(report["checks"]["passed"], report["checks"]["findings"])
        self.assertTrue(report["padTrimReview"]["requiresAcceptance"])
        levels = [.02667, .05333, .08]
        self.assertEqual(report["depthLevelsMm"], levels)
        self.assertEqual(report["depthPasses"], 3)
        cuts = [line for line in content.splitlines() if line.startswith("G1 Z")]
        self.assertEqual(cuts, [f"G1 Z{-level:.5f} F5" for level in levels
                                for _ in preview["paths"]])
        tampered = content.replace("G1 Z-0.02667 F5", "G1 Z-0.05333 F5")
        with self.assertRaisesRegex(ValueError, "te same tory XY"):
            check_cam_program(selected, parse_program("skipped.nc", tampered), {})
        xy = next(line for line in content.splitlines() if line.startswith("G1 X"))
        tampered = content.replace(xy, "G1 X0.25000 Y0.25000 F60", 1)
        with self.assertRaisesRegex(ValueError, "te same tory XY"):
            check_cam_program(selected, parse_program("changed.nc", tampered), {})

    def test_v_outline_is_a_separate_shallow_cut_at_its_profile_feed(self):
        source = archive()
        unmarked, plain, _ = generate(source, self.project, profile(), 3, self.directory)
        selected = {**profile(), "outline_feed": 33}
        selected["fingerprint"] = fingerprint(selected)
        report, marked, content = generate(source, self.project, selected, 3, self.directory)
        self.assertTrue(report["checks"]["passed"], report["checks"]["findings"])
        self.assertEqual(marked["paths"][:-1], plain["paths"])
        self.assertEqual(marked["paths"][-1][0], marked["paths"][-1][-1])
        self.assertAlmostEqual(marked["paths"][-1][0][0], .17, delta=.00002)
        self.assertIsNone(unmarked["vOutline"])
        self.assertEqual(report["vOutline"]["feedMmMin"], 33)
        self.assertEqual(report["vOutline"]["depthMm"], .08)
        commands = content.splitlines()
        self.assertEqual(sum(line.endswith("F33") for line in commands), 4)
        self.assertEqual(sum(line.startswith("G1 Z-0.08000") for line in commands),
                         len(marked["paths"]))
        self.assertEqual(report["checks"]["copperLossMm2"], 0)

        stepped = {**selected, "depth_passes": 3, "outline_power": 200, "outline_depth": .09}
        stepped["fingerprint"] = fingerprint(stepped)
        edge_report, _, edge_content = generate(source, self.project, stepped, 3, self.directory)
        self.assertEqual(edge_report["vOutline"]["depthMm"], .09)
        strips, edge = edge_content.split("; BARK_BEETLE_V_OUTLINE", 1)
        self.assertNotIn("F33", strips)
        self.assertIn("M3 S200", edge)
        self.assertEqual(edge.count("G1 Z-0.09000"), 1)

        near_edge = box(.19, 2, 2, 4).union(box(7, 2, 9, 4))
        with patch("monitor.cam_geometry.read_archive",
                   return_value=(near_edge, box(0, 0, 20, 20))):
            blocked, _, forbidden = generate(source, self.project, selected,
                3, self.directory, allow_pad_trim=True)
        self.assertIsNone(forbidden)
        self.assertTrue(any("Obrys frezem V narusza" in item["message"]
                            for item in blocked["checks"]["findings"]))

    def test_custom_passes_use_absolute_depth_and_per_pass_feed_and_spindle(self):
        from monitor.jobs import parse_program
        from monitor.profiles import check_cam_program, profile_settings

        selected = profile()
        strips = [{"depth": .05, "feed": 35, "power": 400},
                  {"depth": .1, "feed": 85, "power": 700},
                  {"depth": .1, "feed": 100, "power": 700, "stop_before": True}]
        outline = [{"depth": .04, "feed": 25, "power": 300},
                   {"depth": .09, "feed": 45, "power": 500}]
        selected.update(profile_settings({"name": selected["name"], **selected["conditions"],
                          "cut_passes": strips, "outline_passes": outline}))
        selected["fingerprint"] = fingerprint(selected)
        report, _, content = generate(archive(), self.project, selected, 3, self.directory)
        self.assertTrue(report["checks"]["passed"])
        self.assertEqual(report["depthLevelsMm"], [.05, .1, .1])
        self.assertEqual(report["millingMotion"]["stops"], 1)
        self.assertEqual(report["vOutline"]["passes"], outline)
        self.assertGreater(report["millingMotion"]["entries"], 2)
        self.assertGreater(report["millingMotion"]["fixedSeconds"], 8)
        before_outline, edge = content.split("; BARK_BEETLE_V_OUTLINE")
        self.assertIn("M3 S400", before_outline)
        self.assertIn("M3 S700", before_outline)
        self.assertIn("G1 Z-0.10000", before_outline)
        self.assertNotIn("G1 Z-0.15000", before_outline)
        self.assertIn("M3 S500", edge)
        self.assertIn("G1 Z-0.09000", edge)
        self.assertTrue(any(row.endswith("F45") for row in edge.splitlines()))
        with self.assertRaises(ValueError):
            check_cam_program(selected, parse_program("changed.nc", content.replace(" F35", " F85")), {})
        with self.assertRaises(ValueError):
            check_cam_program(selected, parse_program("changed.nc", content.replace("M3 S400", "M3 S700")), {})
        marked = "; BARK_BEETLE_PASS isolation 3 1"
        self.assertIn(marked, before_outline)
        self.assertIn("M3 S700", before_outline.split(marked)[1])
        with self.assertRaisesRegex(ValueError, "zatrzymania"):
            check_cam_program(selected, parse_program("changed.nc", content.replace(marked, "")), {})

    def test_outward_widening_preserves_first_pass_and_copper_in_tight_gaps(self):
        from monitor.cam_geometry import emitted_paths, read_archive
        from monitor.jobs import parse_program
        for gap in (.1, .4, .6, 2):
            with self.subTest(gap=gap):
                source = archive(gap)
                first, _, nc1 = generate(source, self.project, profile(), 3,
                    self.directory, allow_pad_trim=True)
                report, _, nc2 = generate(source, self.project, profile(), 3,
                    self.directory, allow_pad_trim=True, isolation_passes=2)
                self.assertTrue(report["checks"]["passed"], report["checks"])
                self.assertTrue(nc2.startswith(nc1.rsplit("M5\nM30", 1)[0]),
                                "first-pass commands must remain unchanged")
                copper, stock = read_archive(source, self.project, self.directory)
                copper, _, _ = transform_geometry(copper, stock, "B.Cu")
                sweep1 = emitted_paths(parse_program("one.nc", nc1)).buffer(
                    .17, quad_segs=32)
                sweep2 = emitted_paths(parse_program("two.nc", nc2)).buffer(
                    .17, quad_segs=32)
                self.assertLess(sweep1.difference(sweep2).area, .00001)
                self.assertLess(sweep2.intersection(
                    copper.difference(sweep1)).area, .0001)
                self.assertAlmostEqual(first["checks"]["copperLossMm2"],
                    report["checks"]["copperLossMm2"], delta=.0001)
                self.assertEqual(report["isolation"]["direction"], "outward")

    def test_second_pass_cannot_use_trim_consent_to_remove_more_copper(self):
        with patch("monitor.cam_geometry.outward_isolation_paths",
                   return_value=[[[16.5, 1.95], [17.5, 1.95]]]):
            report, _, content = generate(archive(.1), self.project, profile(),
                3, self.directory, allow_pad_trim=True, isolation_passes=2)
        self.assertIsNone(content)
        self.assertFalse(report["checks"]["passed"])
        self.assertGreater(report["checks"]["wideningCopperLossMm2"], .01)
        self.assertTrue(any("Dodatkowy przejazd" in f["message"]
                            for f in report["checks"]["findings"]))

    def test_outward_lane_respects_copper_holes_and_rotated_boundaries(self):
        from monitor.cam_geometry import outward_isolation_paths, emitted_paths
        from shapely import affinity
        copper = box(2, 2, 12, 12).difference(box(5, 5, 9, 9))
        copper = affinity.rotate(copper, 31, origin=(7, 7))
        _, program = emit_program(outward_isolation_paths(copper, .34, .085),
                                  profile(), 3)
        swept = emitted_paths(program).buffer(.17, quad_segs=32)
        self.assertLess(swept.intersection(copper).area, .0001)

    def test_isolation_settings_are_bounded_and_keep_legacy_defaults(self):
        from monitor.isolation import isolation_settings
        for value in (None, True, False, 0, 3, 2.0, "2", []):
            with self.subTest(value=value), self.assertRaises(ValueError):
                isolation_settings({"isolationPasses": value})
        for passes, overlap in ((1, 75), (2, 0), (2, 100), (2, "75"), (2, None)):
            with self.subTest(passes=passes, overlap=overlap), self.assertRaises(ValueError):
                isolation_settings({"isolationPasses": passes, "isolationOverlapPercent": overlap})
        self.assertEqual(isolation_settings({}),
                         {"isolationPasses": 1, "isolationOverlapPercent": 0})
        self.assertEqual(isolation_settings({"isolationPasses": 2})["isolationOverlapPercent"], 50)

    def test_wide_gaps_keep_original_paths_without_a_trim_consent(self):
        regular, old_preview, old = generate(archive(), self.project,
            profile(), 3, self.directory)
        candidate, preview, content = generate(archive(), self.project,
            profile(), 3, self.directory, allow_pad_trim=True)
        self.assertEqual(content, old)
        self.assertIsNone(candidate["padTrimReview"])
        self.assertEqual(preview["removedCopper"], [])

    def test_route_shortens_lifts_without_changing_cuts_or_lane_boundaries(self):
        from monitor.cam_geometry import order_isolation_paths
        from copy import deepcopy
        loops = [[[0, y], [1, y], [1, y + 1], [0, y]] for y in (0, 25, 2, 20, 7, 30)]
        loops.insert(3, [[1, 15], [2, 16], [3, 17]])
        original = deepcopy(loops)
        route = order_isolation_paths(loops)
        self.assertEqual(loops, original)
        self.assertCountEqual(route, original)
        self.assertEqual(route[0], loops[0])
        self.assertEqual(route[-1], loops[-1])
        self.assertEqual(route, order_isolation_paths(loops))
        for cost in (math.dist, lambda p, q: abs(p[1]-q[1])):
            def length(seq):
                return sum(cost(a[-1], b[0]) for a, b in zip(seq, seq[1:]))
            self.assertLess(length(route), length(loops))
        self.assertEqual(order_isolation_paths([]), [])
        self.assertCountEqual(order_isolation_paths(loops * 20), loops * 20)

    def test_isolation_travel_can_shorten_a_lift_across_a_block_boundary(self):
        from monitor.cam_geometry import order_isolation_paths
        # Both adjacent blocks are individually sorted. Their fixed end
        # points would send the tool back from row 149 to row 127.
        rows = [*range(127), 149, *range(127, 149), 150]
        paths = [[(0, y), (1, y)] for y in rows]
        route = order_isolation_paths(paths)
        self.assertEqual(route, [[(0, y), (1, y)] for y in range(151)])
        self.assertEqual([p[0][1] for p in paths], rows)

    def test_legacy_overlap_has_no_effect_on_either_lane(self):
        primary = None
        for lanes in (1, 2):
            for distance in (None, 0, .2, .33):
                tool = profile()
                if distance is not None:
                    tool["finishing_overlap_mm"] = distance
                    tool["fingerprint"] = fingerprint(tool)
                report, preview, nc = generate(archive(), self.project, tool, 3,
                    self.directory, isolation_passes=lanes)
                self.assertIsNotNone(nc, report["checks"])
                self.assertNotIn("finishingOverlapMm", report["isolation"])
                self.assertEqual(len(preview["paths"]), lanes * 2)
                if distance is None:
                    base = preview["paths"]
                    if lanes == 1:
                        primary = base
                self.assertEqual(preview["paths"], base)
                self.assertEqual(preview["paths"][:2], primary)
                for path in preview["paths"]:
                    self.assertEqual(path[0], path[-1])

    def test_trim_merges_nearly_coincident_edges_into_one_continuous_cut(self):
        from monitor.cam_geometry import emitted_paths, merge_trim_boundaries
        from shapely.geometry import LineString

        # Opposite owners can produce the same clipped edge with a small
        # overlay error. Both occurrences previously needed a separate plunge.
        edges = [LineString([(1, 2), (2.01, 2)]),
                 LineString([(3, 2), (1.99, 2.00001)])]
        paths = merge_trim_boundaries(edges)
        self.assertEqual(len(paths), 1)
        _, program = emit_program(paths, profile(), 3)
        self.assertEqual(sum(row["code"].startswith("G1Z")
                             for row in program["lines"]), 1)
        self.assertTrue(emitted_paths(program).equals(LineString([(1, 2), (3, 2)])))

    def test_trim_routes_branching_paths_with_minimum_entries_without_retracing(self):
        from collections import Counter
        from monitor.cam_geometry import continuous_trim_paths

        paths = [
            [[1, 3], [2, 3], [3, 3]], [[3, 3], [3, 4]],
            [[3, 3], [5, 3]], [[3, 3], [3, 2]],
            [[5, 3], [6, 2], [6, 4], [5, 3]],
            [[7, 7], [8, 7], [7, 8], [7, 7]],
        ]

        def segments(routes):
            return Counter(tuple(sorted((tuple(a), tuple(b))))
                           for route in routes for a, b in zip(route, route[1:]))

        routes = continuous_trim_paths(paths)
        # Four odd vertices need two trails, plus the disconnected ring.
        self.assertEqual(len(routes), 3)
        self.assertEqual(segments(routes), segments(paths))
        self.assertEqual(routes[0][:4], [[1, 3], [2, 3], [3, 3], [5, 3]])
        self.assertEqual(routes[-1], paths[-1])
        _, program = emit_program(routes, profile(), 3)
        self.assertEqual(sum(row["code"].startswith("G1Z")
                             for row in program["lines"]), 3)

    def test_trim_candidate_heals_internal_cell_seams_before_offsetting(self):
        from monitor.cam_geometry import trimmed_contour_paths, emitted_paths
        from shapely import affinity
        # This ordinary wide gap reproduced internal pad slits when some
        # other part of a PCB selected the global pad-trimming fallback.
        copper = box(2, 2, 4, 4).union(box(4.8, 2, 6.8, 4))
        for angle in (0, 17, 45, 89):
            with self.subTest(angle=angle):
                shape = affinity.rotate(copper, angle, origin=(4, 3))
                paths = trimmed_contour_paths(shape, .34)
                _, program = emit_program(paths, profile(), 3)
                centre = emitted_paths(program)
                self.assertLess(centre.intersection(
                    shape.buffer(-.001)).length, .001)
                self.assertLess(centre.buffer(.17, quad_segs=32).intersection(
                    shape).area, .0001)
                checks = verify_sweep(shape, box(-10, -10, 20, 20),
                                      program, .34, allow_loss=True)
                self.assertTrue(checks["passed"], checks)

    def test_trim_permission_does_not_allow_a_spur_into_a_wide_pad(self):
        copper = box(2, 2, 4, 4).union(box(7, 2, 9, 4))
        paths = contour_paths(copper, .34)
        paths.append([[1.8, 3], [2.3, 3]])
        _, program = emit_program(paths, profile(), 3)
        checks = verify_sweep(copper, box(0, 0, 20, 20), program, .34,
                              allow_loss=True)
        self.assertFalse(checks["passed"])
        self.assertTrue(any("Środek przejazdu" in item["message"]
                            for item in checks["findings"]))

    def test_trim_keeps_nested_pad_territories_and_is_deterministic(self):
        from monitor.cam_geometry import trimmed_contour_paths, emitted_paths
        from shapely.geometry import Point
        frame = box(1, 1, 15, 15).difference(box(4, 4, 12, 12))
        copper = frame.union(box(5, 5, 7, 7)).union(box(7.1, 5, 9.1, 7))
        paths = trimmed_contour_paths(copper, .34)
        self.assertEqual(paths, trimmed_contour_paths(copper, .34))
        _, program = emit_program(paths, profile(), 3)
        centre = emitted_paths(program)
        self.assertLess(centre.distance(Point(7.05, 6)), .003)
        checks = verify_sweep(copper, box(0, 0, 16, 16), program, .34,
                              allow_loss=True)
        self.assertTrue(checks["passed"], checks)
        self.assertEqual(checks["protectedIslands"], 3)
        self.assertGreater(checks["copperLossMm2"], .01)

    def test_trim_permission_still_rejects_severed_or_erased_conductors(self):
        from monitor.cam_geometry import verify_sweep
        copper = box(2, 2, 4, 4).union(box(7, 2, 9, 4))
        paths = contour_paths(copper, .34)
        for extra in ([[[1, 3], [5, 3]]],
                      [[[1, 2+i*.1], [5, 2+i*.1]] for i in range(21)]):
            with self.subTest(paths=len(extra)):
                _, program = emit_program(paths+extra, profile(), 3)
                checks = verify_sweep(copper, box(0, 0, 20, 20), program, .34,
                                      allow_loss=True)
                self.assertFalse(checks["passed"])
                self.assertTrue(checks["findings"])

    def test_common_origin_mirror_is_not_individual_centering(self):
        copper, stock, transform = transform_geometry(
            box(12, -18, 14, -16), box(10, -20, 30, 0), "B.Cu")
        self.assertEqual(copper.bounds, (16, 2, 18, 4))
        self.assertEqual(stock.bounds, (0, 0, 20, 20))
        self.assertEqual(transform["matrix"], [-1, 0, 0, 1, 30, 20])

    def test_clear_polarity_survives_readback(self):
        outer = gerber([[(1, 1), (9, 1), (9, 9), (1, 9), (1, 1)]])
        inner = gerber([[(3, 3), (7, 3), (7, 7), (3, 7), (3, 3)]])
        data = outer.replace(b"M02*", b"%LPC*%\n" + inner.split(
            b"G01*\n", 1)[1])
        filename = self.directory / "polarity.gbr"
        filename.write_bytes(data)
        copper = read_copper(filename)
        self.assertAlmostEqual(copper.area, 48)
        self.assertEqual(len(copper.interiors), 1)

    def test_source_binding_and_archive_paths_fail_closed(self):
        project = {**self.project, "boardHash": "b" * 64}
        with self.assertRaisesRegex(ValueError, "PCB"):
            generate(archive(), project, profile(), 3, self.directory)
        output = io.BytesIO(archive())
        with zipfile.ZipFile(output, "a") as result:
            result.writestr("../escape", "no")
        with self.assertRaisesRegex(ValueError, "ścieżka"):
            generate(output.getvalue(), self.project, profile(), 3,
                     self.directory)


class CollectionTests(unittest.TestCase):
    """Persistence and stale-result checks without a running subprocess."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.library = PackageLibrary(root / "library")
        self.source = self.library.import_package(package(archive()))["package"]
        self.cam = CamCollection(root / "cam", self.library)
        self.payload = {"packageId": self.source["id"], "name": "cad.zip",
                        "clearanceMm": 3, "confirmedDatum": True,
                        "profileFingerprint": profile()["fingerprint"]}

    def test_inputs_captured_and_single_worker(self):
        with patch("monitor.cam.threading.Thread") as worker:
            item = self.cam.start(self.payload, profile())
            worker.return_value.start.assert_called_once()
            self.assertEqual(self.library.list(), [self.source])
            self.assertEqual(item["profile"], profile())
            with self.assertRaises(RuntimeError):
                self.cam.start(self.payload, profile())

    def test_two_pass_overlap_is_frozen_in_worker_request(self):
        with patch("monitor.cam.threading.Thread"):
            item = self.cam.start({**self.payload, "isolationPasses": 2,
                                   "isolationOverlapPercent": 75}, profile())
        self.assertEqual(item["isolationPasses"], 2)
        request = json.loads((self.cam.directory(item["id"]) /
                              "request.json").read_text())
        self.assertEqual(request["isolationPasses"], 2)
        self.assertEqual(request["isolationOverlapPercent"], 75)

    def test_profile_and_datum_confirmation_required(self):
        for field, value in (("profileFingerprint", "wrong"),
                             ("confirmedDatum", False),
                             ("clearanceMm", float("nan"))):
            with self.assertRaises(ValueError):
                self.cam.start({**self.payload, field: value}, profile())
        self.assertEqual(self.cam.list(profile()), [])

    def test_restart_marks_interrupted_and_retains_source(self):
        with patch("monitor.cam.threading.Thread"):
            item = self.cam.start(self.payload, profile())
        with patch("monitor.cam.CamCollection._stop_unit") as stop:
            restored = CamCollection(self.cam.root, self.library)
        stop.assert_called_once_with(item["unit"])
        self.assertEqual(restored.get(item["id"])["state"], "interrupted")
        self.assertEqual(self.library.list(), [self.source])

    def test_stale_and_blocked_results_cannot_load(self):
        with patch("monitor.cam.threading.Thread"):
            item = self.cam.start(self.payload, profile())
        item.update(state="failed")
        write_json(self.cam.directory(item["id"]) / "manifest.json", item)
        changed = copy.deepcopy(profile())
        changed["fingerprint"] = "b" * 64
        self.assertTrue(self.cam.list(changed)[0]["stale"])
        with self.assertRaises(ValueError):
            self.cam.program(item["id"], profile())

    def test_finalized_metadata_without_integrity_is_rejected(self):
        with patch("monitor.cam.threading.Thread"):
            item = self.cam.start(self.payload, profile())
        item["state"] = "ready"
        write_json(self.cam.directory(item["id"]) / "manifest.json", item)
        with self.assertRaisesRegex(ValueError, "integralności"):
            self.cam.get(item["id"])

    def test_http_permissions_idle_gate_and_explicit_load(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.cam = Mock()
        server.control_token = "operator-fixture"
        server.cnc = Mock()
        server.cam.lock = threading.RLock()
        server.cnc.lock = threading.RLock()
        server.cnc.status.return_value = {
            "connected": False, "job": {"state": "empty"},
            "calibration_profiles": {"selected": profile()}}
        server.cam.start.return_value = {"id": "c" * 64, "state": "running"}
        server.cam.get.return_value = {}
        server.cam.program.return_value = {"name": "isolation.nc",
                                           "content": "fixture"}
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"

        def request(route, operator=True, origin=base):
            headers = {"Content-Type": "application/json", "Origin": origin,
                       "Authorization": "Bearer " + "k" * 40}
            if operator:
                headers["X-PiloMill-Token"] = server.control_token
            data = json.dumps(self.payload).encode()
            try:
                with urlopen(Request(base + route, data, headers)) as response:
                    return response.status
            except HTTPError as error:
                error.close()
                return error.code

        self.assertEqual(request("/api/cam/prepare", False), 403)
        self.assertEqual(request("/api/cam/prepare", origin="http://other"),
                         400)
        server.cam.start.assert_not_called()
        self.assertEqual(request("/api/cam/prepare"), 202)
        server.cnc.action.assert_not_called()
        server.cnc.status.return_value["connected"] = True
        self.assertEqual(request("/api/cam/prepare"), 409)
        self.assertEqual(request("/api/cam/select"), 200)
        server.cnc.action.assert_called_once_with("job_load", {
            "name": "isolation.nc", "content": "fixture"})


if __name__ == "__main__":
    unittest.main()

# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
