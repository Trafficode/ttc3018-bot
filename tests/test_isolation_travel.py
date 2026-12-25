# ---------------------------------------------------------------------------
# test_isolation_travel.py
# 2026-12-24
# - Offline tests of controlled retracts, mapped approaches, SD and recovery.
# ---------------------------------------------------------------------------
"""Check the execution stream without any controller or hardware."""

import unittest
from types import SimpleNamespace

from monitor.compensation import compensate_program
from monitor.isolation_recovery import checkpoint_execution, track_checkpoints
from monitor.jobs import parse_program
from monitor.probe_settings import DEFAULTS, bounded_settings
from monitor.sd_files import build_passes


class IsolationTravelTests(unittest.TestCase):
    def setUp(self):
        self.surface = SimpleNamespace(
            valid=True, offset=[0, 0, 5], reference_xy=[0, 0],
            area={"X": [0, 1], "Y": [0, 1]}, columns=2, rows=2,
            points=[None] * 4,
            samples=[{"z": z} for z in (0, .08, .08, 0)],
        )
        self.nc = "\n".join([
            "G21G90G94G54", "G0Z3", "M3S300",
            "G0X1Y0", "G1Z-0.1F20", "G1X0Y0F40", "G0Z3",
            "G0X0.5Y1", "G1Z-0.1F20", "G1X0Y1F40", "G0Z3", "M5", "M30",
        ])
        self.source = parse_program("tracks.nc", self.nc)
        self.source["pcb_flow"] = {"kind": "isolation"}
        self.travel = {
            **DEFAULTS, "travel_clearance_mm": 1,
            "isolation_rapid_z": 100, "isolation_approach_mm": .1,
        }

    def compile(self, **changes):
        return compensate_program(
            self.source, self.surface, travel={**self.travel, **changes}
        )

    @staticmethod
    def codes(program):
        return [line["code"] for line in program["lines"]]

    def test_local_height_and_original_plunge_on_every_entry(self):
        lines = self.codes(self.compile())
        self.assertEqual(lines[1], "G0Z1.0800")
        self.assertEqual(lines[3:6], [
            "G1X1Y0F100", "G1Z0.1800F100", "F20G1X1.0000Y0.0000Z-0.0200",
        ])
        self.assertIn("G1Z0.1400F100", lines)
        self.assertIn("F20G1X0.5000Y1.0000Z-0.0600", lines)
        self.assertEqual(lines.count("G1Z1.0800F100"), 2)
        self.assertNotIn("G1Z0.1800F100", self.codes(self.source))
        self.assertEqual(self.source["z_feeds"], [20])

    def test_no_split_on_disabled_inverted_or_unmapped_travel(self):
        lines = self.codes(self.compile(isolation_approach_mm=0))
        self.assertNotIn("G1Z0.1800F100", lines)
        self.assertIn("G1Z1.0800F100", lines)
        fast_plunge = self.nc.replace("F20", "F30")
        original = self.source
        self.source = parse_program("fast.nc", fast_plunge)
        self.source["pcb_flow"] = {"kind": "isolation"}
        lines = self.codes(self.compile(isolation_rapid_z=25))
        self.assertNotIn("G1Z0.1800F25", lines)
        self.assertIn("F30G1X1.0000Y0.0000Z-0.0200", lines)
        self.source = original
        unmapped = compensate_program(original, None, travel=self.travel)
        self.assertNotIn("isolation_rapid_z", unmapped)
        self.surface.valid = False
        with self.assertRaisesRegex(ValueError, "mapy"):
            self.compile()
        self.surface.valid = True
        self.surface.samples.pop()
        with self.assertRaisesRegex(ValueError, "mapy"):
            self.compile()

    def test_other_stages_and_legacy_settings_are_unchanged(self):
        base = {**DEFAULTS, "travel_clearance_mm": 1}
        for kind in ("cleanup", "drilling", "outline", None):
            self.source["pcb_flow"] = {"kind": kind}
            old = compensate_program(self.source, self.surface, travel=base)
            self.assertEqual(self.compile(), old)
        self.source["pcb_flow"] = {"kind": "isolation"}
        legacy = compensate_program(self.source, self.surface, travel=base)
        self.assertIn("G0Z1.0800", self.codes(legacy))
        self.assertNotIn("isolation_rapid_z", legacy)

    def test_sd_recovery_and_limits_for_internal_travel(self):
        for rate in (100, 350, 1000):
            self.travel["isolation_rapid_z"] = rate
            result = self.compile()
            tracks = track_checkpoints(self.source, result)
            self.assertEqual(len(tracks), 2)
            self.assertEqual(tracks[0]["clearance"], "G0Z1.0800")
            resumed = checkpoint_execution(result, tracks, 1)
            self.assertEqual(self.codes(resumed)[2], "G0Z1.0800")
            self.assertIn(f"G1Z0.1400F{rate}", self.codes(resumed))
            self.assertNotIn(f"G1Z0.1800F{rate}", self.codes(resumed))
            files, _, _ = build_passes(
                self.source, result, self.surface, self.travel, {}
            )
            self.assertIn(f"G1Z0.1800F{rate}\nF20", files[0]["content"])
            self.assertIn(f"G1Z1.0800F{rate}", files[0]["content"])
        # Uploads must not inherit the internal travel exception.
        with self.assertRaisesRegex(ValueError, "Posuw F"):
            parse_program("upload.nc", files[0]["content"])
        for move in ("G1X1F350", "G1Z0.1000F350\nG1X1", "G1Z0.1000F400"):
            with self.assertRaises(ValueError):
                parse_program("bad.nc", self.nc.replace("G1Z-0.1F20", move),
                              generated_z_feed=350)

    def test_reject_inconsistent_settings(self):
        self.assertEqual(bounded_settings(self.travel)["isolation_rapid_z"], 100)
        for key, invalid in (
            ("isolation_rapid_z", [True, 0, 24, 27, 1050]),
            ("isolation_approach_mm", [True, .01, .11, 1, 2]),
        ):
            for value in invalid:
                with self.assertRaises(ValueError):
                    bounded_settings({**self.travel, key: value})

# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
