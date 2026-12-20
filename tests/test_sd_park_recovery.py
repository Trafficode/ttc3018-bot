"""Only simulated status, isolated journals, and mocked GRBL I/O."""
import copy
import json
import time
import unittest
from unittest.mock import Mock, patch

from controller_fixture import Controller
from monitor.cnc import ReplyTimeout
from monitor.pass_motion import controller_identity
from monitor.sd_project import SdProject


BUILD = ["[VER:1.1h.20250722:]", "[OPT:VPHSW,15,256]"]
SETTINGS = ["$30=1000.000", "$32=0", "$13=0", "$6=1"] + [
    f"${base + axis}={n}.000" for base, n in [(100, 400), (110, 1500), (130, 200)] for axis in range(3)]
OLD = [-20, -30, -24.895]
PARK = [0, 0, 2]


class ParkTests(unittest.TestCase):
    def setUp(self):
        self.cnc = Controller()
        self.snapshot = {
            "cycle": dict(id="cycle", setupId="pcb", stage="isolation", jobId="job", datumId="datum",
                          delivery="sd", measureOnly=False),
            "phase": "running", "finished": 0, "offset": OLD, "park": PARK,
            "receipt": dict(mapId="map", xyOffset=OLD[:2]), "retry": True,
            "seenFile": "FIRST.NC", "error": "Wi-Fi", "fileFault": None,
            "passes": [dict(name="FIRST.NC", number=1, lastNumber=2, stop=False, end=PARK),
                       dict(name="NEXT.NC", number=3, lastNumber=3, stop=True, end=[0, 0, 17])],
        }
        self.cnc.pass_motion.path.write_text(json.dumps({"controller":controller_identity(BUILD + SETTINGS)}))
        self.cnc.journal.save_sd(self.snapshot)
        self.restore_service()
        self.writes = []
        self.offset = OLD[:]
        self.mpos = [0, 0, 0]
        self.modal = "[GC:G0 G54 G17 G21 G90 G94 M5]"
        self.settings = SETTINGS[:]
        self.fail_ack = False
        self.g92 = [0, 0, 0]
        self.cnc._status = Mock(side_effect=self.report)
        self.cnc._line = Mock(side_effect=self.command)

    def restore_service(self):
        self.cnc.sd = self.sd = SdProject(self.cnc, "fixture")

    def command(self, cmd):
        if cmd == "$G":
            return [self.modal]
        if cmd == "$#":
            return ["[G54:" + ",".join(map(str,self.offset)) + "]",
                    "[G92:" + ",".join(map(str,self.g92)) + "]", "[TLO:0]"]
        if cmd == "$I":
            return BUILD
        if cmd == "$$":
            return self.settings
        self.writes.append(cmd)
        self.assertEqual(cmd, "G10L20P1X0Y0Z2.0000")
        self.offset = [0, 0, -2]
        if self.fail_ack:
            raise ReplyTimeout("missing ack")
        return []

    def report(self):
        self.cnc._accept_status("<Idle|MPos:" + ",".join(map(str,self.mpos)) +
                                "|WCO:" + ",".join(map(str,self.offset)) + ">")

    def attach(self):
        self.cnc.port = Mock()
        self.cnc.transport = "wifi"
        self.report()
        self.sd.reattached(self.cnc.report)
        self.sd.deadline = 0
        self.sd.tick()

    def plan(self):
        return self.cnc.status()["project_sd"]["parkRecovery"]

    def invoke(self, plan=None, **overrides):
        p = plan or self.plan()
        payload = dict(cycle_id="cycle", command_revision=self.cnc.command_revision, confirmed=True,
                       fileComplete=True, xyVerified=True, gapVerified=True, **p)
        payload.update(overrides)
        action = "project_sd_mark_park" if p["mode"] == "mark" else "project_sd_restore_park"
        return self.cnc.panel_action(action, payload)

    def test_exact_interfile_park_without_motion_and_separate_next_start(self):
        saved = copy.deepcopy(self.sd.data)
        self.assertEqual(self.plan()["mode"], "mark")
        self.invoke()
        self.assertEqual(self.plan()["mode"], "marked")
        self.assertEqual(self.sd.phase,"running")
        self.assertEqual(self.sd.data["finished"],0)
        self.assertFalse(self.writes)
        self.restore_service()
        self.attach()
        self.assertEqual(self.plan()["mode"], "restore")
        self.assertFalse(self.writes)
        first = self.plan()
        self.invoke(position=[123, 123, 123])
        self.assertEqual(self.writes, ["G10L20P1X0Y0Z2.0000"])
        self.assertEqual(self.sd.phase, "waiting")
        self.assertEqual(self.sd.status()["finished"], 2)
        self.assertEqual(self.sd.status()["file"], "NEXT.NC")
        self.assertEqual(self.sd.data["passes"], saved["passes"])
        self.assertEqual(self.sd.data["receipt"], dict(mapId="map",xyOffset=[0,0]))
        self.assertIsNone(self.cnc.journal.receipt("job"))
        self.assertEqual(self.sd.data["offset"], [0,0,-2])
        self.assertEqual(self.cnc.project_datum["offset"], [0,0])
        self.assertFalse(self.cnc.surface.valid)
        self.cnc.port.write.assert_not_called()
        with self.assertRaises(ValueError):
            self.invoke(first)
        self.restore_service()
        self.assertEqual(self.sd.phase, "waiting")
        start = dict(confirmed=True,cycle_id="cycle",expected_file="FIRST.NC")
        with self.assertRaises(ValueError):
            self.sd.authorize(start)
        self.sd.authorize({**start, "expected_file":"NEXT.NC"})
        self.assertEqual(self.sd.phase,"between")
        self.cnc.port.write.assert_not_called()

    def test_no_recovery_without_attestation_or_on_arbitrary_stop(self):
        for key in ("fileComplete","xyVerified","gapVerified","confirmed","mapId","nextFile","file","cycle_id"):
            with self.assertRaises(ValueError):
                self.invoke(**{key:False})
        for change in (dict(seenFile=None),dict(fileFault="ALARM:1"),dict(retry=False),dict(phase="stop_unconfirmed")):
            self.sd.data = {**self.snapshot, **change}
            self.assertIsNone(self.plan())
        self.sd.data = copy.deepcopy(self.snapshot)
        self.sd.data["passes"][1]["stop"] = False
        self.assertIsNone(self.plan())
        self.sd.data = copy.deepcopy(self.snapshot)
        self.sd.data["cycle"]["stage"] = "drilling"
        self.assertIsNone(self.plan())
        self.sd.data = copy.deepcopy(self.snapshot)
        self.sd.data["finished"] = 1
        self.assertIsNone(self.plan())
        self.assertFalse(self.writes)

    def test_ordinary_reconnect_keeps_normal_confirmation(self):
        self.invoke()
        self.mpos = [OLD[i]+PARK[i] for i in range(3)]
        self.attach()
        self.assertTrue(self.sd.can_confirm_pass())
        self.assertIsNone(self.plan())
        self.assertFalse(self.writes)

    def test_mismatch_and_unverified_controller_never_write(self):
        self.invoke()
        self.attach()
        plan = self.plan()
        for change in (dict(mode="verify"),dict(witnessId="other"),dict(command_revision="wrong"),
                       dict(xyVerified=False),dict(gapVerified=False)):
            with self.assertRaises(ValueError):
                self.invoke(plan, **change)
        for key,value in (("modal","[GC:G54 G21 G90 G94 M3]"),("modal","[GC:G55 G21 G90 G94 M5]"),
                          ("mpos",[.5,0,0]), ("offset",[-1,0,0]), ("g92",[1,0,0]),
                          ("settings", ["$100=200" if v.startswith("$100=") else v for v in SETTINGS])):
            with self.subTest(key=key), patch.object(self,key,value), self.assertRaises(ValueError):
                self.report()
                self.invoke(plan)
        self.report()
        for key,value in (("state","Run"),("probe_triggered",True),("sdFile","OTHER.NC")):
            with patch.dict(self.cnc.report,{key:value}),self.assertRaises(ValueError):
                self.invoke(plan)
        self.cnc.report_time = time.monotonic() - 3
        with self.assertRaises(ValueError):
            self.invoke(plan)
        self.assertFalse(self.writes)

    def test_alarm_and_resumed_operation_discard_witness(self):
        self.invoke()
        self.attach()
        self.cnc.report.update(state="Run",sdFile="FIRST.NC")
        self.sd.tick()
        self.assertIsNone(self.sd.data.get("parkWitness"))
        self.assertIsNone(self.plan())
        self.assertFalse(self.writes)

    def test_timeout_after_write_only_permits_readback_even_after_restart(self):
        self.invoke()
        self.attach()
        self.fail_ack = True
        with self.assertRaises(RuntimeError):
            self.invoke()
        self.assertEqual(self.sd.data["finished"],0)
        self.assertEqual(self.plan()["mode"],"pending")
        self.restore_service()
        self.attach()
        self.assertEqual(self.plan()["mode"], "verify")
        self.invoke()
        self.assertEqual(self.sd.phase,"waiting")
        self.assertEqual(len(self.writes),1)

    def test_confirmed_waiting_file_is_not_counted_twice(self):
        self.sd.change("reconnecting", reconnectFrom="waiting", finished=1, lastConfirmedAt=time.time())
        self.invoke()
        self.attach()
        self.assertEqual(self.sd.phase,"review")
        self.invoke()
        self.assertEqual(self.sd.data["finished"],1)
        self.assertEqual(self.sd.status()["file"],"NEXT.NC")
        self.assertEqual(self.sd.phase,"waiting")

    def test_fresh_alarm_or_stop_invalidates_offline_confirmation(self):
        self.invoke()
        self.attach()
        self.sd.observe("ALARM:1")
        self.sd.tick()
        self.assertIsNone(self.plan())
        self.assertIsNone(self.sd.data.get("parkWitness"))
        self.assertFalse(self.writes)

    def test_bad_readback_cannot_advance(self):
        self.invoke()
        self.attach()
        def bad(cmd):
            result = self.command(cmd)
            if cmd.startswith("G10"):
                self.offset = [0,0,-3]
            return result
        self.cnc._line.side_effect = bad
        for _ in range(2):
            with self.assertRaises(ValueError):
                self.invoke()
        self.assertEqual(len(self.writes),1)
        self.assertEqual(self.sd.phase,"review")
        self.assertEqual(self.sd.data["finished"],0)
        self.assertFalse(self.sd.can_confirm_pass())
