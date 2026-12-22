"""Shared projection and authorization checks, no device access."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from project_fixture import project_archive, zip_files
from test_cam import GEOMETRY, gerber, package, profile


def enclosed(*, consent=True, group=False, tamper=False, keep=False, net="VCC",
             split=False):
    # Four electrically separate rails enclose unused stock. Only the left
    # rail has a zone witness. The same rail borders exposed edge stock.
    rects = [(4, 4, 6, 16), (6.45, 4, 13.55, 6),
             (6.45, 14, 13.55, 16), (14, 4, 16, 16)]
    if split:
        # A 0.75 mm passage keeps the unused stock connected. Clearance
        # from this signal and a pad on the left rail splits the safe area.
        rects.append((6.75, 9.5, 13.55, 10.5))
    image = gerber([[(a, b), (a, d), (c, d), (c, b), (a, b)] for a, b, c, d in rects])
    if split:
        image = image.replace(b"M02*", b"%ADD10R,0.4X1.0*%\nD10*\nX5800000Y10000000D03*\nM02*")
    with zipfile.ZipFile(io.BytesIO(project_archive(holes=[]))) as archive:
        files = {f: archive.read(f) for f in archive.namelist()}
    manifest = json.loads(files["machining-project.json"])
    stages = manifest["stages"]
    files[stages["isolation"]["file"]] = image
    digest = hashlib.sha256(image).hexdigest()
    stages["isolation"]["sha256"] = digest
    tht = json.loads(files["tht-holes.json"])
    tht["excluded"] = {"mechanical": 0}
    files["tht-holes.json"] = json.dumps(tht).encode()
    stages["drilling"]["sha256"] = hashlib.sha256(files["tht-holes.json"]).hexdigest()
    files["machining-project.json"] = json.dumps(manifest)
    plan = json.loads(files["copper-plan.json"])
    plan["settings"].update(clearanceMm=.4, keepIslands=keep, clearanceGroups=[{}] if group else [])
    plan["isolationPolicy"] = {"version": 1, "simplifyMm": .004, "groundNet": None,
                               "mergePours": consent}
    files["copper-plan.json"] = json.dumps(plan)
    files["copper-readback.json"] = json.dumps({"findings": [], "pours": [{
        "net": net, "pointMm": [5, 5], "areaMm2": 24, "gerberSha256": "0"*64 if tamper else digest}]})
    return zip_files(files)


@unittest.skipUnless(GEOMETRY, "Install requirements-cam.txt for geometry")
class StockTests(unittest.TestCase):
    def test_both_halves_of_one_island_attach_after_pad_clearance_splits_it(self):
        from monitor.cam_geometry import emitted_paths, generate
        from monitor.jobs import parse_program
        from shapely import Point, box
        data = enclosed(split=True)
        with tempfile.TemporaryDirectory() as work:
            for lanes in (1, 2):
                report, view, code = generate(
                    data, package(data)["project"], profile(), 3, Path(work),
                    allow_pad_trim=True, isolation_passes=lanes)
                self.assertIsNotNone(code, report["checks"])
                self.assertEqual(report["checks"]["copperLossMm2"], 0)
                self.assertEqual(report["optimization"]["mergedOtherPours"], 1)
                sweep = emitted_paths(parse_program("isolation.nc", code)).buffer(
                    report["diameterMm"]/2, quad_segs=32)
                remaining = box(*view["bounds"]).difference(sweep)
                owner = next(p for p in remaining.geoms if p.contains(Point(15, 5)))
                self.assertTrue(owner.contains(Point(10, 8)))
                self.assertTrue(owner.contains(Point(10, 12)))
                self.assertFalse(owner.contains(Point(10, 10)))
                self.assertFalse(owner.contains(Point(5, 10)))

    def test_only_verified_internal_pour_grows(self):
        from monitor.cam_geometry import emitted_paths, generate
        from monitor.jobs import parse_program
        from shapely import Point, box
        with tempfile.TemporaryDirectory() as work:
            for opts in ({}, {"consent": False}, {"group": True}, {"keep": True},
                         {"tamper": True}, {"net": ""}):
                with self.subTest(options=opts):
                    data = enclosed(**opts)
                    report, view, code = generate(data, package(data)["project"], profile(),
                                                 3, Path(work), allow_pad_trim=True)
                    self.assertTrue(report["checks"]["passed"])
                    self.assertEqual(report["optimization"]["mergedOtherPours"], int(not opts))
                    self.assertFalse(report["optimization"]["groundToEdge"])
                    sweep = emitted_paths(parse_program("isolation.nc", code)).buffer(.17, quad_segs=32)
                    area = next(p for p in box(*view["bounds"]).difference(sweep).geoms
                                if p.contains(Point(15, 5)))  # mirrored B.Cu
                    self.assertEqual(area.contains(Point(10, 10)), not opts)
                    self.assertFalse(area.intersects(box(*view["bounds"]).boundary))
                    self.assertFalse(area.contains(Point(5, 5)))

    def test_small_ground_reaches_edge_without_connecting_mounts_or_rails(self):
        from monitor.cam_geometry import emitted_paths, generate
        from monitor.jobs import parse_program
        from shapely import Point, box
        with zipfile.ZipFile(io.BytesIO(enclosed())) as archive:
            files = {f: archive.read(f) for f in archive.namelist()}
        manifest = json.loads(files["machining-project.json"])
        manifest["schemaVersion"] = 2
        mounts = json.dumps({"schemaVersion": 1, "sourceHash": "a"*64,
            "coordinateSpace": "gerber-mm",
            "holes": [{"id": "m1", "x": 17, "y": 17, "size": [2, 2]}]}).encode()
        files["mounting-holes.json"] = mounts
        manifest["stages"]["outline"]["mounting"] = {
            "file": "mounting-holes.json", "sha256": hashlib.sha256(mounts).hexdigest()}
        files["machining-project.json"] = json.dumps(manifest)
        plan = json.loads(files["copper-plan.json"])
        plan["isolationPolicy"]["groundNet"] = "GND"
        files["copper-plan.json"] = json.dumps(plan)
        report = json.loads(files["copper-readback.json"])
        report["groundPour"] = dict(report["pours"].pop(), net="GND")
        files["copper-readback.json"] = json.dumps(report)
        data = zip_files(files)
        with tempfile.TemporaryDirectory() as work:
            for lanes in (1, 2):
                info, view, code = generate(data, package(data)["project"], profile(),
                    3, Path(work), allow_pad_trim=True, isolation_passes=lanes)
                self.assertTrue(info["optimization"]["groundToEdge"])
                self.assertEqual(info["checks"]["copperLossMm2"], 0)
                stock = box(*view["bounds"])
                sweep = emitted_paths(parse_program("isolation.nc", code)).buffer(.17, quad_segs=32)
                ground = next(p for p in stock.difference(sweep).geoms if p.covers(stock.boundary))
                self.assertTrue(ground.contains(Point(15, 5)))
                self.assertFalse(ground.contains(Point(5, 5)))
                self.assertGreater(ground.distance(Point(3, 17)), 1.4)

    def test_preview_uses_worker_geometry_and_never_exports_nc(self):
        from monitor.cam_geometry import generate
        from monitor.copper_preview import render
        data = enclosed()
        with tempfile.TemporaryDirectory() as work:
            for lanes, overlap in ((1, 0), (2, 50), (2, 75)):
                report, _, code = generate(data, package(data)["project"], profile(),
                    3, Path(work), allow_pad_trim=True, isolation_passes=lanes,
                    isolation_overlap_percent=overlap, overcut_mm=.2)
                self.assertIsNotNone(code)
                svg, details = render(data, report["diameterMm"], lanes, overlap, .2)
                self.assertTrue(svg.startswith("<svg"))
                self.assertNotIn("G21", svg)
                for key in ("mergedIslands", "mergedOtherPours", "groundToEdge"):
                    self.assertEqual(details[key], report["optimization"][key])
                for key in ("nominalWidthMm", "additionalContours", "stepOverMm"):
                    self.assertEqual(details[key], report["isolation"][key])
        for invalid in [(0, 1, 0, 0), (.3, 1, 50, 0), (.3, 2, 0, .2), (.3, 2, 75, 2)]:
            with self.assertRaises(ValueError):
                render(data, *invalid)
