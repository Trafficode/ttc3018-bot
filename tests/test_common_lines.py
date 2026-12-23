"""Offline checks for tool-width shared lines and intentional repeat passes."""
import unittest

try:
    from shapely import affinity, LineString, Polygon, box, union_all
    from monitor import cam_geometry as cg
except ImportError:
    cg = None


@unittest.skipIf(cg is None, "Install the CAM dependencies")
class CommonLineTests(unittest.TestCase):
    def test_rounded_long_wall_uses_only_the_actual_overlap(self):
        for angle in (0, 45, 90, 225):
            for drift, valid in ((0., True), (-.000003, False)):
                long = Polygon([(-4, .239999 + drift), (8, .240004 + drift), (8, 1), (-4, 1)])
                copper = affinity.rotate(union_all([long, box(1, -1, 3, 0)]), angle, origin=(0, 0))
                paths = list(cg.common_separators(copper, .24))
                self.assertEqual(len(paths), int(valid))
                if valid:
                    self.assertGreaterEqual(paths[0].distance(copper), .12 - 1e-8)
                    self.assertGreater(paths[0].length, 2)

    def test_partial_and_reversed_segments_form_one_network(self):
        paths = [[(0, 0), (3, 0)], [(4, 0), (1, 0)], [(2, 0), (2, 2)]]
        paths = cg.unique_cut_paths(paths)
        self.assertAlmostEqual(sum(LineString(p).length for p in paths), 6)
        self.assertEqual(len(paths), 2)

    def test_oblique_and_horizontal_rails_cut_once_with_correct_ownership(self):
        for angle in (0, 45, 90, 137):
            shape = affinity.rotate(union_all([box(4, 5, 10, 5.4),
                                                box(5, 5.64, 9, 6.14)]), angle)
            paths, length = cg.common_isolation(cg.contour_paths(shape, .24), shape, .24)
            self.assertGreater(length, 3.99)
            edges = [LineString(p) for p in paths]
            self.assertAlmostEqual(sum(p.length for p in edges), union_all(edges).length, places=4)
            self.assertLess(union_all(edges).buffer(.12).intersection(shape).area, .0001)
            left = box(0, 0, 15, 15).difference(union_all(edges).buffer(.12))
            pieces = [p for p in left.geoms if p.intersection(shape).area > .001]
            self.assertEqual(len(pieces), 2)

    def test_wide_gaps_and_oversize_tool_are_not_common_lines(self):
        for gap in (.20, .30, .44):
            shape = union_all([box(0, 0, 4, .4), box(0, .4+gap, 4, 1)])
            self.assertFalse(list(cg.common_separators(shape, .24)))

    def test_widening_trims_only_fully_covered_tool_disks(self):
        lane = [[(0, 0), (5, 0)]]
        result = cg.remaining_lanes(lane, box(-1, -1, 2, 1), .24)
        self.assertAlmostEqual(result[0][0][0], 1.88, places=4)
        self.assertEqual(result[0][-1], [5, 0])
        self.assertEqual(cg.remaining_lanes(lane, box(-1,-.05,2,.05), .24), lane)
        self.assertEqual(cg.remaining_lanes(lane, box(-1,-1,6,1), .24), [])
