"""Verify the shipped board, read-only collection entry and production CAM."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from monitor.demo_project import PADS, regulator_demo_package
from monitor.library import PackageLibrary
from monitor.pcb_flow import mechanical_programs, validate_flow
from monitor.pcb_progress import require_pad_trim_acceptance
from monitor.pcb_projects import PcbProjects
from monitor.profiles import fingerprint
from monitor.compensation import compensate_program
from monitor.jobs import parse_program
from monitor.sd_files import build_passes
from test_cam import GEOMETRY, profile
from test_simple_drilling import simple_values
from test_simple_outline import values as outline_values


class DemoProjectTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.payload = regulator_demo_package()
        self.library = PackageLibrary(self.root / "library", builtin=self.payload)
        self.demo, = self.library.list()

    def test_builtin_exists_on_empty_station_and_cannot_be_replaced(self):
        self.assertTrue(self.demo["builtin"])
        self.assertFalse(self.library.root.exists())
        regenerated = PackageLibrary(self.library.root, builtin=regulator_demo_package())
        self.assertEqual(regenerated.list(), [self.demo])
        options = self.demo["files"][0]["machining"]
        self.assertEqual(options["version"], 2)
        self.assertEqual(options["stages"]["drilling"]["diametersMm"], [1])
        self.assertEqual(options["stages"]["drilling"]["count"], 4)
        with self.assertRaisesRegex(ValueError, "Wbudowany"):
            self.library.import_package(self.payload)
        self.assertEqual(self.library.list(), [self.demo])

    @unittest.skipUnless(GEOMETRY, "Install requirements-cam.txt for geometry")
    def test_demo_preview_nets_and_all_cam_stages(self):
        from monitor.cam_geometry import generate, read_archive, polygons
        from shapely.geometry import LineString, Point

        projects = PcbProjects(self.root / "projects", self.library, None, None,
                               None, None)
        source = projects.preview(self.demo["id"])
        self.assertEqual(source["bounds"], [0, 0, 24, 14])
        self.assertEqual(len(source["holes"]), 4)
        self.assertEqual(source["mountingHoles"], [
            {"point": [11.8, 5.3], "diameterMm": 3.2},
        ])
        _, data = self.library.file(self.demo["id"], "demo-3v3.zip")
        project = self.demo["project"]
        copper, stock = read_archive(data, project, self.root)
        self.assertTrue(stock.buffer(-1).covers(copper))
        self.assertGreater(Point(11.8, 5.3).distance(copper) - 1.6, .9)
        nets = list(polygons(copper))
        actual_nets = {frozenset(name for name, point in PADS.items()
                                 if island.covers(Point(*point)))
                       for island in nets}
        expected_nets = {
            frozenset(("J1-1", "C1-1", "U1-1", "U1-3")),
            frozenset(("J1-2", "J2-2", "C1-2", "C2-2", "U1-2")),
            frozenset(("J2-1", "C2-1", "U1-5")),
            frozenset(("U1-4",)),
        }
        self.assertEqual(len(nets), 4)
        self.assertEqual(actual_nets, expected_nets)
        self.assertAlmostEqual(min(a.distance(b) for index, a in enumerate(nets)
                                   for b in nets[index + 1:]), .35)
        for segment in (((2.8, 10.1), (4.15, 11.45)),
                        ((4.15, 11.45), (8.4, 11.45)),
                        ((8.4, 11.45), (8.4, 10.95))):
            self.assertTrue(copper.covers(LineString(segment).buffer(.15)))
        tool = profile()
        tool["cut_passes"] = [{"depth": depth, "feed": tool["conditions"]["feed"],
                               "power": tool["conditions"]["power"]} for depth in (.03, .06, .08)]
        tool["fingerprint"] = fingerprint(tool)
        for passes, overlap in ((1, None), (2, 50), (2, 75)):
            with self.subTest(passes=passes, overlap=overlap):
                report, preview, nc = generate(
                    data, project, tool, 3, self.root, allow_pad_trim=True,
                    isolation_passes=passes, isolation_overlap_percent=overlap)
                self.assertIsNotNone(nc, report["checks"])
                self.assertTrue(report["checks"]["passed"], report["checks"])
                self.assertIsNone(report["padTrimReview"])
        isolation_nc = nc
        workflow = validate_flow({
            "operations": ["drilling", "outline"],
            "operationSettings": {"drilling": simple_values(),
                                  "outline": outline_values("tabs")},
            "thicknessMm": 1.6, "confirmedSetup": True,
        })
        (drill, outline), programs = mechanical_programs(
            data, report["transform"], preview, workflow, 3, self.root)
        self.assertEqual(drill["diameterMm"], 1)
        self.assertEqual(len(drill["points"]), 4)
        self.assertEqual(outline["mountingHoles"], 1)
        nc = programs["outline.nc"]
        self.assertLess(nc.index("G0 X11.80000 Y5.30000"),
                        nc.index("G0 X-0.50000 Y-0.50000"))
        surface = SimpleNamespace(valid=True, offset=[0, 0, 5], reference_xy=[0, 0],
                                  area={"X": [-2, 26], "Y": [-2, 16]}, columns=2, rows=2,
                                  points=[(-2, -2), (26, -2), (26, 16), (-2, 16)],
                                  samples=[{"z": 0} for _ in range(4)])
        travel = {"travel_clearance_mm": 3, "xy_feed_mm_min": 100}
        for name, content in {"isolation.nc": isolation_nc, **programs}.items():
            stage = name.removesuffix(".nc") if name in ("isolation.nc", "outline.nc") else "drilling"
            program = parse_program(name, content)
            if stage == "isolation":
                previous = compensate_program(program, surface, travel=travel)
            program["pcb_flow"] = {"kind": stage}
            execution = compensate_program(program, surface, travel=travel)
            files, park, _ = build_passes(program, execution, surface, travel, tool)
            self.assertEqual(len(files), 1)
            if stage == "isolation":
                self.assertEqual((files[0]["number"], files[0]["lastNumber"]), (1, 3))
                self.assertLess(len(execution["lines"]), len(previous["lines"]))
            self.assertEqual(files[-1]["end"], [*park[:2], park[2] + 15])
            self.assertTrue(all(piece["content"].endswith("M30\n") for piece in files))

    @unittest.skipUnless(GEOMETRY, "Install requirements-cam.txt for geometry")
    def test_demo_3v3_restores_original_contours_on_three_pass_sd_job(self):
        from monitor.cam_geometry import generate, read_archive, trimmed_contour_paths

        _, data = self.library.file(self.demo["id"], "demo-3v3.zip")
        project = self.demo["project"]
        tool = profile()
        tool["depth"] = .12
        tool["model"].update(intercept_mm=.27712812921102037, slope=.5358983848622454)
        tool["conditions"].update(feed=30, plunge=10)
        tool["cut_passes"] = [
            {"depth": depth, "feed": feed, "power": 1000, "corner_feed": 10,
             "corner_distance_mm": .5, "stop_before": depth == .12}
            for depth, feed in ((.05, 15), (.1, 20), (.12, 30))]
        tool["fingerprint"] = fingerprint(tool)
        report, preview, nc = generate(data, project, tool, 3, self.root, allow_pad_trim=True)
        self.assertIsNotNone(nc, report["checks"])
        self.assertEqual(report["checks"]["copperLossMm2"], 0)
        self.assertEqual(report["checks"]["protectedIslands"], 4)
        copper, _ = read_archive(data, project, self.root)
        base = trimmed_contour_paths(copper, report["diameterMm"])
        paths = preview["paths"]
        self.assertTrue(any(p[0] != p[-1] for p in paths))
        self.assertTrue(any(p[0] == p[-1] for p in paths))
        self.assertCountEqual(paths, base)

        program = parse_program("isolation.nc", nc)
        program["pcb_flow"] = {"kind": "isolation"}
        surface = SimpleNamespace(valid=True, offset=[0, 0, 5], reference_xy=[0, 0],
                                  area={"X": [-2, 26], "Y": [-2, 16]}, columns=2, rows=2,
                                  points=[(-2, -2), (26, -2), (26, 16), (-2, 16)],
                                  samples=[{"z": z} for z in (0, .03, -.02, .01)])
        travel = {"travel_clearance_mm": 3, "xy_feed_mm_min": 100}
        execution = compensate_program(program, surface, travel=travel)
        files, _, _ = build_passes(program, execution, surface, travel, tool)
        self.assertEqual([(f["number"], f["lastNumber"]) for f in files], [(1, 2), (3, 3)])
        # Every depth must use the same original entry points, including U1-5.
        for file in files:
            lines = file["content"].splitlines()
            visits = [line for line in lines if line.startswith("G1X") and line.endswith("F100")]
            entries = [f"G1X{p[0][0]:.5f}Y{p[0][1]:.5f}F100" for p in paths]
            self.assertEqual(visits, entries * (file["lastNumber"] - file["number"] + 1)
                             + ["G1X0Y0F100"])
            self.assertGreater(file["timeByReadOffset"][-1], 0)

    @unittest.skipUnless(GEOMETRY, "Install requirements-cam.txt for geometry")
    def test_wider_groove_requires_acceptance_of_actual_pad_loss(self):
        from monitor.cam_geometry import generate

        _, data = self.library.file(self.demo["id"], "demo-3v3.zip")
        tool = profile()
        tool["model"]["intercept_mm"] = .36  # 0.40 mm groove at the test depth.
        tool.update(corner_feed=25.125678, corner_distance_mm=1)
        tool["fingerprint"] = fingerprint(tool)
        project = self.demo["project"]
        strict, _, program = generate(data, project, tool, 3, self.root)
        self.assertIsNone(program)
        self.assertFalse(strict["checks"]["passed"])
        reviewed, preview, program = generate(
            data, project, tool, 3, self.root, allow_pad_trim=True)
        self.assertIsNotNone(program)
        self.assertTrue(reviewed["checks"]["passed"])
        self.assertEqual(reviewed["checks"]["protectedIslands"], 4)
        self.assertAlmostEqual(reviewed["diameterMm"], .4)
        review = reviewed["padTrimReview"]
        self.assertGreater(review["removedAreaMm2"], 0)
        self.assertTrue(preview["removedCopper"])
        item = {"id": "demo-cam", "report": reviewed}
        with self.assertRaisesRegex(ValueError, "zwężenie padów"):
            require_pad_trim_acceptance(item, {})
        approval = {"camId": item["id"], "reviewId": review["id"]}
        self.assertEqual(require_pad_trim_acceptance(
            item, {"acceptedPadTrim": approval}), approval)
