# ---------------------------------------------------------------------------
# test_fitted_isolation.py
# 2026-12-23
# - Check dense tool-width channels, orientation and copper protection.
# ---------------------------------------------------------------------------
"""Offline contour regression fixtures, without controller access."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test_cam import GEOMETRY, archive, package, profile


@unittest.skipUnless(GEOMETRY, "Install the CAM dependencies")
class FittedTests(unittest.TestCase):
    def test_only_covered_fragments_are_pruned(self):
        from monitor.fitted_isolation import _drop_covered
        from shapely import box

        copper = box(0, 0, 8, 1)
        edge = [(1, 1.12), (7, 1.12)]
        duplicate = [(2, 1.12), (2.1, 1.12)]
        extension = [(7, 1.12), (7.12, 1.12)]
        paths = _drop_covered([edge, duplicate, extension], copper, .12)
        self.assertEqual(paths, [edge, extension])

    def test_covered_cuts_cannot_remove_each_other(self):
        from monitor.fitted_isolation import _drop_covered
        from shapely import box

        edge = [(2, 1.12), (2.1, 1.12)]
        paths = _drop_covered([edge, edge], box(0, 0, 8, 1), .12)
        self.assertEqual(paths, [edge])

    def test_unpruned_trial_remains_available(self):
        from monitor import fitted_isolation as fitted
        from shapely import box

        edge = [(2, 1.12), (2.1, 1.12)]
        with patch.object(fitted, "fitted_contours", return_value=[edge, edge]):
            trials = list(fitted.fitted_trials(
                box(0, 0, 8, 1), box(-1, -1, 10, 4), .24
            ))
        self.assertEqual(trials, [[edge], [edge, edge]])

    def test_long_rail_bank_uses_one_lane_per_gap(self):
        from monitor import cam_geometry as cam
        from monitor.fitted_isolation import fitted_contours
        from shapely import LineString, box, union_all

        stock = box(0, 0, 104, 20)
        for gap in (.24, .2405):
            with self.subTest(gap=gap):
                rows = [2 + i * (.5 + gap) for i in range(12)]
                copper = union_all([box(2, y, 102, y + .5) for y in rows])
                self.assertTrue(cam.dense_contours(copper))
                paths = fitted_contours(copper, stock, .24)
                _, program = cam._motion(paths, profile(), 3)
                centre = cam.emitted_paths(program)
                check, swept = cam._measure_sweep(
                    copper, stock, program, .24, allow_loss=True
                )
                self.assertTrue(check["passed"], check["findings"])
                self.assertEqual(check["protectedIslands"], len(rows))
                self.assertLess(swept.intersection(copper).area, .0001)
                # Cross each facing gap away from the rounded entrances.
                for y in rows[:-1]:
                    probe = LineString([(50, y + .5), (50, y + .5 + gap)])
                    self.assertEqual(probe.intersection(centre).geom_type,
                                     "Point")
                    self.assertFalse(probe.intersection(centre).is_empty)

    def test_large_board_fallback_runs_on_real_gerber(self):
        from monitor import cam_geometry as cam

        # A curved gap closed by the nominal offset margin, without
        # straight walls for common_separators to match.
        from test_cam import gerber
        from shapely import Point
        import io
        import zipfile

        copper = [Point(x, 6).buffer(1, quad_segs=32) for x in (4, 6.2405)]
        fixture = archive()
        dest = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(fixture)) as src:
            with zipfile.ZipFile(dest, "w") as out:
                for name in src.namelist():
                    content = src.read(name)
                    if name.endswith(".gbl"):
                        content = gerber([p.exterior.coords for p in copper])
                    out.writestr(name, content)
        data = dest.getvalue()
        with TemporaryDirectory() as root, patch.object(
            cam, "MAX_TRIM_SITES", 50
        ):
            report, _, code = cam._plan(
                data, package(data)["project"], profile(), 3, Path(root),
                .24, cam._motion, True, 1, 0, 0
            )
        self.assertTrue(code)
        self.assertTrue(report["optimization"]["fittedContours"])
        self.assertTrue(report["checks"]["passed"])
        self.assertFalse(report["padTrimReview"])

    def test_undersized_gap_requires_separate_review(self):
        from monitor.fitted_isolation import fitted_contours
        from shapely import box

        copper = box(1, 1, 2, 4).union(box(2.2, 1, 3, 4))
        with self.assertRaisesRegex(ValueError, "narrower"):
            fitted_contours(copper, box(0, 0, 5, 5), .24)

    def test_back_side_overlay_follows_the_preview(self):
        from monitor.copper_preview import missed_edges
        from shapely import box

        result = missed_edges(
            box(2, 1, 3, 2), box(8, 8, 9, 9), box(0, 0, 10, 10), True
        )
        self.assertIn("8.00000,9.00000", result["path"])
        self.assertEqual(result["lengthMm"], 4)


# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
