# ---------------------------------------------------------------------------
# test_project_bundle.py
# 2026-11-13
# - Semantic THT classification, stage integrity and independent capabilities.
# ---------------------------------------------------------------------------
"""Tests never connect to a machine or use station files."""

import io
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from monitor.library import PackageLibrary
from monitor.pcb_flow import mechanical_programs, mounting_paths, validate_flow
from monitor.project_bundle import read_bundle, bundle_summary
from project_fixture import project_archive, zip_files
from test_cam import package
from test_simple_drilling import simple_values
from test_simple_outline import values as outline_values


class ProjectBundleTests(unittest.TestCase):
    """All stage metadata belongs to exactly the same source board."""

    def setUp(self):
        self.source = project_archive()
        self.project = package(self.source)["project"]

    def test_import_persists_stage_capabilities_and_known_tht_diameters(self):
        with tempfile.TemporaryDirectory() as directory:
            library = PackageLibrary(Path(directory))
            imported = library.import_package(package(self.source))["package"]
            record = imported["files"][0]
            self.assertEqual(record["machining"]["version"], 1)
            self.assertEqual(record["machining"]["stages"]["drilling"][
                "diametersMm"], [.8, 1.2])
            self.assertEqual(library.get(imported["id"]), imported)

    def test_new_drilling_uses_only_semantic_tht_not_legacy_via_file(self):
        values = validate_flow({"operations": ["drilling"],
            "operationSettings": {"drilling": simple_values()},
            "thicknessMm": 1, "confirmedSetup": True})
        with tempfile.TemporaryDirectory() as directory:
            operations, files = mechanical_programs(self.source,
                {"matrix": [-1, 0, 0, 1, 20, 0]},
                {"bounds": [0, 0, 20, 20]}, values, 3, Path(directory))
        self.assertEqual([item["diameterMm"] for item in operations], [.8, 1.2])
        self.assertEqual(operations[0]["points"], [[18, 3]])
        self.assertEqual(len(files), 2)

    def test_unsupported_or_empty_tht_does_not_disable_other_stages(self):
        for source in (project_archive(holes=[]), project_archive(
            unsupported=[{"id": "slot", "reason": "slot"}])):
            summary = bundle_summary(source, self.project)
            self.assertFalse(summary["stages"]["drilling"]["available"])
            self.assertTrue(summary["stages"]["isolation"]["available"])
            self.assertTrue(summary["stages"]["outline"]["available"])

    def test_wrong_source_side_or_hash_is_rejected(self):
        for change in ({"boardHash": "b" * 64}, {"side": "F.Cu"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                read_bundle(self.source, {**self.project, **change}, True)
        with zipfile.ZipFile(io.BytesIO(self.source)) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        files["fixture-B_Cu.gbl"] += b"tampered"
        with self.assertRaisesRegex(ValueError, "Zmieniony"):
            read_bundle(zip_files(files), self.project, True)

    def test_revision_bound_mounting_pocket_runs_before_outline(self):
        with zipfile.ZipFile(io.BytesIO(self.source)) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        manifest = json.loads(files["machining-project.json"])
        holes = {"sourceHash": manifest["sourceHash"],
                 "coordinateSpace": "gerber-mm",
                 "holes": [{"id": "H1", "x": 4, "y": 5, "size": [2.85, 2.85]}]}
        content = json.dumps(holes).encode()
        name = "mounting-holes.json"
        files[name] = content
        manifest["schemaVersion"] = 2
        manifest["stages"]["outline"]["mounting"] = {
            "file": name, "sha256": hashlib.sha256(content).hexdigest()}
        files["machining-project.json"] = json.dumps(manifest).encode()
        values = validate_flow({"operations": ["outline"],
            "operationSettings": {"outline": outline_values("skin")},
            "thicknessMm": 1, "confirmedSetup": True})
        with tempfile.TemporaryDirectory() as directory:
            operations, programs = mechanical_programs(
                zip_files(files), {"matrix": [-1, 0, 0, 1, 20, 0]},
                {"bounds": [0, 0, 20, 20]}, values, 2, Path(directory))
        record, = operations
        self.assertEqual(record["mountingHoles"], 1)
        self.assertEqual(record["pockets"][0][0], (16, 5))
        nc = programs["outline.nc"]
        self.assertLess(nc.index("G0 X16.00000 Y5.00000"),
                        nc.index("G0 X-0.50000 Y-0.50000"))
        self.assertIn("Z-1.10000", nc)
        files[name] += b" "
        with self.assertRaisesRegex(ValueError, "Zmieniono"):
            read_bundle(zip_files(files), self.project, True)

    def test_mounting_rejects_slots_oversize_tool_or_copper_contact(self):
        bounds = [0, 0, 20, 20]
        for size in ([2.85, 3], [.8, .8]):
            with self.assertRaises(ValueError):
                mounting_paths([((4, 5), size)], bounds, [], 1)
        copper = [[[(4, 5), (5, 5), (5, 6), (4, 6), (4, 5)]]]
        with self.assertRaisesRegex(ValueError, "miedź"):
            mounting_paths([((4, 5), [2.85, 2.85])], bounds, copper, 1)

    def test_non_tht_duplicate_and_nonfinite_holes_are_rejected(self):
        base = {"id": "pad", "role": "tht", "x": 2, "y": 3,
                "diameterMm": .8}
        for holes in ([{**base, "role": "via"}], [base, base],
                      [{**base, "x": float("nan")}],
                      [{**base, "diameterMm": True}]):
            with self.subTest(holes=holes), self.assertRaises(ValueError):
                read_bundle(project_archive(holes), self.project, True)

    def test_traversal_and_duplicate_files_are_rejected(self):
        with zipfile.ZipFile(io.BytesIO(self.source)) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        files["../escape"] = b"invalid"
        with self.assertRaises(ValueError):
            read_bundle(zip_files(files), self.project, True)

    def test_legacy_package_has_no_claimed_tht_classification(self):
        from test_cam import archive
        summary = bundle_summary(archive(), self.project)
        self.assertEqual(summary["version"], 0)
        self.assertFalse(summary["stages"]["drilling"]["available"])


if __name__ == "__main__":
    unittest.main()

# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
