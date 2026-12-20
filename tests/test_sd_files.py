import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from monitor.compensation import compensate_program
from monitor.jobs import parse_program
from monitor.sd_files import build_passes, upload_pass


class SdFilesTests(unittest.TestCase):
    def test_sd_duration_weights_actual_movements_and_dwell(self):
        from monitor.milling_time import sd_timing
        lines = ["G0Z3", "G4P2", "G1X60Y0F60", "G1X61Y0F60", "G0Z17", "M30"]
        program = {"lines": [{"code": c} for c in lines]}
        times = sd_timing(program, 2, {}, ["$112=60"])
        self.assertEqual(len(times), 1001)
        self.assertEqual(times, sorted(times))
        self.assertEqual(times[-1], 78)
        self.assertEqual(times[500], 63)
        slow = sd_timing(program, 2, {"acceleration": 1}, ["$112=60"])
        self.assertGreater(slow[-1], times[-1])

    def test_mechanical_outline_and_mounting_hole_share_one_file(self):
        source = parse_program("outline.nc", "\n".join([
            "G21G90G94G54", "G0Z3", "M3S300", "G0X1Y1", "G1Z-0.1F10",
            "G1X2Y1F30", "G0Z3", "G0X0Y0", "G1Z-0.1F10", "G1X3Y0F30",
            "G0Z3", "M5", "M30",
        ]))
        source.update(pcb_flow={"kind": "outline"},
                      pass_starts=[{"index": 2, "number": 1, "stop": False},
                                   {"index": 7, "number": 2, "stop": False}])
        surface = SimpleNamespace(valid=True, offset=[0, 0, 5], reference_xy=[0, 0],
                                  area={"X": [0, 3], "Y": [0, 3]}, columns=2, rows=2,
                                  points=[(0, 0), (3, 0), (3, 3), (0, 3)],
                                  samples=[{"z": 0} for _ in range(4)])
        travel = {"travel_clearance_mm": 3, "xy_feed_mm_min": 100}
        execution = compensate_program(source, surface, travel=travel)
        passes, park, _ = build_passes(source, execution, surface, travel, {})
        self.assertEqual(len(passes), 1)
        self.assertEqual(park, [0, 0, 2])
        self.assertEqual(passes[0]["end"], [0, 0, 17])
        self.assertLess(passes[0]["content"].index("X1Y1"), passes[0]["content"].index("X3"))

    def test_compensated_passes_restart_spindle_and_park_only_at_boundaries(self):
        source = parse_program("fixture.nc", "\n".join([
            f"; BARK_BEETLE_PROFILE {'a' * 16} {'b' * 64}",
            "G21G90G94G54", "G0Z3",
            "; BARK_BEETLE_PASS isolation 1 0", "M3S300", "G4P2",
            "G0X0Y0", "G1Z-0.1F10", "G1X1Y0F40", "G0Z3",
            "; BARK_BEETLE_PASS isolation 2 0",
            "G0X0Y0", "G1Z-0.2F10", "G1X1Y1F40", "G0Z3",
            "; BARK_BEETLE_PASS isolation 3 1", "M3S350", "G4P2",
            "G0X0Y0", "G1Z-0.3F10", "G1X0Y1F40", "G0Z3", "M5", "M30",
        ]))
        surface = SimpleNamespace(valid=True, offset=[0, 0, 5], reference_xy=[0, 0],
                                  area={"X": [0, 1], "Y": [0, 1]}, columns=2, rows=2,
                                  points=[(0, 0), (1, 0), (1, 1), (0, 1)],
                                  samples=[{"z": z} for z in (0, .1, .2, 0)])
        travel = {"travel_clearance_mm": 3, "xy_feed_mm_min": 100}
        profile = {"conditions": {}, "motion": {"acceleration": 2}}
        execution = compensate_program(source, surface, travel=travel)
        passes, park, clearance = build_passes(source, execution, surface, travel, profile)
        self.assertEqual(len(passes), 2)
        self.assertEqual(park, [0, 0, 2])
        self.assertEqual(clearance, 3.2)
        self.assertEqual([(piece["number"], piece["lastNumber"], piece["stop"]) for piece in passes],
                         [(1, 2, False), (3, 3, True)])
        self.assertIn("Z-0.2000", passes[0]["content"])
        self.assertEqual(passes[0]["content"].count("M3S300"), 1)
        for piece in passes:
            lines = piece["content"].splitlines()
            self.assertEqual(lines[:3], ["G21G90G94G54", "M5", "G0Z3.2000"])
            self.assertEqual(lines[-1], "M30")
            self.assertEqual(lines.count("M30"), 1)
            self.assertEqual(piece["motion"], {"acceleration": 2})
            self.assertEqual(piece["end"], [0, 0, 17] if piece["toolChange"] else park)
            self.assertIn("M3S350" if piece["number"] == 3 else "M3S300", lines)
            self.assertNotIn("$", piece["content"])
        source["pass_starts"][-1]["stop"] = False
        grouped, _, _ = build_passes(source, execution, surface, travel, profile)
        self.assertEqual([(piece["number"], piece["lastNumber"]) for piece in grouped], [(1, 3)])
        self.assertEqual(grouped[0]["end"], [0, 0, 17])

    @patch("monitor.sd_files.http.client.HTTPConnection")
    def test_upload_verifies_response_from_the_sd_listing(self, connection):
        http = connection.return_value
        response = http.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({
            "status": "Ok", "files": [{"name": "ABCDEF01.NC", "size": "3 B"}],
        }).encode()
        upload_pass("controller.test", "ABCDEF01.NC", "M5\n")
        method, path, body, headers = http.request.call_args.args
        self.assertEqual((method, path), ("POST", "/upload"))
        self.assertIn(b'name="ABCDEF01.NCS"\r\n\r\n3\r\n', body)
        self.assertIn(b'filename="ABCDEF01.NC"', body)
        self.assertIn(b"\r\n\r\nM5\n\r\n", body)
        self.assertIn("multipart/form-data", headers["Content-Type"])
        response.read.return_value = b'{"status":"Ok","files":[]}'
        with self.assertRaisesRegex(ValueError, "obecności pliku"):
            upload_pass("controller.test", "ABCDEF01.NC", "M5\n")
