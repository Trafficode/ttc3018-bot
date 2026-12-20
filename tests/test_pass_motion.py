"""Verify motion changes, pass boundaries and restoration with simulated GRBL."""

import unittest
from unittest.mock import patch

from controller_fixture import Controller
from test_jobs import PROGRAM, StreamPort
from monitor.isolation_recovery import checkpoint_execution
from monitor.jobs import parse_program
from monitor.pass_motion import PassMotion
from monitor.pass_parking import prepare_passes
from monitor.profiles import profile_settings, shared_motion, validate_schedule


class SettingsPort(StreamPort):
    initial = {"$120": "10.000", "$121": "9.000", "$122": "8.000", "$11": "0.010"}

    def __init__(self):
        super().__init__()
        self.settings = self.initial.copy()
        self.reject = None

    def write(self, data):
        super().write(data)
        if data == b"?":
            self.receive += b"<Idle|WPos:0,0,3>\n"
        elif data == b"$$\n":
            self.receive += ("\n".join(f"{key}={value}" for key, value in self.settings.items())
                             + "\nok\n").encode("ascii")
        elif data.startswith(b"$"):
            key, value = data.decode("ascii").strip().split("=")
            if key == self.reject:
                self.receive += b"error:3\n"
            else:
                self.settings[key] = value
                self.receive += b"ok\n"

    def readline(self, limit):
        return self.read(min(limit, self.receive.index(b"\n") + 1))


class PassMotionTests(unittest.TestCase):
    def setUp(self):
        self.cnc = Controller()
        self.port = SettingsPort()
        self.cnc.port = self.port
        self.cnc._accept_status("<Idle|WPos:0,0,3>")
        self.cnc.info = ["[VER:1.1h.20250722:]"]

    def test_schedule_preserves_discrete_values_and_legacy_rows(self):
        row = {"depth": .05, "feed": 100, "power": 300}
        selected = {**row, "acceleration": 1, "junction_deviation": .010}
        self.assertEqual(validate_schedule([row, selected]), [row, selected])
        for key, value in (("acceleration", 1.5), ("acceleration", True), ("acceleration", 11),
                           ("junction_deviation", 0), ("junction_deviation", .0015),
                           ("junction_deviation", .011)):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                validate_schedule([{**row, key: value}])

    def test_legacy_pass_reuses_original_dynamics(self):
        source = parse_program("sample.nc", PROGRAM.replace("G0 X0 Y0", (
            "; BARK_BEETLE_PASS isolation 1 0\nG0 X0 Y0\n; BARK_BEETLE_PASS isolation 2 0")))
        profile = {"cut_passes": [{"acceleration": 2}, {}]}
        execution = prepare_passes(source, source, None, None, (0, 0), profile)
        boundaries = [line for line in execution["lines"] if "pass_motion" in line]
        self.assertEqual([line["pass_motion"] for line in boundaries], [{"acceleration": 2}, {}])
        self.assertTrue(all(line["code"] == "G4P0.001" for line in boundaries))
        self.assertIs(prepare_passes(source, source, None, None, (0, 0)), source)

    def test_shared_motion_applies_once_and_legacy_conflicts_require_a_choice(self):
        row = {"depth": .05, "feed": 100, "power": 300, "acceleration": 2}
        self.assertEqual(shared_motion({"cut_passes": [row, row]}), {"acceleration": 2})
        with self.assertRaisesRegex(ValueError, "wspólne"):
            shared_motion({"cut_passes": [row, {**row, "acceleration": 3}]})
        profile = profile_settings({"name": "V", "tip": .1, "angle": 30, "plunge": 30,
                                    "cut_passes": [row, row], "motion": {"junction_deviation": .005}})
        self.assertNotIn("acceleration", profile["cut_passes"][0])
        source = parse_program("sample.nc", PROGRAM)
        execution = prepare_passes(source, source, None, None, (0, 0), profile)
        self.assertEqual([line["pass_motion"] for line in execution["lines"] if "pass_motion" in line],
                         [{"junction_deviation": .005}])

    def test_checkpoint_inside_pass_reapplies_the_pass_settings(self):
        program = parse_program("sample.nc", PROGRAM.replace("G1 X1", "G1 X1 Y0 F100"))
        marker = {"code": "G4P0.001", "source_line": 3, "pass_motion": {"acceleration": 4}}
        execution = {**program, "lines": [*program["lines"][:2], marker, *program["lines"][2:]]}
        tracks = [{"to": 3}, {"from": 7, "to": 7, "first": 7, "park": None,
                               "clearance": "G0Z3", "spindle": "M3S300"}]
        self.assertEqual(checkpoint_execution(execution, tracks, 1)["lines"][0]["pass_motion"],
                         {"acceleration": 4})

    def test_settings_apply_only_after_barrier_ack_and_idle_then_restore(self):
        program = parse_program("sample.nc", PROGRAM)
        first = {"code": "G4P0.001", "source_line": 1,
                 "pass_motion": {"acceleration": 2, "junction_deviation": .003}}
        jobs = self.cnc.jobs
        jobs.load(program)
        jobs.start(jobs.job_id, {**program, "lines": [first, *program["lines"]]})
        jobs.tick(self.cnc)
        self.assertEqual(self.port.writes[-1], b"G4P0.001\n")
        self.port.receive = b"ok\n<Run|WPos:0,0,3>\n"
        jobs.tick(self.cnc)
        self.assertNotIn(b"$$\n", self.port.writes)
        jobs.tick(self.cnc)
        self.assertEqual(self.port.settings,
                         {"$120": "2", "$121": "2", "$122": "2", "$11": "0.003"})
        self.assertNotIn(b"G21G90G94G54\n", self.port.writes)
        jobs.tick(self.cnc)
        for _ in program["lines"]:
            self.port.receive += b"ok\n"
            jobs.tick(self.cnc)
        self.assertEqual(jobs.state, "draining")
        self.port.receive += b"<Idle|WPos:1,0,3>\n"
        jobs.tick(self.cnc)
        self.assertEqual(jobs.state, "completed")
        self.assertEqual(self.port.settings, self.port.initial)
        self.assertFalse(self.cnc.pass_motion.path.exists())

    def test_partial_write_is_recovered_after_a_new_connection(self):
        motion = self.cnc.pass_motion
        self.port.reject = "$121"
        with self.assertRaisesRegex(RuntimeError, "error:3"):
            motion.apply(self.cnc, {"acceleration": 4})
        self.assertTrue(motion.path.is_file())
        self.assertEqual(self.port.settings["$120"], "4")
        self.port.reject = None
        restored = PassMotion(motion.path)
        with patch.object(self.cnc, "info", ["[VER:different:]"]):
            with self.assertRaisesRegex(RuntimeError, "dopasować"):
                restored.restore(self.cnc)
        restored.restore(self.cnc)
        self.assertEqual(self.port.settings, self.port.initial)
        self.assertFalse(motion.path.exists())
