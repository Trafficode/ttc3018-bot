"""Real controller/probe/sender state machines; fake serial and fake CAM only."""
import copy
import time
import unittest
from unittest.mock import patch
from controller_fixture import Controller
from monitor.cam import write_json
from monitor.jobs import WORD
from monitor.pcb_projects import PcbProjects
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

    def complete_probe(self):
        scan=self.cnc.last_probe
        self.receive('[PRB:0,0,5:1]\nok\n<Idle|MPos:0,0,4.998|Pn:P>\n')
        travel_z=5+scan.clearance if scan is self.cnc.surface else 6
        self.receive(f'ok\nok\n<Idle|MPos:0,0,{travel_z}|WCO:0,0,5>\n')
        if scan is self.cnc.surface:
            for point in scan.points:
                x,y=point['x'],point['y']
                self.receive(f'ok\n<Idle|MPos:{x},{y},{travel_z}|WCO:0,0,5>\n')
                if travel_z>6:
                    self.receive(f'ok\n<Idle|MPos:{x},{y},6>\n')
                self.receive(f'[PRB:{x},{y},5:1]\nok\n<Idle|MPos:{x},{y},4.998|Pn:P>\n')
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
        self.cnc.action('project_cycle_heartbeat',{'lease':result['project_cycle_lease']})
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
        self.assertIn("project_cycle_lease", result)
        self.assertTrue(self.cnc.surface.valid)
        self.assertEqual(self.cnc.surface.map_id, map_id)
        self.assertEqual(runner.execution["lines"][-len(lines[marker+1:]):], lines[marker+1:])
        self.assertEqual(self.cnc.port.writes, [])
        self.assertIsNone(self.cnc.status()["project_recovery"])
        runner.state = "completed"
        self.cnc.project_cycle.tick(self.cnc)
        self.assertTrue(self.store.state(self.store.read(self.run["id"]))["stageStates"]["isolation"]["done"])

    def test_automatic_tcp_resume_requires_opt_in_a_verified_boundary_and_the_live_owner(self):
        self.cnc.transport = "wifi"
        saved_settings = self.cnc.action("probe_settings_save", {
            **self.cnc.probe_settings.status(), "tcp_auto_resume": True,
        })
        started = self.store.execute(self.request(probe_settings_revision=saved_settings["revision"]))
        self.wait_phase("probing")
        self.complete_probe()
        self.cnc.project_cycle.tick(self.cnc)
        self.cnc.jobs.checkpoint_idle = True
        self.cnc.jobs.abort(self.cnc, "TCP lost", failure="tcp")
        saved = self.cnc.isolation_recovery["interruption"]
        self.assertTrue(self.cnc.status()["project_recovery"]["autoPending"])
        with self.assertRaises(ValueError):
            self.cnc.action("project_cycle_heartbeat", {"lease": "observer"})
        self.cnc.action("project_cycle_heartbeat", {"lease": started["project_cycle_lease"]})

        def reconnect(transport):
            self.cnc.transport = transport
            self.cnc.port = Port()
            self.cnc._accept_status("<Idle|MPos:10,10,8|WCO:0,0,5>")

        self.cnc.tcp_retry_at = time.monotonic()-1
        with patch.object(self.cnc, "connect", side_effect=reconnect) as connect:
            self.cnc.tick_tcp_retry()
        connect.assert_called_once_with("wifi")
        self.assertEqual(self.cnc.tcp_events["resumes"], 1)
        self.assertEqual(self.cnc.project_cycle.lease, saved["auto_lease"])
        self.assertEqual(self.cnc.project_cycle.lease, started["project_cycle_lease"])
        self.assertEqual(self.cnc.jobs.state, "running")
        self.assertEqual(self.cnc.port.writes, [])

    def test_drilling_runs_only_one_diameter_and_requires_another_explicit_start(self):
        self.store.execute(self.request('drilling'));self.wait_phase('probing')
        self.assertIs(self.cnc.last_probe,self.cnc.surface)
        self.assertTrue(self.cnc.surface.mechanical)
        self.assertEqual(len(self.cnc.surface.points),4)
        self.complete_probe();self.cnc.project_cycle.tick(self.cnc)
        self.assertTrue(self.cnc.jobs.active())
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

    def test_stop_and_expired_owner_cannot_transition_to_cut(self):
        self.store.execute(self.request());self.wait_phase('probing')
        with self.assertRaises(ValueError):self.cnc.action('project_cycle_heartbeat',{'lease':'observer'})
        with self.assertRaises(ValueError):self.cnc.action('zero_xy',{})
        self.complete_probe();self.cnc.project_cycle.heartbeat_at=time.monotonic()-9
        self.cnc.project_cycle.tick(self.cnc)
        self.assertFalse(self.cnc.jobs.active());self.assertEqual(self.cnc.project_cycle.record['phase'],'failed')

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
