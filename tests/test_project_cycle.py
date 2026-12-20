"""Real controller/probe/sender state machines; fake serial and fake CAM only."""
import copy
import time
import unittest
from unittest.mock import Mock, patch
from controller_fixture import Controller
from monitor.cam import write_json
from monitor.cnc import ReplyTimeout
from monitor.compensation import height_at
from monitor.jobs import WORD
from monitor.pass_parking import parking
from monitor.pcb_projects import PcbProjects
from monitor.sd_project import SdProject
import test_pcb_projects as fixtures
from test_probes import Port

class ProjectCycleTests(unittest.TestCase):
    def setUp(self):
        fixture=fixtures.PcbProjectTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        self.fixture=fixture
        self.cnc=Controller();self.cnc.port=Port();self.cnc.info=['$6=1','$13=0']
        self.cnc._accept_status('<Idle|MPos:0,0,6|WCO:0,0,5|Pn:P>')
        self.cnc._accept_status('<Idle|MPos:0,0,6|WCO:0,0,5>')
        self.isolation=self.cnc.calibration.profiles.create({'source':'manual','name':'Fixture',
            'tip':.1,'angle':30,'feed':60,'plunge':5,'power':300,'depth':.08,
            'samples':[{'depth':.08,'width':1,'measured_width':.8}]})
        self.cnc.process_profiles=fixture.profiles
        fixture.cam.current=None
        def program(identity,active,filename):
            kind=fixture.cam.get(identity)['report']['sequence'][0]['kind']
            depth=self.isolation['depth'] if kind=='isolation' else 1.8
            feed=self.isolation['conditions']['feed'] if kind=='isolation' else 17
            plunge=self.isolation['conditions']['plunge'] if kind=='isolation' else 17
            power=self.isolation['conditions']['power'] if kind=='isolation' else 1000
            tag=f"; BARK_BEETLE_PROFILE {self.isolation['id']} {self.isolation['fingerprint']}\n" if kind=='isolation' else ''
            return {'name':'fixture.nc','content':tag+f'G21 G90 G94 G54\nG0 Z3\nG0 X0 Y0\nM3 S{power}\nG1 Z-{depth} F{plunge}\nG1 X10 Y0 F{feed}\nG1 X10 Y10\nG1 X0 Y10\nG0 Z3\nM5\nM30'}
        fixture.cam.program=program
        self.store=PcbProjects(fixture.root/'real-projects',fixture.library,fixture.cam,fixture.profiles,fixture.progress,self.cnc)
        self.run=self.store.create_setup({'packageId':fixture.package['id']})
        self.cnc.project_datum={'id':'fixture-datum','setupId':self.run['id'],'offset':[0,0]}
        self.status_patch=patch.object(self.cnc,'_status');self.status_patch.start();self.addCleanup(self.status_patch.stop)
        def line(command):
            if command=='$#':return ['[G54:'+','.join(str(v) for v in self.cnc.offset)+']','[G92:0,0,0]','[TLO:0]']
            return ['[GC:G0 G54 G21 G90 G94 M5]']
        self.line_patch=patch.object(self.cnc,'_line',side_effect=line);self.line_patch.start();self.addCleanup(self.line_patch.stop)

    def request(self,kind='isolation',**extra):
        profile={'isolation':self.isolation,'drilling':self.fixture.drill,'outline':self.fixture.outline}[kind]
        return {'setupId':self.run['id'],'stage':kind,'thicknessMm':1.6,'profileId':profile['id'],
            'fingerprint':profile['fingerprint'],'confirmed':True,'fixed_probe':True,
            'position':self.cnc.report['position'][:],'columns':3,'rows':3,'distance':1.4,'feed':20,**extra}

    def test_project_runs_without_panels_and_accepts_explicit_controls(self):
        for transport in ("wifi", "usb"):
            with self.subTest(transport=transport):
                self.setUp()
                self.cnc.transport = transport
                started = self.store.execute(self.request())
                self.wait_phase("probing")
                self.complete_probe()
                future = time.monotonic() + 30
                with patch("time.monotonic", return_value=future):
                    self.cnc.report_time = future
                    self.cnc.project_cycle.tick(self.cnc)
                    self.cnc.jobs.tick(self.cnc)
                status = self.cnc.status()
                self.assertEqual(status["project_cycle"]["id"], started["cycle"]["id"])
                self.assertEqual(status["job"]["state"], "running")
                self.assertNotIn(b"!", self.cnc.port.writes)
                before = self.cnc.port.writes[:]
                self.cnc.panel_action("panel_heartbeat", {"operation":"legacy"})
                self.assertEqual(self.cnc.port.writes, before)
                self.cnc.panel_action("job_pause", {"job_id":self.cnc.jobs.job_id,
                                                   "command_revision":self.cnc.command_revision})
                self.cnc.port.receive += b"<Hold:0|MPos:0,0,8|WCO:0,0,5>\n"
                self.cnc.jobs.tick(self.cnc)
                self.assertEqual(self.cnc.jobs.state, "paused")
                revision = self.cnc.command_revision
                resume = {"job_id":self.cnc.jobs.job_id, "confirmed":True, "command_revision":revision}
                self.cnc.panel_action("job_resume", resume)
                with self.assertRaisesRegex(ValueError, "Stan panelu"):
                    self.cnc.panel_action("job_resume", resume)
                self.cnc.panel_action("project_cycle_stop", {"command_revision":revision})
                self.cnc.jobs.tick(self.cnc)
                self.assertEqual(self.cnc.jobs.state, "stopped")
                self.assertTrue(self.cnc.status()["project_recovery"])

    def test_project_stale_machine_status_still_aborts_probe(self):
        self.cnc.transport = "wifi"
        self.store.execute(self.request())
        self.wait_phase("probing")
        self.cnc.report_time = time.monotonic() - 4
        self.cnc.surface.tick(self.cnc)
        self.assertFalse(self.cnc.surface.valid)
        self.assertFalse(self.cnc.surface.active())
        self.assertFalse(self.cnc.jobs.active())

    def test_workspace_restores_and_rejects_stale_edits_and_stage_starts(self):
        self.cnc.transport = "wifi"
        initial = self.store.workspace_status()
        request = {"revision":initial["revision"], "changes":{"packageId":self.fixture.package["id"]}}
        selected = self.store.update_workspace(request)
        with self.assertRaises(ValueError):
            self.store.update_workspace(request)
        edited = self.store.update_workspace({"revision":selected["revision"], "changes":{
            "stage":"drilling", "thicknessMm":1.6, "profileId":self.fixture.drill["id"], "rows":7}})
        restored = PcbProjects(self.store.root,self.fixture.library,self.fixture.cam,self.fixture.profiles,
                               self.fixture.progress,self.cnc)
        self.assertEqual(restored.workspace_status(), edited)
        self.cnc.project_datum.update(setupId=edited["setupId"])
        start = self.request("drilling", setupId=edited["setupId"], workspace_revision=edited["revision"],
                             command_revision=self.cnc.command_revision)
        with self.assertRaisesRegex(ValueError, "Projekt lub etap"):
            self.store.panel_request("execute",{**start,"stage":"outline"})
        self.store.panel_request("execute",start)
        with self.assertRaisesRegex(ValueError, "Stan panelu"):
            self.store.panel_request("execute",start)
        self.wait_phase("probing")

    def test_workspace_restart_and_close_create_new_boards_without_touching_history(self):
        package = self.fixture.package["id"]

        def change(**changes):
            return self.store.update_workspace({
                "revision": self.store.workspace_status()["revision"], "changes": changes,
            })

        selected = change(packageId=package)
        change(thicknessMm=1.6, stage="outline", delivery="sd")
        self.cnc.project_datum.update(setupId=selected["setupId"])
        previous = self.store.read(selected["setupId"])
        previous["stages"]["isolation"] = "previous-cam"
        write_json(self.store.filename(previous["id"]), previous)
        change(manual={"step": 1})
        writes = self.cnc.port.writes[:]

        restarted = change(newStock=True)
        self.assertNotEqual(restarted["setupId"], selected["setupId"])
        self.assertEqual(restarted["stage"], "isolation")
        self.assertEqual(restarted["thicknessMm"], 1.6)
        self.assertEqual(restarted["delivery"], "sd")
        current = self.store.state(self.store.read(restarted["setupId"]))
        self.assertFalse(current["xyReady"])
        self.assertEqual(current["stageStates"], {})
        self.assertEqual(self.store.read(previous["id"]), previous)

        closed = change(closeProject=True)
        self.assertIsNone(closed["packageId"])
        self.assertIsNone(closed["setupId"])
        self.assertEqual(closed["manual"]["step"], 1)
        restored = PcbProjects(self.store.root, self.fixture.library, self.fixture.cam,
                               self.fixture.profiles, self.fixture.progress, self.cnc)
        self.assertEqual(restored.workspace_status(), closed)
        reopened = restored.update_workspace({"revision": closed["revision"], "changes": {"packageId": package}})
        self.assertNotIn(reopened["setupId"], (selected["setupId"], restarted["setupId"]))
        self.assertEqual(reopened["thicknessMm"], 1.6)
        self.assertEqual(reopened["delivery"], "sd")
        self.assertEqual(self.store.read(previous["id"]), previous)
        self.assertEqual(self.cnc.port.writes, writes)

    def test_workspace_rejects_lifecycle_actions_without_idle(self):
        initial = self.store.workspace_status()
        selected = self.store.update_workspace({
            "revision": initial["revision"], "changes": {"packageId": self.fixture.package["id"]},
        })
        self.cnc._accept_status("<Jog|MPos:0,0,6|WCO:0,0,5>")
        for action in ("newStock", "closeProject"):
            with self.assertRaisesRegex(ValueError, "bezczynna"):
                self.store.update_workspace({"revision": selected["revision"], "changes": {action: True}})
        self.assertEqual(self.store.workspace_status(), selected)

    def wait_phase(self,expected):
        for _ in range(100):
            with self.cnc.lock:
                record=self.cnc.project_cycle.status()
                if record['phase']==expected:return record
                if not record['active']:self.fail(str(record))
            time.sleep(.01)
        self.fail(str(self.cnc.project_cycle.status()))

    def receive(self,value):
        self.cnc.port.receive+=value.encode();self.cnc.last_probe.tick(self.cnc)

    def complete_probe(self, parking_height=0):
        scan=self.cnc.last_probe
        x,y=scan.reference_xy if scan is self.cnc.surface else (0,0)
        self.receive(f'[PRB:{x},{y},5:1]\nok\n<Idle|MPos:{x},{y},4.998|Pn:P>\n')
        travel_z=5+scan.clearance if scan is self.cnc.surface else 6
        self.receive(f'ok\nok\n<Idle|MPos:{x},{y},{travel_z}|WCO:0,0,5>\n')
        if scan is self.cnc.surface:
            for point in scan.points:
                x,y=point['x'],point['y']
                self.receive(f'ok\n<Idle|MPos:{x},{y},{travel_z}|WCO:0,0,5>\n')
                if travel_z>6:
                    self.receive(f'ok\n<Idle|MPos:{x},{y},6>\n')
                z = 5 + (parking_height if point.get("parking") else 0)
                self.receive(f'[PRB:{x},{y},{z}:1]\nok\n<Idle|MPos:{x},{y},{z-.002}|Pn:P>\n')
                self.receive(f'ok\n<Idle|MPos:{x},{y},{travel_z}|WCO:0,0,5>\n')
        self.assertEqual(scan.state,'completed')

    def test_execute_prepares_then_maps_then_queues_one_compensated_cut(self):
        self.cnc.action('probe_settings_save',{
            'revision':self.cnc.probe_settings.status()['revision'],
            'max_descent_mm':10,'xy_feed_mm_min':85,'travel_clearance_mm':4,
            'z_feed_mm_min':30,
        })
        result=self.store.execute(self.request())
        self.wait_phase('probing')
        self.assertEqual(self.cnc.surface.columns,3)
        self.assertNotIn('lease',self.cnc.status()['project_cycle'])
        self.assertEqual(result["cycle"]["phase"], "preparing")
        self.complete_probe();self.cnc.project_cycle.tick(self.cnc)
        self.assertEqual(self.cnc.project_cycle.record['phase'],'cutting')
        self.assertTrue(self.cnc.jobs.active());self.assertTrue(self.cnc.jobs.status()['compensated'])
        self.assertIn(b'G0Z4\n',self.cnc.port.writes)
        codes=[row['code'] for row in self.cnc.jobs.execution['lines']]
        travel=codes.index('G1X0Y0F85')
        self.assertTrue(any(code=='G0Z4.0000' for code in codes[:travel]))
        feeds={float(value) for code in codes for letter,value in WORD.findall(code) if letter=='F'}
        self.assertEqual(feeds,{5,60,85})
        source_flow=copy.deepcopy(self.cnc.jobs.program['pcb_flow'])
        self.assertEqual(self.cnc.jobs.status()['pcb_flow'],source_flow)
        self.assertIsNot(self.cnc.jobs.execution['pcb_flow'],self.cnc.jobs.program['pcb_flow'])
        run=self.store.read(self.run['id'])
        stage=self.store.state(run)['stageStates']['isolation']
        self.assertTrue(stage['loaded']);self.assertTrue(stage['zReady'])
        job=self.cnc.jobs.job_id;self.cnc.project_cycle.tick(self.cnc)
        self.assertEqual(self.cnc.jobs.job_id,job)
        self.cnc.jobs.state='completed';self.cnc.project_cycle.tick(self.cnc)
        self.assertEqual(self.cnc.project_cycle.record['phase'],'completed')
        stage=self.store.state(run)['stageStates']['isolation']
        self.assertTrue(stage['done'])
        self.assertFalse(stage['loaded'])

    def prepare_sd_file(self):
        self.cnc.transport = "wifi"
        result = self.store.execute(self.request(delivery="sd"))
        self.wait_phase("probing")
        self.complete_probe()
        self.cnc.project_cycle.tick(self.cnc)
        sd = self.cnc.sd
        self.assertEqual(sd.phase, "parking")
        for position in ("0,10,8", "0,0,8", "0,0,7"):
            with patch("time.monotonic", return_value=sd.command_at + .01):
                self.cnc._accept_status(f"<Idle|MPos:{position}|WCO:0,0,5>")
                sd.tick()
        self.assertEqual(sd.phase, "ready")
        original = self.cnc.port
        self.assertFalse(any(b"SD/Run" in line for line in original.writes))
        payload = {"confirmed": True, "cycle_id": result["cycle"]["id"],
                   "command_revision": self.cnc.command_revision}
        return sd, original, payload

    def start_inset_grid(self, reference=(-1, -2), delivery="sd"):
        make_program = self.fixture.cam.program

        def inset_program(*args):
            program = make_program(*args)
            program["content"] = (program["content"]
                .replace("X10 ", "X47.58625 ").replace("Y10", "Y27.58625")
                .replace("X0 ", "X0.4135 ").replace("Y0", "Y0.41375"))
            return program

        self.fixture.cam.program = inset_program
        self.cnc.transport = "wifi"
        self.cnc._accept_status(f"<Idle|MPos:{reference[0]},{reference[1]},6|WCO:0,0,5>")
        self.store.execute(self.request(delivery=delivery, columns=5, rows=4))
        self.wait_phase("probing")
        return self.cnc.surface

    def test_sd_measures_parking_before_inset_grid_and_waits_for_start(self):
        self.cnc.action("probe_settings_save", {
            "revision": self.cnc.probe_settings.status()["revision"],
            "max_descent_mm": 10, "xy_feed_mm_min": 100, "travel_clearance_mm": .6,
            "z_feed_mm_min": 20,
        })
        scan = self.start_inset_grid()
        self.assertEqual(scan.reference_xy, [-1, -2])
        self.assertEqual(scan.status()["total"], 21)
        self.assertEqual(scan.points[0], {"x": 0, "y": 0, "number": 1, "parking": True})
        self.assertEqual(scan.area, {"X": [.4135, 47.58625], "Y": [.41375, 27.58625]})
        self.complete_probe(parking_height=.125)
        self.assertEqual(scan.status()["completed"], 21)
        self.assertEqual(sum(b"G10" in cmd for cmd in self.cnc.port.writes), 1)
        self.assertEqual(height_at(scan, .4135, .41375), 0)
        with self.assertRaises(ValueError):
            height_at(scan, 0, 0)
        with self.assertRaises(ValueError):
            parking(scan, scan.probe_limits, (0, .1))
        self.cnc.project_cycle.tick(self.cnc)
        sd = self.cnc.sd
        self.assertEqual(sd.phase, "parking", self.cnc.project_cycle.status())
        self.assertEqual(sd.data["park"], [0, 0, 2.125])
        self.assertEqual(sd.data["passes"][-1]["end"], [0, 0, 17.125])
        self.assertIn("G0Z0.7250", sd.data["passes"][0]["content"])
        for position in (".4135,27.58625,7.125", "0,0,7.125", "0,0,7.125"):
            with patch("time.monotonic", return_value=sd.command_at + .01):
                self.cnc._accept_status(f"<Idle|MPos:{position}|WCO:0,0,5>")
                sd.tick()
        self.assertEqual(sd.phase, "ready")
        self.assertFalse(any(b"SD/Run" in cmd or b"M3" in cmd for cmd in self.cnc.port.writes))

    def test_parking_miss_stops_before_grid_and_sd(self):
        scan = self.start_inset_grid()
        self.receive("[PRB:-1,-2,5:1]\nok\n<Idle|MPos:-1,-2,4.998|Pn:P>\n")
        self.receive("ok\nok\n<Idle|MPos:-1,-2,8|WCO:0,0,5>\n")
        self.assertIn(b"G1X0.0000Y0.0000F100\n", self.cnc.port.writes)
        self.receive("ok\n<Idle|MPos:0,0,8|WCO:0,0,5>\n")
        self.receive("ok\n<Idle|MPos:0,0,6|WCO:0,0,5>\n")
        self.assertEqual(scan.attempt["phase"], "parking")
        self.assertLessEqual(scan.attempt["distanceMm"], 1.4 + 1e-9)
        self.assertIn(b"G90G38.3Z-0.4000F20\n", self.cnc.port.writes)
        self.receive("[PRB:0,0,4.6:0]\nok\n<Idle|MPos:0,0,4.6|WCO:0,0,5>\n")
        self.cnc.project_cycle.tick(self.cnc)
        self.assertEqual(self.cnc.project_cycle.record["phase"], "failed")
        self.assertFalse(scan.valid)
        self.assertEqual(scan.samples, [])
        self.assertIsNotNone(self.cnc.project_datum)
        self.assertFalse(self.cnc.port.closed)
        self.assertFalse(self.cnc.sd.active() or self.cnc.jobs.active())
        self.assertFalse(any(b"M3" in cmd or b"SD/Run" in cmd for cmd in self.cnc.port.writes))

    def test_inset_grid_reuses_reference_at_origin(self):
        scan = self.start_inset_grid(reference=(0, 0))
        self.assertEqual(len(scan.points), 20)
        self.complete_probe()
        self.cnc.project_cycle.tick(self.cnc)
        self.assertEqual(self.cnc.sd.data["park"], [0, 0, 2])

    def test_stream_without_stops_only_needs_tool_reference(self):
        scan = self.start_inset_grid(delivery="stream")
        self.assertEqual(len(scan.points), 20)
        self.complete_probe()
        self.cnc.project_cycle.tick(self.cnc)
        self.assertEqual(self.cnc.jobs.execution["tool_return"]["position"], [-1, -2, 17])

    def test_sd_parking_refreshes_idle_after_slow_preparation(self):
        self.cnc.transport = "wifi"
        self.store.execute(self.request(delivery="sd"))
        self.wait_phase("probing")
        self.complete_probe()
        original_save = self.cnc.journal.save_sd
        now = self.cnc.report_time

        def delayed_save(snapshot, receipt=None):
            nonlocal now
            original_save(snapshot, receipt)
            now += 2.02

        def read_status():
            self.cnc._accept_status("<Idle|MPos:0,10,6|WCO:0,0,5>")

        self.cnc._status.side_effect = read_status
        self.cnc._line.reset_mock()
        with patch("time.monotonic", side_effect=lambda: now), patch.object(
            self.cnc.journal, "save_sd", side_effect=delayed_save
        ):
            self.cnc.project_cycle.tick(self.cnc)

        self.assertEqual(self.cnc.sd.phase, "parking")
        self.assertEqual(self.cnc.report_time, now)
        self.cnc._line.assert_called_with("G0Z3.0000")
        self.assertFalse(any(b"SD/Run" in line for line in self.cnc.port.writes))

    def start_sd_file(self):
        sd, original, payload = self.prepare_sd_file()
        self.cnc.panel_action("project_sd_start", payload)
        self.assertEqual(sd.phase, "between")
        with patch.object(self.cnc.pass_motion, "apply"), patch(
                "monitor.sd_project.upload_pass") as upload:
            sd.tick()
            sd.transfer.result(timeout=3)
            sd.tick()
        name = sd.status()["file"]
        upload.assert_called_once()
        self.assertEqual(original.writes.count(f"$SD/Run=/{name}\n".encode()), 1)
        return sd, original, name

    def test_sd_rechecks_saved_z_after_timeout_before_upload_without_starting_file(self):
        sd, original, payload = self.prepare_sd_file()
        self.cnc.panel_action("project_sd_start", payload)
        with patch.object(self.cnc, "_line", side_effect=ReplyTimeout("Wi-Fi lost")):
            sd.tick()
        self.assertTrue(original.closed)
        self.assertEqual(sd.phase, "reconnecting")
        self.assertTrue(self.cnc.surface.valid)
        self.assertIsNotNone(self.cnc.tcp_retry_at)
        self.assertFalse(any(b"SD/Run" in line for line in original.writes))

        with patch("monitor.cnc.GrblTcp", side_effect=OSError("offline")):
            for _ in range(12):
                self.cnc.tcp_retry_at = time.monotonic() - 1
                self.cnc.tick_tcp_retry()
        self.assertIsNotNone(self.cnc.tcp_retry_at)
        self.status_patch.stop()
        attached = Port()
        self.cnc._status = lambda **_: self.cnc._accept_status("<Idle|MPos:0,0,7|WCO:0,0,5>")
        with patch("monitor.cnc.GrblTcp", return_value=attached), patch(
                "monitor.sd_project.upload_pass") as upload:
            self.cnc.tcp_retry_at = time.monotonic() - 1
            self.cnc.tick_tcp_retry()
            sd.tick()
            sd.tick()
        self.assertEqual(sd.phase, "ready")
        self.assertEqual(sd.status()["finished"], 0)
        self.assertFalse(any(b"SD/Run" in line for line in attached.writes))
        upload.assert_not_called()

    def test_sd_reconnected_preflight_stays_blocked_if_park_position_changed(self):
        sd, _, _ = self.prepare_sd_file()
        self.cnc._close("Wi-Fi lost", link_failure=True)
        self.status_patch.stop()
        self.cnc._status = lambda **_: self.cnc._accept_status("<Idle|MPos:0,1,7|WCO:0,0,5>")
        with patch("monitor.cnc.GrblTcp", return_value=Port()):
            self.cnc.tcp_retry_at = time.monotonic() - 1
            self.cnc.tick_tcp_retry()
        sd.tick()
        self.assertEqual(sd.phase, "review")
        self.assertIn("pozycji parkowania", sd.status()["error"])

    def test_sd_reconnects_to_the_existing_file_without_resending_start(self):
        sd, original, name = self.start_sd_file()
        self.cnc._close("Wi-Fi lost", link_failure=True)
        self.assertEqual(sd.phase, "running")
        self.assertTrue(self.cnc.surface.valid)
        self.assertNotIn(b"!\x18", original.writes)
        with patch("monitor.cnc.GrblTcp", side_effect=OSError("offline")):
            for _ in range(12):
                self.cnc.tcp_retry_at = time.monotonic() - 1
                self.cnc.tick_tcp_retry()
        self.assertEqual(self.cnc.tcp_attempt, 12)
        self.assertIsNotNone(self.cnc.tcp_retry_at)

        attached = Port()
        self.status_patch.stop()
        self.cnc._status = lambda **_: self.cnc._accept_status(
            f"<Run|MPos:1,1,6|WCO:0,0,5|SD:45.50,/{name}>")
        with patch("monitor.cnc.GrblTcp", return_value=attached):
            self.cnc.tcp_retry_at = time.monotonic() - 1
            self.cnc.tick_tcp_retry()
        self.cnc.sd.tick()
        self.assertEqual(sd.status()["percentRead"], 45.5)
        self.assertEqual(attached.writes, [])
        self.cnc._status = lambda **_: self.cnc._accept_status("<Idle|MPos:0,0,22|WCO:0,0,5>")
        self.cnc._status()
        sd.tick()
        self.assertEqual(sd.status()["finished"], 0)
        sd.observe("SD Print Finish!")
        sd.tick()
        self.assertEqual(sd.phase, "completed")
        self.assertEqual(sd.status()["finished"], 1)
        self.assertEqual(self.cnc.project_datum["toolChange"]["position"], [0, 0, 17])
        self.assertTrue(self.store.state(self.store.read(self.run["id"]))["stageStates"]["isolation"]["done"])

    def test_sd_finish_survives_timeout_during_verification_and_reconnect(self):
        sd, original, name = self.start_sd_file()
        sd.observe("SD Print Finish!")
        signal = self.cnc.journal.restore_sd()["finishSignal"]
        self.assertEqual(signal, {"index": 0, "file": name, "time": sd.status()["finishSignalAt"]})
        self.cnc._accept_status("<Idle|MPos:0,0,22|WCO:0,0,5>")
        with patch.object(self.cnc, "_line", side_effect=ReplyTimeout("Wi-Fi lost")):
            sd.tick()
        self.assertTrue(original.closed)
        self.assertEqual(sd.phase, "running")
        self.assertEqual(self.cnc.journal.restore_sd()["finishSignal"], signal)

        self.status_patch.stop()
        attached = Port()
        attached.readline = Mock(side_effect=[
            b"Grbl 1.1h ['$' for help]\r\n",
            b"<Idle|MPos:0,0,22>\r\n",
            b"<Idle|MPos:0,0,22|WCO:0,0,5>\r\n",
            b"<Idle|MPos:0,0,22>\r\n",
        ])
        with patch("monitor.cnc.GrblTcp", return_value=attached):
            self.cnc.tcp_retry_at = time.monotonic() - 1
            self.cnc.tick_tcp_retry()
        sd.tick()
        self.assertIsNone(self.cnc.report["position"])
        self.assertEqual(sd.status()["finished"], 0)
        self.cnc._status()
        sd.tick()
        self.assertEqual(sd.phase, "completed")
        self.assertEqual(sd.status()["finished"], 1)
        self.assertIsNone(self.cnc.journal.restore_sd()["finishSignal"])
        self.assertEqual(attached.writes, [b"?", b"?", b"?"])

    def test_sd_finish_can_be_verified_after_service_restart(self):
        sd, _, _ = self.start_sd_file()
        sd.observe("SD Print Finish!")
        # A fresh service has its persistent journal, without a live map or datum.
        restored = SdProject(self.cnc, sd.host)
        self.cnc.sd = restored
        self.cnc.project_datum = None
        self.cnc.surface.valid = False
        self.cnc._accept_status("<Idle|MPos:0,0,22|WCO:0,0,5>")
        restored.tick()
        self.assertEqual(restored.phase, "completed")
        self.assertEqual(restored.status()["finished"], 1)

    def test_sd_park_without_finish_signal_stays_unconfirmed(self):
        sd, _, name = self.start_sd_file()
        self.cnc._accept_status(f"<Run|MPos:1,1,6|WCO:0,0,5|SD:45.50,/{name}>")
        sd.tick()
        self.cnc._accept_status("<Idle|MPos:0,0,22|WCO:0,0,5>")
        sd.observe("Grbl 1.1h ['$' for help]", starting=True)
        sd.reattached(self.cnc.report)
        sd.tick()
        self.assertEqual(sd.phase, "running")
        sd.deadline = time.monotonic() - 1
        sd.tick()
        self.assertEqual(sd.phase, "review")
        self.assertEqual(sd.status()["finished"], 0)
        self.assertTrue(sd.status()["canConfirmPass"])
        self.assertIsNone(self.cnc.journal.receipt(self.cnc.jobs.job_id))

    def test_sd_confirmed_event_does_not_override_wrong_position(self):
        sd, _, _ = self.start_sd_file()
        sd.observe("SD Print Finish!")
        self.cnc._accept_status("<Idle|MPos:0,4,7|WCO:0,0,5>")
        sd.tick()
        self.assertEqual(sd.phase, "review")
        self.assertEqual(sd.status()["finished"], 0)
        self.assertIn("pozycji parkowania", sd.status()["error"])

    def test_sd_alarm_after_finish_signal_survives_service_restart(self):
        sd, _, _ = self.start_sd_file()
        sd.observe("SD Print Finish!")
        sd.observe("ALARM:1", starting=True)
        restored = SdProject(self.cnc, sd.host)
        self.cnc.sd = restored
        self.cnc._accept_status("<Idle|MPos:0,0,7|WCO:0,0,5>")
        restored.tick()
        self.assertEqual(restored.phase, "review")
        self.assertEqual(restored.status()["finished"], 0)
        self.assertEqual(restored.status()["error"], "ALARM:1")

    def test_sd_stop_offline_cancels_retry_without_claiming_a_machine_stop(self):
        self.cnc.transport = "wifi"
        self.store.execute(self.request(delivery="sd"))
        self.wait_phase("probing")
        self.complete_probe()
        self.cnc.project_cycle.tick(self.cnc)
        self.cnc.sd.change("running")
        self.cnc._close("Wi-Fi lost", link_failure=True)
        result = self.cnc.action("project_cycle_stop", {})
        self.assertEqual(result["phase"], "stop_unconfirmed")
        self.assertIsNone(self.cnc.tcp_retry_at)
        self.assertFalse(result["retryEnabled"])
        self.assertTrue(result["active"])
        self.assertEqual(result["finished"], 0)

    def reach_tool_return(self):
        self.cnc._accept_status('<Idle|MPos:2,3,6|WCO:0,0,5>')
        self.store.execute(self.request())
        self.wait_phase('probing')
        self.complete_probe()
        self.cnc.project_cycle.tick(self.cnc)
        runner = self.cnc.jobs
        for _ in runner.execution["lines"]:
            runner.tick(self.cnc)
            if runner.tool_returning:
                self.assertEqual(runner.state, "draining")
                return runner
            self.assertIsNotNone(runner.pending)
            self.cnc.port.receive += b"ok\n"
        self.fail("The sender did not reach the return boundary.")

    def test_return_waits_for_idle_and_verified_lift_before_xy(self):
        runner = self.reach_tool_return()
        port = self.cnc.port
        self.assertEqual(self.cnc.project_datum["referenceXY"], [2, 3])
        self.assertIn(b"M5\n", port.writes)
        xy = b"G1X2.0000Y3.0000F100\n"
        start = len(port.writes)
        port.receive += b"<Run|MPos:0,10,6|WCO:0,0,5>\n"
        runner.tick(self.cnc)
        self.assertEqual(runner.state, "draining")
        self.assertNotIn(b"G0Z3.0000\n", port.writes[start:])
        port.receive += b"<Idle|MPos:0,10,6|WCO:0,0,5>\n"
        runner.tick(self.cnc)
        runner.tick(self.cnc)
        self.assertEqual(port.writes[-1], b"G0Z3.0000\n")
        port.receive += b"ok\n<Run|MPos:0,10,7|WCO:0,0,5>\n"
        runner.tick(self.cnc)
        self.assertNotIn(xy, port.writes)
        port.receive += b"<Idle|MPos:0,10,8|WCO:0,0,5>\n"
        runner.tick(self.cnc)
        runner.tick(self.cnc)
        self.assertEqual(port.writes[-1], xy)
        port.receive += b"ok\n"
        runner.tick(self.cnc)
        self.assertNotEqual(port.writes[-1], b"G0Z17.0000\n")
        port.receive += b"<Idle|MPos:2,3,8|WCO:0,0,5>\n"
        runner.tick(self.cnc)
        runner.tick(self.cnc)
        self.assertEqual(port.writes[-1], b"G0Z17.0000\n")
        port.receive += b"ok\n"
        runner.tick(self.cnc)
        self.assertEqual(port.writes[-1], b"M30\n")
        port.receive += b"ok\n"
        runner.tick(self.cnc)
        self.assertFalse(runner.status()["tool_returned"])
        port.receive += b"<Idle|MPos:2,3,22|WCO:0,0,5>\n"
        runner.tick(self.cnc)
        self.cnc.project_cycle.tick(self.cnc)
        self.assertTrue(runner.status()["tool_returned"])
        self.assertEqual(self.cnc.project_cycle.status()["phase"], "completed")
        self.assertEqual(self.cnc.project_datum["toolChange"]["position"], [2, 3, 17])

    def test_stage_start_lowers_then_probes_and_sd_waits_for_machining(self):
        setup = self.store.update_workspace({
            "revision": self.store.workspace_status()["revision"],
            "changes": {"packageId": self.fixture.package["id"]},
        })
        workspace = self.store.update_workspace({"revision": setup["revision"], "changes": {"stage": "drilling"}})
        self.cnc.project_datum.update(setupId=workspace["setupId"], referenceXY=[2, 3],
                                     toolChange={"id": "park", "position": [2, 3, 17],
                                                 "offset": [0, 0, 5], "dropMm": 10})
        self.cnc.transport = "wifi"
        self.cnc._accept_status("<Idle|MPos:2,3,22|WCO:0,0,5>")
        request = self.request("drilling", setupId=workspace["setupId"], delivery="sd", distance=10,
                               tool_change_id="park", workspace_revision=workspace["revision"],
                               command_revision=self.cnc.command_revision)
        with self.assertRaisesRegex(ValueError, "potwierdź prześwit"):
            self.store.execute(self.request("drilling", setupId=workspace["setupId"]))
        with self.assertRaisesRegex(ValueError, "Projekt lub etap"):
            self.store.panel_request("execute", {**request, "stage": "outline"})
        self.cnc._line.reset_mock()
        self.store.panel_request("execute", request)
        self.wait_phase("tool_lowering")
        self.assertEqual([call.args[0] for call in self.cnc._line.call_args_list
                          if call.args[0].startswith("$J")], ["$J=G91 G21 Z-10 F300"])
        self.assertFalse(self.cnc.surface.active())
        sent = self.cnc.project_cycle.lowering["sent"]
        with patch("time.monotonic", return_value=sent + .5):
            self.cnc._accept_status("<Jog|MPos:2,3,18|WCO:0,0,5>")
            self.cnc.project_cycle.tick(self.cnc)
        self.assertTrue(self.cnc.project_cycle.active())
        with patch("time.monotonic", return_value=sent + 2.5):
            self.cnc._accept_status("<Idle|MPos:2,3,12|WCO:0,0,5>")
            self.cnc.project_cycle.tick(self.cnc)
        self.assertEqual(self.cnc.project_cycle.status()["phase"], "probing")
        self.assertEqual(self.cnc.surface.attempt["start"], [2, 3, 7])
        self.assertEqual(self.cnc.surface.reference_xy, [2, 3])
        self.assertFalse(self.cnc.jobs.active())
        self.complete_probe()
        self.cnc.project_cycle.tick(self.cnc)
        sd = self.cnc.sd
        x, y = self.cnc.report["position"][:2]
        for position in (f"{x},{y},8", "0,0,8", "0,0,7"):
            with patch("time.monotonic", return_value=sd.command_at + .01):
                self.cnc._accept_status(f"<Idle|MPos:{position}|WCO:0,0,5>")
                sd.tick()
        self.assertEqual(sd.phase, "ready")
        self.assertFalse(any(b"SD/Run" in written for written in self.cnc.port.writes))

    def test_stop_cancels_the_tool_change_jog_without_resetting_coordinates(self):
        datum = self.cnc.project_datum
        datum["toolChange"] = {"id": "park", "position": [0, 0, 17], "offset": [0, 0, 5], "dropMm": 10}
        self.cnc._accept_status("<Idle|MPos:0,0,22|WCO:0,0,5>")
        self.store.execute(self.request("drilling", tool_change_id="park", distance=10))
        self.wait_phase("tool_lowering")
        sent = self.cnc.project_cycle.lowering["sent"]
        self.cnc.panel_action("job_stop", {})
        self.assertEqual(self.cnc.port.writes, [b"\x85"])
        self.assertEqual(self.cnc.project_cycle.status()["phase"], "stopped")
        self.assertEqual(self.cnc.project_datum["offset"], [0, 0])
        with patch("time.monotonic", return_value=sent + 2.5):
            self.cnc._accept_status("<Idle|MPos:0,0,12|WCO:0,0,5>")
            self.cnc.project_cycle.tick(self.cnc)
        self.assertFalse(self.cnc.surface.active())

    def test_stop_during_return_wait_does_not_send_new_movement(self):
        runner = self.reach_tool_return()
        port = self.cnc.port
        self.cnc.action("project_cycle_stop", {})
        start = len(port.writes)
        port.receive += b"<Idle|MPos:0,10,8|WCO:0,0,5>\n"
        runner.tick(self.cnc)
        self.assertEqual(port.writes[start:], [b"!\x18"])
        self.assertEqual(runner.state, "stopped")

    def test_return_aborts_if_the_lift_position_is_wrong(self):
        runner = self.reach_tool_return()
        port = self.cnc.port
        port.receive += b"<Idle|MPos:0,10,6|WCO:0,0,5>\n"
        runner.tick(self.cnc)
        runner.tick(self.cnc)
        self.assertEqual(port.writes[-1], b"G0Z3.0000\n")
        port.receive += b"ok\n"
        runner.tick(self.cnc)
        start = len(port.writes)
        port.receive += b"<Idle|MPos:0,10,7|WCO:0,0,5>\n"
        runner.tick(self.cnc)
        self.assertEqual(port.writes[start:], [b"!\x18"])
        self.assertEqual(runner.state, "failed")

    def test_tool_change_keeps_reference_xy_after_moving_only_z(self):
        self.cnc.project_datum["referenceXY"] = [2, 3]
        with self.assertRaisesRegex(ValueError, "punkt wymiany"):
            self.store.execute(self.request("drilling"))
        self.cnc._accept_status('<Idle|MPos:2,3,8|WCO:0,0,5>')
        self.store.execute(self.request("drilling", distance=4))
        self.wait_phase("probing")
        self.assertEqual(self.cnc.surface.reference_xy, [2, 3])
        self.complete_probe()
        self.cnc.project_cycle.tick(self.cnc)
        self.assertEqual(self.cnc.jobs.execution["tool_return"]["position"][:2], [2, 3])

    def test_marked_pass_parks_at_zero_and_requires_explicit_start(self):
        from monitor.isolation_recovery import checkpoint_execution
        self.cnc.transport = "wifi"
        self.isolation = self.cnc.calibration.profiles.update({
            **self.isolation["conditions"], "source": "settings", "profile_id": self.isolation["id"],
            "profile_fingerprint": self.isolation["fingerprint"],
            "cut_passes": [{"depth": .08, "feed": 60, "power": 300},
                           {"depth": .08, "feed": 85, "power": 350, "stop_before": True}],
        })
        make_program = self.fixture.cam.program

        def two_passes(*args):
            program = make_program(*args)
            lead, cut = program["content"].split("G0 X0 Y0", 1)
            cut = "G0 X0 Y0" + cut.removesuffix("M5\nM30").replace("S350", "S300").replace("F85", "F60")
            program["content"] = (lead + "; BARK_BEETLE_PASS isolation 1 0\n" + cut
                                  + "; BARK_BEETLE_PASS isolation 2 1\n"
                                  + cut.replace("S300", "S350").replace("F60", "F85")
                                  + "M5\nM30")
            return program

        self.fixture.cam.program = two_passes
        self.store.execute(self.request())
        self.wait_phase("probing")
        self.complete_probe()
        self.cnc.project_cycle.tick(self.cnc)
        runner = self.cnc.jobs
        self.assertTrue(runner.active(), self.cnc.project_cycle.status())
        index = next(i for i, line in enumerate(runner.execution["lines"]) if "park_pass" in line)
        self.assertEqual([line["code"] for line in runner.execution["lines"][index-4:index]],
                         ["G0Z3.0000", "M5", "G1X0.0000Y0.0000F100", "G0Z2.0000"])
        saved = self.cnc.isolation_recovery
        recovered = checkpoint_execution(saved["execution"], saved["tracks"], 1)
        self.assertEqual(sum("park_pass" in line for line in recovered["lines"]), 1)
        runner.pending = runner.acknowledged = index
        runner.pending_at = time.monotonic()
        self.cnc.port.receive += b"ok\n<Idle|MPos:0,0,7|WCO:0,0,5>\n"
        runner.tick(self.cnc)
        self.assertEqual(runner.state, "paused")
        self.assertEqual(runner.status()["parked_pass"], {"kind": "isolation", "number": 2})
        before = self.cnc.port.writes[:]
        runner.tick(self.cnc)
        self.assertEqual(before, self.cnc.port.writes)
        with self.assertRaises(ValueError):
            self.cnc.action("job_resume", {"job_id": runner.job_id, "confirmed": True})
        payload = {"job_id": runner.job_id, "confirmed": True, "pass_kind": "isolation", "pass_number": 2}
        with self.assertRaises(ValueError):
            self.cnc.action("job_pass_start", {**payload, "pass_number": 1})
        self.cnc.action("job_pass_start", payload)
        self.assertIsNone(runner.status()["parked_pass"])
        self.assertTrue(self.cnc.surface.valid)
        runner.tick(self.cnc)
        self.assertNotIn(b"~", self.cnc.port.writes)
        self.assertIn(b"G0Z3.0000\n", self.cnc.port.writes[len(before):])

    def test_tcp_recovery_counts_only_completed_tracks_and_reuses_the_exact_map(self):
        self.cnc.transport = "wifi"
        make_program = self.fixture.cam.program

        def two_tracks(*args):
            program = make_program(*args)
            program["content"] = program["content"].replace(
                "G0 Z3\nM5", "G0 Z3\nG0 X1 Y1\nG1 Z-0.08 F5\nG1 X3 Y1 F60\nG0 Z3\nM5")
            return program

        self.fixture.cam.program = two_tracks
        self.store.execute(self.request())
        self.wait_phase("probing")
        self.complete_probe()
        self.cnc.project_cycle.tick(self.cnc)
        runner = self.cnc.jobs
        lines = runner.execution["lines"]
        marker = next(i for i, line in enumerate(lines) if line.get("checkpoint") == 1)
        runner.pending, runner.acknowledged = marker, marker
        runner.pending_at = time.monotonic()
        self.cnc.port.receive += b"ok\n"
        runner.tick(self.cnc)
        self.assertEqual(runner.checkpoint, 0)
        self.assertIsNone(runner.pending)
        self.cnc.port.receive += b"<Run|MPos:0,10,8|WCO:0,0,5>\n"
        runner.tick(self.cnc)
        self.assertEqual(runner.checkpoint, 0)
        self.cnc.port.receive += b"<Idle|MPos:0,10,8|WCO:0,0,5>\n"
        runner.tick(self.cnc)
        self.assertEqual(runner.checkpoint, 1)
        self.assertIsNone(runner.pending)
        runner.tick(self.cnc)
        self.assertIsNotNone(runner.pending)
        map_id = self.cnc.surface.map_id
        with self.assertLogs(level="WARNING") as logs:
            runner.abort(self.cnc, "connection lost", failure="tcp")
        self.assertIn("completed_tracks=1", logs.output[0])
        self.assertTrue(self.cnc.status()["project_recovery"]["reason"])
        self.assertFalse(self.cnc.surface.valid)
        self.cnc.port = Port()
        self.cnc.transport = "wifi"
        self.cnc._accept_status("<Idle|MPos:0,10,9|WCO:0,0,5>")
        recovery = self.cnc.status()["project_recovery"]
        self.assertEqual(recovery["track"], 2)
        self.assertTrue(recovery["requiresReference"])
        self.assertEqual(recovery["point"], [1, 1])
        payload = {"recovery_id": recovery["id"], "confirmed": True}
        with self.assertRaisesRegex(ValueError, "odniesienie"):
            self.cnc.action("project_recover", payload)
        self.cnc._accept_status("<Idle|MPos:0,10,9|WCO:0,0,5.2>")
        with self.assertRaisesRegex(ValueError, "Zera"):
            self.cnc.action("project_recover", {**payload, "reference_verified": True})
        self.cnc._accept_status("<Idle|MPos:0,10,9|WCO:0,0,5>")
        result = self.cnc.action("project_recover", {**payload, "reference_verified": True})
        self.assertEqual(result["cycle"]["phase"], "cutting")
        self.assertTrue(self.cnc.surface.valid)
        self.assertEqual(self.cnc.surface.map_id, map_id)
        self.assertEqual(runner.execution["lines"][-len(lines[marker+1:]):], lines[marker+1:])
        self.assertEqual(self.cnc.port.writes, [])
        self.assertIsNone(self.cnc.status()["project_recovery"])
        runner.state = "completed"
        self.cnc.project_cycle.tick(self.cnc)
        self.assertTrue(self.store.state(self.store.read(self.run["id"]))["stageStates"]["isolation"]["done"])

    def test_automatic_tcp_resume_requires_opt_in_a_verified_boundary(self):
        self.cnc.transport = "wifi"
        saved_settings = self.cnc.action("probe_settings_save", {
            **self.cnc.probe_settings.status(), "tcp_auto_resume": True,
        })
        self.store.execute(self.request(probe_settings_revision=saved_settings["revision"]))
        self.wait_phase("probing")
        self.complete_probe()
        self.cnc.project_cycle.tick(self.cnc)
        self.cnc.jobs.checkpoint_idle = True
        self.cnc.jobs.abort(self.cnc, "TCP lost", failure="tcp")
        self.assertTrue(self.cnc.status()["project_recovery"]["autoPending"])

        def reconnect(transport):
            self.cnc.transport = transport
            self.cnc.port = Port()
            self.cnc._accept_status("<Idle|MPos:10,10,8|WCO:0,0,5>")

        self.cnc.tcp_retry_at = time.monotonic()-1
        with patch.object(self.cnc, "connect", side_effect=reconnect) as connect:
            self.cnc.tick_tcp_retry()
        connect.assert_called_once_with("wifi")
        self.assertEqual(self.cnc.tcp_events["resumes"], 1)
        self.assertEqual(self.cnc.jobs.state, "running")
        self.assertEqual(self.cnc.port.writes, [])

    def wifi_program(self, stage, *, transport="wifi"):
        make_program = self.fixture.cam.program
        def extra_unit(*args):
            program = make_program(*args)
            program["content"] = program["content"].replace("G0 Z3\nM5",
                "G0 Z3\nG0 X1 Y1\nG1 Z-0.08 F5\nG1 X3 Y1 F60\nG0 Z3\nM5")
            return program
        self.fixture.cam.program = extra_unit
        self.cnc.transport = transport
        self.cnc.probe_tested = False
        self.store.execute(self.request(stage))
        self.wait_phase("probing")
        self.complete_probe()
        self.cnc.project_cycle.tick(self.cnc)
        self.assertTrue(self.cnc.jobs.active(), self.cnc.project_cycle.status())

    def confirm_unit(self, number):
        runner = self.cnc.jobs
        line = next(i for i, row in enumerate(runner.execution["lines"]) if row.get("checkpoint") == number)
        runner.pending = runner.acknowledged = line
        runner.pending_at = time.monotonic()
        self.cnc.port.receive += b"ok\n<Run|MPos:0,0,8|WCO:0,0,5>\n"
        runner.tick(self.cnc)
        self.assertEqual(self.cnc.journal.restore()["finished"], number-1)
        self.cnc.port.receive += b"<Idle|MPos:0,0,8|WCO:0,0,5>\n"
        runner.tick(self.cnc)
        self.assertEqual(self.cnc.journal.restore()["finished"], number)

    def test_checkpoint_survives_restart_and_a_second_preamble_timeout(self):
        from monitor.cnc import Controller as RealController, ReplyTimeout
        self.wifi_program("isolation")
        self.confirm_unit(1)
        # Lose the host without an orderly abort or any new status poll.
        restarted = RealController(self.cnc.calibration.profile_path)
        status = restarted.status()
        self.assertFalse(status["connected"])
        self.assertEqual(status["project_recovery"]["finished"], 1)
        self.assertFalse(status["project_recovery"]["autoPending"])
        self.assertFalse(restarted.surface.valid)
        restarted.port, restarted.transport = Port(), "wifi"
        restarted.info = self.cnc.info[:]
        restarted._accept_status("<Idle|MPos:0,0,8|WCO:0,0,5>")
        request = {"recovery_id": status["project_recovery"]["id"], "confirmed": True, "reference_verified": True}
        with patch.object(restarted, "_status"), patch.object(restarted, "_line", self.cnc._line):
            restarted.action("project_recover", request)
        restarted.jobs.wait_motion, restarted.jobs.motion_idle = {}, True
        with patch.object(restarted.pass_motion, "apply", side_effect=ReplyTimeout("reply timeout")):
            restarted.jobs.tick(restarted)
        second = restarted.status()["project_recovery"]
        self.assertEqual(second["track"], 2)
        self.assertNotEqual(second["id"], request["recovery_id"])
        self.assertEqual(restarted.journal.restore()["finished"], 1)
        with self.assertRaises(ValueError):
            restarted.action("project_recovery_discard", request)
        # A USB connection never authorizes recovery of a Wi-Fi operation.
        restarted.port, restarted.transport = Port(), "usb"
        restarted._accept_status("<Idle|MPos:0,0,8|WCO:0,0,5>")
        self.assertIn("Wi-Fi", restarted.status()["project_recovery"]["reason"])
        self.assertFalse(restarted.port.writes)

    def test_discard_restored_checkpoint_offline_without_motion(self):
        from monitor.cnc import Controller as RealController
        self.wifi_program("isolation")
        self.confirm_unit(1)
        path = self.cnc.calibration.profile_path
        cnc = RealController(path)
        saved = cnc.status()["project_recovery"]
        for invalid in ({"confirmed":False, "recovery_id":saved["id"]},
                        {"confirmed":True, "recovery_id":"superseded"}):
            with self.assertRaises(ValueError):
                cnc.action("project_recovery_discard", invalid)
        self.assertEqual(cnc.journal.restore()["finished"], 1)
        cnc.action("project_recovery_discard", {"confirmed":True, "recovery_id":saved["id"]})
        self.assertIsNone(cnc.port)
        self.assertEqual(cnc.jobs.state, "empty")
        self.assertIsNone(cnc.status()["project_recovery"])
        self.assertIsNone(RealController(path).status()["project_recovery"])

    def test_usb_progress_survives_link_failure_and_restart(self):
        from monitor.cnc import Controller as RealController
        self.wifi_program("isolation", transport="usb")
        self.confirm_unit(1)
        self.cnc.jobs.abort(self.cnc, "Interruption over USB", failure="io")
        restored = RealController(self.cnc.calibration.profile_path)
        recovery = restored.status()["project_recovery"]
        self.assertEqual(recovery["finished"], 1)
        self.assertIn("USB", recovery["reason"])
        self.assertFalse(recovery["autoPending"])

    def test_drill_remeasurement_keeps_completed_holes_and_requires_separate_resume(self):
        self.wifi_program("drilling")
        self.confirm_unit(1)
        old = self.cnc.journal.restore()
        self.cnc.jobs.abort(self.cnc, "timeout", failure="tcp")
        self.cnc.port, self.cnc.transport = Port(), "wifi"
        self.cnc.info = ["$6=1", "$13=0"]
        self.cnc._accept_status("<Idle|MPos:0,0,6|WCO:0,0,4>")
        ready = self.cnc.status()["project_recovery"]
        self.assertIsNotNone(ready["reason"])
        self.assertIsNone(ready["remapReason"])
        options = {"confirmed": True, "reference_verified": True, "recovery_id": ready["id"]}
        self.cnc.action("project_recovery_measure", options)
        self.assertTrue(self.cnc.journal.restore()["needs_z"])
        self.complete_probe()
        self.cnc.project_cycle.tick(self.cnc)
        self.assertFalse(self.cnc.jobs.active())
        ready = self.cnc.status()["project_recovery"]
        self.assertIsNone(ready["reason"])
        self.assertEqual(ready["track"], 2)
        self.assertNotEqual(self.cnc.journal.restore()["map_id"], old["map_id"])
        self.cnc.action("project_recover", {**options, "recovery_id":ready["id"]})
        self.assertEqual(self.cnc.jobs.checkpoint, 1)
        self.assertEqual(self.cnc.project_cycle.record["stage"], "drilling")

    def test_idle_below_retract_height_never_advances_checkpoint(self):
        self.wifi_program("isolation")
        runner = self.cnc.jobs
        marker = next(i for i, line in enumerate(runner.execution["lines"]) if line.get("checkpoint") == 1)
        runner.pending = runner.acknowledged = marker
        runner.pending_at = time.monotonic()
        self.cnc.port.receive += b"ok\n<Idle|MPos:0,0,5|WCO:0,0,5>\n"
        runner.tick(self.cnc)
        self.assertEqual(runner.state, "failed")
        self.assertEqual(self.cnc.journal.restore()["finished"], 0)
        self.assertEqual(self.cnc.status()["project_recovery"]["track"], 1)

    def test_last_outline_retract_does_not_repeat_cut_and_receipt_survives_restart(self):
        self.wifi_program("outline")
        self.confirm_unit(1)
        self.confirm_unit(2)
        self.cnc.jobs.abort(self.cnc, "link lost", failure="tcp")
        self.cnc.port, self.cnc.transport = Port(), "wifi"
        self.cnc._accept_status("<Idle|MPos:0,0,8|WCO:0,0,5>")
        ready = self.cnc.status()["project_recovery"]
        self.assertTrue(ready["returnOnly"])
        self.cnc.action("project_recover", {"confirmed":True, "reference_verified":True, "recovery_id":ready["id"]})
        runner = self.cnc.jobs
        self.assertTrue(all(line["code"] in ("G21G90G94G54", "M5", "M30") for line in runner.execution["lines"]))
        for _ in range(12):
            runner.tick(self.cnc)
            if runner.pending is not None:
                self.cnc.port.receive += b"ok\n"
            if runner.state == "draining":
                self.cnc.port.receive += b"<Idle|MPos:0,0,8|WCO:0,0,5>\n"
        self.assertEqual(runner.state, "completed")
        self.assertIsNone(self.cnc.journal.restore())
        self.fixture.progress.session = "next-service"
        result = self.fixture.progress.read(runner.program["pcb_flow"]["id"], {"job": {}})
        self.assertEqual(result["completed"], [0])

    def test_drilling_runs_only_one_diameter_and_requires_another_explicit_start(self):
        self.cnc.transport = "usb"
        self.store.execute(self.request('drilling'));self.wait_phase('probing')
        self.assertIs(self.cnc.last_probe,self.cnc.surface)
        self.assertTrue(self.cnc.surface.mechanical)
        self.assertEqual(len(self.cnc.surface.points),4)
        self.complete_probe();self.cnc.project_cycle.tick(self.cnc)
        self.assertTrue(self.cnc.jobs.active())
        self.assertEqual(self.cnc.journal.restore()["transport"], "usb")
        self.confirm_unit(1)
        self.cnc.jobs.acknowledged = len(self.cnc.jobs.execution["lines"])
        self.cnc.finish_project_journal(self.cnc.jobs)
        self.cnc.jobs.state='completed';self.cnc.project_cycle.tick(self.cnc)
        state=self.store.state(self.store.read(self.run['id']))
        self.assertEqual(state['stageStates']['drilling']['index'],1)
        self.assertFalse(state['stageStates']['drilling']['done'])
        self.assertFalse(self.cnc.project_cycle.active())

    def test_measure_only_without_thickness_or_cam_never_starts_job(self):
        self.store.execute(self.request(),True);self.wait_phase('probing')
        self.assertEqual(self.fixture.cam.items,{})
        self.assertIsNone(self.store.read(self.run['id'])['thicknessMm'])
        self.complete_probe();self.cnc.project_cycle.tick(self.cnc)
        self.assertEqual(self.cnc.project_cycle.record['phase'],'measured')
        self.assertFalse(self.cnc.jobs.active());self.assertIsNone(self.cnc.surface.job_id)
        self.assertFalse(any(b'M3' in command for command in self.cnc.port.writes))

    def test_outline_uses_four_frame_corners_then_starts_mapped_cut(self):
        self.store.execute(self.request('outline'));self.wait_phase('probing')
        self.assertTrue(self.cnc.surface.mechanical)
        self.assertFalse(self.cnc.surface.perimeter)
        self.assertEqual(len(self.cnc.surface.points),4)
        self.complete_probe();self.cnc.project_cycle.tick(self.cnc)
        self.assertEqual(self.cnc.project_cycle.record['phase'],'cutting')
        self.assertTrue(self.cnc.jobs.status()['compensated'])
        self.assertNotIn("tool_return", self.cnc.jobs.execution)

    def test_outline_can_include_edge_midpoints(self):
        self.store.execute({**self.request('outline'), 'edgeMidpoints': True})
        self.wait_phase('probing')
        self.assertTrue(self.cnc.surface.perimeter)
        self.assertEqual(len(self.cnc.surface.points),8)
        self.complete_probe();self.cnc.project_cycle.tick(self.cnc)
        self.assertEqual(self.cnc.project_cycle.record['phase'],'cutting')
        self.assertTrue(self.cnc.jobs.status()['compensated'])

    def test_failed_cam_is_not_retried_or_allowed_to_probe(self):
        start=self.fixture.cam.start
        def fail(*args):
            item=start(*args);self.fixture.cam.items[item['id']].update(state='failed',error='Invalid geometry')
            return item
        self.fixture.cam.start=fail
        self.store.execute(self.request())
        for _ in range(100):
            if not self.cnc.project_cycle.active():break
            time.sleep(.01)
        self.assertEqual(self.cnc.project_cycle.record['phase'],'failed')
        self.assertEqual(len(self.fixture.cam.items),1)
        self.assertFalse(self.cnc.last_probe.active());self.assertEqual(self.cnc.port.writes,[])

    def test_ten_mm_reference_miss_keeps_connection_datum_and_can_restart(self):
        self.cnc._accept_status('<Idle|MPos:0,0,7.182|WCO:0,0,5>')
        request=self.request();request.pop('distance')
        self.store.execute(request);self.wait_phase('probing')
        self.assertEqual(self.cnc.surface.command,'G90G38.3Z-7.8180F20')
        self.assertAlmostEqual(self.cnc.surface.status()['attempt']['distanceMm'],10)
        datum=copy.deepcopy(self.cnc.project_datum)
        self.receive('[PRB:0,0,-2.818:0]\nok\n')
        self.assertEqual(self.cnc.surface.state,'no_contact_wait')
        self.assertTrue(self.cnc.surface.active())
        self.receive('<Idle|MPos:0,0,-2.818|WCO:0,0,5>\n')
        self.cnc.project_cycle.tick(self.cnc)
        self.assertEqual(self.cnc.project_cycle.record['phase'],'failed')
        self.assertIn('PROBE_NO_CONTACT',self.cnc.surface.error)
        self.assertFalse(self.cnc.surface.active());self.assertFalse(self.cnc.surface.valid)
        self.assertFalse(self.cnc.port.closed);self.assertEqual(self.cnc.project_datum,datum)
        self.assertTrue(self.cnc.status()['probe_tested'])
        self.assertFalse(any(b'\x18' in c or b'M3' in c or b'G10' in c for c in self.cnc.port.writes))
        # The operator corrects position. A new explicit start can reuse CAM/XY.
        self.cnc._accept_status('<Idle|MPos:0,0,6|WCO:0,0,5>')
        self.store.execute(self.request(distance=10));self.wait_phase('probing')
        self.complete_probe();self.cnc.project_cycle.tick(self.cnc)
        self.assertEqual(self.cnc.project_cycle.record['phase'],'cutting')
        self.assertEqual(len(self.fixture.cam.items),1)

    def test_grid_miss_is_recoverable_but_each_grid_descent_stays_bounded(self):
        self.store.execute(self.request(distance=10));self.wait_phase('probing')
        self.receive('[PRB:0,0,5:1]\nok\n<Idle|MPos:0,0,4.998|Pn:P>\n')
        self.receive('ok\nok\n<Idle|MPos:0,0,8|WCO:0,0,5>\n')
        self.receive('ok\n<Idle|MPos:0,0,8|WCO:0,0,5>\n')
        self.receive('ok\n<Idle|MPos:0,0,6|WCO:0,0,5>\n')
        attempt=self.cnc.surface.status()['attempt']
        self.assertEqual(attempt['phase'],'grid');self.assertEqual(attempt['point'],1)
        self.assertLessEqual(attempt['distanceMm'],1.4+1e-9)
        self.assertIn(b'G90G38.3Z-0.4000F20\n',self.cnc.port.writes)
        self.receive('[PRB:0,0,4.6:0]\nok\n<Idle|MPos:0,0,4.6|WCO:0,0,5>\n')
        self.cnc.project_cycle.tick(self.cnc)
        self.assertEqual(self.cnc.project_cycle.record['phase'],'failed')
        self.assertFalse(self.cnc.port.closed);self.assertIsNotNone(self.cnc.project_datum)
        self.assertFalse(self.cnc.jobs.active());self.assertFalse(self.cnc.surface.valid)

    def test_unconfirmed_miss_position_still_aborts_instead_of_recovering(self):
        self.store.execute(self.request(distance=10));self.wait_phase('probing')
        port=self.cnc.port
        self.receive('[PRB:0,0,-4:0]\nok\n<Idle|MPos:1,0,-4|WCO:0,0,5>\n')
        self.assertTrue(port.closed)
        self.assertIsNone(self.cnc.project_datum)
        self.assertFalse(self.cnc.jobs.active())

    def test_changed_datum_after_probe_prevents_start(self):
        self.store.execute(self.request());self.wait_phase('probing')
        self.complete_probe();self.cnc.project_datum=None
        self.cnc.project_cycle.tick(self.cnc)
        self.assertFalse(self.cnc.jobs.active())
        self.assertEqual(self.cnc.project_cycle.record['phase'],'failed')

    def test_stop_after_probe_cannot_transition_to_cut(self):
        self.store.execute(self.request());self.wait_phase('probing')
        with self.assertRaises(ValueError):self.cnc.action('zero_xy',{})
        self.complete_probe()
        self.cnc.panel_action('project_cycle_stop', {})
        self.cnc.project_cycle.tick(self.cnc)
        self.assertFalse(self.cnc.jobs.active());self.assertEqual(self.cnc.project_cycle.record['phase'],'stopped')

    def test_stop_before_cam_finishes_and_profile_change_are_rejected(self):
        self.fixture.cam.current='another-computation'
        self.store.execute(self.request())
        self.cnc.action('project_cycle_stop',{})
        self.fixture.cam.current=None;time.sleep(.25)
        self.assertFalse(self.cnc.project_cycle.active());self.assertEqual(self.cnc.project_cycle.record['phase'],'stopped')
        self.assertFalse(self.cnc.last_probe.active());self.assertEqual(self.cnc.port.writes,[])

    def test_bad_confirmation_and_changed_xy_are_rejected_before_any_commands(self):
        for extra in ({'confirmed':False},{'fixed_probe':False},{'position':[1,0,1]}):
            with self.assertRaises(ValueError):self.store.execute(self.request(**extra))
        self.cnc.project_datum=None
        with self.assertRaises(ValueError):self.store.execute(self.request())
        self.assertEqual(self.cnc.port.writes,[])

    def test_trim_review_stops_before_probe_and_requires_exact_result_acceptance(self):
        original=self.fixture.cam.start
        def with_review(*args):
            item=original(*args)
            self.fixture.cam.items[item['id']]['report']['padTrimReview']={
                'id':'review-fixture','requiresAcceptance':True,'removedAreaMm2':.12}
            return item
        self.fixture.cam.start=with_review
        self.store.execute(self.request());self.wait_phase('review')
        self.assertFalse(self.cnc.project_cycle.active())
        self.assertEqual(self.cnc.port.writes,[])
        self.assertIsNone(self.cnc.jobs.job_id)
        item=next(iter(self.fixture.cam.items.values()))
        with self.assertRaisesRegex(ValueError,'zaakceptuj'):
            self.fixture.progress.load(item['id'],{'index':0,'confirmedTool':True,
                'confirmedReference':True},self.cnc)
        for accepted in (None,True,{'camId':item['id'],'reviewId':'old'},
                         {'camId':'b'*64,'reviewId':'review-fixture'}):
            self.store.execute(self.request(acceptedPadTrim=accepted));self.wait_phase('review')
            with self.assertRaisesRegex(ValueError,'zaakceptuj'):
                self.store.load({**self.request(acceptedPadTrim=accepted),'confirmedTool':True})
        accepted={'camId':item['id'],'reviewId':'review-fixture'}
        self.store.execute(self.request(acceptedPadTrim=accepted));self.wait_phase('probing')
        self.assertEqual(self.cnc.jobs.program['pcb_flow']['padTrimAcceptedId'],'review-fixture')
        self.complete_probe();self.cnc.project_cycle.tick(self.cnc)
        self.assertEqual(self.cnc.project_cycle.record['phase'],'cutting')

    def test_overlap_change_reprepares_and_invalidates_old_copper_acceptance(self):
        original=self.fixture.cam.start
        def with_review(*args):
            item=original(*args)
            self.fixture.cam.items[item['id']]['report']['padTrimReview']={
                'id':'same-fixture-review','requiresAcceptance':True,
                'removedAreaMm2':.12}
            return item
        self.fixture.cam.start=with_review
        self.store.execute(self.request(isolationPasses=2, isolationOverlapPercent=50))
        self.wait_phase('review')
        first=next(iter(self.fixture.cam.items.values()))
        accepted={'camId':first['id'],'reviewId':'same-fixture-review'}
        self.store.execute(self.request(isolationPasses=2, isolationOverlapPercent=75,
                                       acceptedPadTrim=accepted))
        self.wait_phase('review')
        self.assertEqual(len(self.fixture.cam.items),2)
        item=list(self.fixture.cam.items.values())[-1]
        self.assertEqual(item['isolationPasses'],2)
        self.assertEqual(item['isolationOverlapPercent'],75)
        self.assertEqual(self.cnc.port.writes,[])
        self.assertIsNone(self.cnc.jobs.job_id)

if __name__=='__main__':unittest.main()
