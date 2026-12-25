"""Exercise mirrored pad gaps against actual archive, preview and NC paths."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from project_fixture import project_archive, zip_files
from test_cam import GEOMETRY, package, profile


def fixture(*, guard=None, tamper=False, keep=False):
    with zipfile.ZipFile(io.BytesIO(project_archive(holes=[]))) as archive:
        files = {f: archive.read(f) for f in archive.namelist()}
    plan = json.loads(files["copper-plan.json"])
    plan["settings"].update(keepIslands=keep, clearanceMm=.34, clearanceGroups=[])
    plan["isolationPolicy"] = {"version": 1, "mergePours": True, "simplifyMm": 0}
    files["copper-plan.json"] = json.dumps(plan)
    manifest = json.loads(files["machining-project.json"])
    stages = manifest["stages"]
    tht = json.loads(files["tht-holes.json"])
    tht["excluded"] = {"mechanical": 0}
    files["tht-holes.json"] = json.dumps(tht).encode()
    stages["drilling"]["sha256"] = hashlib.sha256(files["tht-holes.json"]).hexdigest()
    files["machining-project.json"] = json.dumps(manifest)
    digest = hashlib.sha256(files[stages["isolation"]["file"]]).hexdigest()
    files["copper-readback.json"] = json.dumps({
        "findings": [], "autoIsolation": {"version": 1,
        "gerberSha256": "0"*64 if tamper else digest, "windows": [["R1", 0, 4, 2, 6, 4]],
        "protected": [] if not guard else [[guard]]}})
    return zip_files(files)


@unittest.skipUnless(GEOMETRY, "Install the shared CAM dependencies")
class PadIsolationTests(unittest.TestCase):
    def plan(self, data, lanes=1):
        from monitor.cam_geometry import generate
        with tempfile.TemporaryDirectory() as work:
            return generate(data, package(data)["project"], profile(), 3, Path(work),
                            allow_pad_trim=True, isolation_passes=lanes)

    def test_preview_and_production_share_local_pocket(self):
        from monitor.copper_preview import render
        data = fixture(guard=[[1, 1], [1, 2], [2, 2], [2, 1]])
        for lanes in (1, 2):
            report, view, code = self.plan(data, lanes)
            self.assertTrue(code, report["checks"])
            self.assertEqual(report["autoIsolation"]["affected"], ["R1"])
            self.assertEqual(report["autoIsolation"]["pockets"], 1)
            self.assertEqual(report["autoIsolation"]["unresolved"], [])
            self.assertEqual(report["checks"]["copperLossMm2"], 0)
            _, preview = render(data, .34, lanes, 50 if lanes == 2 else 0, 0)
            self.assertEqual(preview["autoIsolation"], report["autoIsolation"])
            self.assertEqual(preview["entries"], report["millingMotion"]["entries"])

    def test_blocked_gap_stops_nc_and_names_component(self):
        report, _, code = self.plan(fixture(guard=[[4, 2], [4, 4], [6, 4], [6, 2]]))
        self.assertIsNone(code)
        self.assertIn("R1", report["checks"]["findings"][0]["message"])

    def test_stale_witness_and_explicit_retention(self):
        with self.assertRaisesRegex(ValueError, "Gerbera"):
            self.plan(fixture(tamper=True))
        self.assertIsNone(self.plan(fixture(keep=True))[0]["autoIsolation"])

    def test_strip_cannot_repurpose_remote_stock_or_interrupted_track(self):
        from shapely import box, LineString
        from monitor.pad_isolation import _strip
        gap = box(0, 0, 1.74, 1.66)
        region = box(.62, -1, 1.12, 3)
        track = LineString([(.87, -1), (.87, 3)])
        piece = box(.248, 0, .372, 1.66)
        self.assertIsNotNone(_strip(0, gap, piece, [(track, .25)], [region], .24))
        self.assertIsNone(_strip(0, gap, piece.buffer(.2), [(track, .25)], [region], .24))
        short = LineString([(.87, .1), (.87, 3)])
        self.assertIsNone(_strip(0, gap, piece, [(short, .25)], [region], .24))
        self.assertIsNone(_strip(0, gap, piece, [(track, .25)], [], .24))

    def test_rounding_stays_outside_pad_in_all_quadrants(self):
        from shapely import LineString, Point
        from monitor.pad_isolation import _fitted_corner
        for r in (.05, .1, .12, .17, .3):
            for sx in (-1, 1):
                for sy in (-1, 1):
                    route = LineString(list(_fitted_corner(1, 2, sx, sy, r)))
                    self.assertTrue(route.is_simple)
                    self.assertGreaterEqual(route.distance(Point(1, 2)), r - 1e-9)

    def test_surviving_count_alone_does_not_prove_ownership(self):
        from shapely import box, union_all
        from monitor.pad_isolation import classify, OwnershipError
        copper = union_all([box(1, 1, 2, 4), box(4, 1, 5, 4)])
        stock = box(0, 0, 6, 6)
        with self.assertRaises(OwnershipError):
            classify(copper, stock, box(0, 4.5, 6, 5))
        with self.assertRaises(OwnershipError):
            classify(copper, stock, box(1.4, 0, 1.6, 6))
