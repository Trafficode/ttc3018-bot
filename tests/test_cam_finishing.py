"""Dry CAM and sender interlocks. No device, service or persistent project access."""

import unittest
from types import SimpleNamespace

from monitor.isolation import CLEANUP_DEFAULTS, cleanup_profile, cleanup_settings, isolation_settings
from monitor.pcb_projects import check_cleanup_map, PcbProjects
from monitor.project_cycle import ProjectCycle
from test_cam import profile

try:
    from shapely.geometry import LineString, box
    from monitor.cam_finishing import extend_grooves, cleanup_paths
    from monitor.cam_geometry import emit_program
except ImportError:
    LineString = None


@unittest.skipUnless(LineString, "CAM dependencies")
class FinishingGeometry(unittest.TestCase):
    def test_closed_and_tee_share_real_grooves(self):
        tracks = [[(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)],
                  [(.5, -1), (.5, 0)], [(4, 4), (5, 4)]]
        paths, count = extend_grooves(tracks, .2)
        self.assertEqual(count, 2)
        self.assertAlmostEqual(LineString(paths[0]).length, 4.2)
        self.assertAlmostEqual(LineString(paths[1]).length, 1.2)
        self.assertEqual(paths[1][0], tracks[1][0])
        self.assertEqual(paths[1][-1][1], 0)
        self.assertEqual(paths[2], tracks[2])
        self.assertEqual(extend_grooves(tracks, 0), (tracks, 0))

    def test_width_or_area_skip_thermal_and_border_and_oversize_cutter(self):
        stock = box(0, 0, 20, 20)
        strip = box(2, 2, 15, 2.1)
        island = box(5, 5, 5.4, 5.4)
        protected = box(10, 5, 14, 5.1)
        large = box(10, 10, 12, 12)
        grooves = stock.difference(strip.union(island).union(protected).union(large).union(box(0, 0, .1, 3)))
        for width, area, expected in ((.15, .25, 2), (0, .25, 1), (.15, 0, 1)):
            paths, selected, eligible = cleanup_paths(stock, protected, grooves, .3,
                {**CLEANUP_DEFAULTS, "maxWidthMm": width, "maxAreaMm2": area})
            self.assertEqual((len(selected), eligible), (expected, expected))
            self.assertTrue(all(not LineString(p).buffer(.15).intersects(protected) for p in paths))
        tight = strip.buffer(.02).difference(strip)
        self.assertEqual(cleanup_paths(stock, protected, tight, .3, CLEANUP_DEFAULTS), ([], [], 0))
        strips = {**CLEANUP_DEFAULTS, "maxWidthMm": .15}
        self.assertEqual(cleanup_paths(stock, protected, tight, .3, strips), ([], [], 1))

    def test_separate_feeds_passes_and_depth_with_original_calibration(self):
        active = profile()
        recipe = cleanup_profile(active, {**CLEANUP_DEFAULTS, "passes": 4,
                                          "depthMm": .07, "feed": 39, "plunge": 12})
        code, parsed = emit_program([[(1, 1), (2, 1)]], recipe, 3)
        self.assertEqual(len(parsed["pass_starts"]), 4)
        self.assertEqual(code.count("Z-0.07000 F12"), 4)
        self.assertEqual(code.count("Y1.00000 F39"), 4)
        self.assertEqual(active["conditions"]["feed"], 60)
        with self.assertRaises(ValueError):
            cleanup_profile(active, CLEANUP_DEFAULTS)


class CleanupGuards(unittest.TestCase):
    def test_limits(self):
        for key, bad in (("depthMm", -.05), ("maxAreaMm2", True), ("maxWidthMm", float("nan")),
                         ("passes", 5), ("passes", 1.5), ("feed", 0), ("plunge", 101)):
            with self.assertRaises(ValueError):
                cleanup_settings({**CLEANUP_DEFAULTS, key: bad})
        for bad in (-1, 2, True, float("inf")):
            with self.assertRaises(ValueError):
                isolation_settings({"overcutMm": bad})
        self.assertEqual(PcbProjects.empty_workspace()["overcutMm"], 0)

    def test_only_the_completed_isolation_job_can_supply_a_live_map(self):
        item = {"report": {"boundsMm": {"X": [2, 8], "Y": [2, 8]}}}
        status = {"job": {"id": "j", "state": "completed", "pcb_flow": {"id": "i",
                  "kind": "isolation", "datumId": "d", "projectSetupId": "p"}},
                  "project_datum": {"id": "d", "setupId": "p"},
                  "surface_map": {"id": "m", "job_id": "j", "valid": True,
                                  "completed": 9, "total": 9, "area": {"X": [0, 9], "Y": [0, 9]}}}
        check_cleanup_map(status, item, "i", "m")
        for key, bad in (("id", "old"), ("job_id", "x"), ("valid", False), ("completed", 8),
                         ("mechanical", True), ("area", {"X": [3, 10], "Y": [0, 9]})):
            with self.assertRaises(ValueError):
                check_cleanup_map({**status, "surface_map": {**status["surface_map"], key: bad}}, item, "i", "m")
        with self.assertRaises(ValueError):
            check_cleanup_map(status, item, "other", "m")

    def test_map_rechecked_after_lowering_and_before_compensation(self):
        cycle = ProjectCycle()
        cycle.reserve("p", "cleanup", "d", [0, 0, 2])
        surface = SimpleNamespace(valid=False, job_id="new", state="completed", map_id="m")
        cnc = SimpleNamespace(surface=surface, jobs=SimpleNamespace(job_id="new"), project_datum={"id": "d"})
        with self.assertRaises(ValueError):
            cycle.start_probe(cnc, {"reuseMapId": "m"}, None)
        surface.valid = True
        cycle.start_probe(cnc, {"reuseMapId": "m"}, None)
        self.assertEqual(cycle.record["reusedMapId"], "m")
        self.assertEqual(cycle.record["jobId"], "new")
