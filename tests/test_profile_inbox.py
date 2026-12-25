"""Only isolated stores, a fake control lock and synthetic surfaces."""
from io import BytesIO
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from monitor.cam_geometry import _motion
from monitor.compensation import compensate_program
from monitor.isolation_recovery import checkpoint_execution, track_checkpoints
from monitor.jobs import parse_program
from monitor.library import PackageLibrary
from monitor.library_http import library_request
from monitor.preview_recipes import preview_profile
from monitor.milling_time import profile_motion
from monitor.pcb_flow import mechanical_programs, outline_program
from monitor.pass_parking import prepare_passes
from monitor.profile_test import configuration, program as calibration_pattern
from monitor.probe_settings import DEFAULTS
from monitor.process_profiles import ProcessProfiles
from monitor.profiles import ProfileStore, check_cam_program
from monitor.sd_files import build_passes


def vtool():
    first = dict(depth=.05, feed=40, power=300, cornerFeed=20, distance=.2,
                 travel=100, clearance=1, rapidZ=400, approach=.1, plunge=20)
    last = dict(first, depth=.1, feed=60, power=500, travel=200, clearance=2,
                rapidZ=500, approach=.2, plunge=10)
    return dict(schemaVersion=1, name="Test V", kind="isolation",
                values=dict(tip=.1, angle=30, spinUp=3, acceleration=2, junction=.01, passes=[first, last]))


class ProfileInboxTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = root = Path(directory.name)
        self.store = ProfileStore(root/"v.json")
        self.server = SimpleNamespace(control_token="operator", library=PackageLibrary(root/"library"))
        self.local_tools = ProcessProfiles(root/"pcb.json")

    def save_local(self, tool):
        item = preview_profile(tool)
        if tool["kind"] == "isolation":
            return self.store.create(item)
        return self.local_tools.save({**item, "confirmedTools": True}, {}, select=False)

    def call(self, data=None, endpoint="", operator=False, code=200, origin="local"):
        content = json.dumps(data).encode()
        response = []
        handler = SimpleNamespace(server=self.server, path="/api/library/profiles"+endpoint,
                                  command="POST" if data is not None else "GET",
                                  rfile=BytesIO(content), headers={
                                      "Origin": "http://"+origin, "Host": "local",
                                      "Content-Type": "application/json", "Content-Length": str(len(content)),
                                      **({"X-PiloMill-Token": "operator"} if operator else
                                         {"Authorization": "Bearer fixture"})},
                                  respond=lambda status, typ, body: response.append((status, json.loads(body))))
        with patch("monitor.library_http.integration_token", return_value="fixture"):
            self.assertTrue(library_request(handler))
        status, result = response[0]
        self.assertEqual(status, code, result)
        return result

    def test_profile_transfer_is_disabled_even_for_authenticated_clients(self):
        for operator in (True, False):
            self.call(vtool(), operator=operator, code=410)
            self.call(operator=operator, code=410)
            for endpoint in ("/accept", "/discard"):
                self.call({"id": "a"*64, "confirmed": True}, endpoint, operator, 410)
        self.assertFalse((self.server.library.root/"tractor-profiles.json").exists())
        self.assertFalse(self.store.data["profiles"])
        self.assertFalse(self.local_tools.status()["profiles"])

    def test_local_draft_does_not_change_active_profile(self):
        self.save_local(vtool())
        saved = ProfileStore(self.root/"v.json")
        self.assertIsNone(saved.error)
        self.assertEqual(saved.active["id"], "default")
        self.assertTrue(saved.data["profiles"][0]["draft"])
        self.assertIsNone(saved.data["profiles"][0]["model"])

    def test_mechanical_tools_saved_in_native_format_without_selection(self):
        for kind, values in [
            ("drilling", dict(drillDiameterMm=0, drillOverrunMm=.2, drillFeed=20, clearanceMm=3)),
            ("outline", dict(outlineDepthMode="remaining", millDiameterMm=1, millFeed=40,
                             millPlunge=20, retention="tabs", remainingMm=.3,
                             millOverrunMm=.2, stepDownMm=.2, clearanceMm=2))]:
            self.save_local(dict(kind=kind, schemaVersion=1, name="Test", values=values))
            state = ProcessProfiles(self.root/"pcb.json").status()
            self.assertIsNone(state["error"])
            self.assertEqual(state["profiles"][-1]["values"], values)
            self.assertFalse(state.get("activeByKind"))
            self.assertFalse(state["active"])

    def test_invalid_profiles_cannot_supply_commands_or_calibration(self):
        for change in (dict(rapidZ=1100), dict(approach=1), dict(power=True), dict(depth=.2),
                       dict(stop_before=True), dict(travel=0), dict(plunge=200), dict(feed=0)):
            tool = vtool()
            tool["values"]["passes"][0].update(change)
            self.assertRaises(ValueError, preview_profile, tool)
        self.assertRaises(ValueError, preview_profile, dict(vtool(), model={}))
        self.assertRaises(ValueError, preview_profile, dict(vtool(), action="job_start"))
        self.assertFalse(self.store.data["profiles"])

    def test_mapped_drilling_uses_only_the_verified_tool_and_local_z(self):
        values = dict(drillDiameterMm=0, drillOverrunMm=.2, drillFeed=20, clearanceMm=1,
                      travel=175, rapidZ=500, approach=.1)
        tool = dict(kind="drilling", schemaVersion=1, name="Wiertło PCB", values=values)
        for change in (dict(rapidZ=1100), dict(rapidZ=25, drillFeed=30), dict(approach=1),
                       dict(approach=True), dict(travel=0), dict(clearanceMm=.75)):
            self.assertRaises(ValueError, preview_profile, dict(tool, values={**values, **change}))
        self.assertRaises(ValueError, preview_profile, dict(tool, values={k:v for k,v in values.items() if k != "travel"}))
        self.save_local(tool)
        store = ProcessProfiles(self.root/"pcb.json")
        profile = store.status()["profiles"][0]
        self.assertEqual(profile["values"], values)
        snapshot, settings, elevation = store.resolve({
            "operations": ["drilling"], "processProfiles": {"drilling": profile},
            "material": {"thicknessMm": 1.6}, "confirmedSetup": True}, {})
        self.assertEqual(settings["operationSettings"]["drilling"], values)
        with patch("monitor.pcb_flow.drill_groups", return_value={.8:[(2, 1), (1, 2)]}):
            records, files = mechanical_programs(None, {}, {"bounds":[0,0,4,4]},
                                                settings, elevation, self.root)
        name = records[0]["file"]
        source = parse_program(name, files[name])
        source["pcb_flow"] = {**records[0], "processProfile": snapshot}
        station = {**DEFAULTS, "isolation_rapid_z": 800, "isolation_approach_mm": .5}
        travel = {**station, "drilling_travel": store.mechanical_travel(snapshot, "drilling")}
        surface = SimpleNamespace(valid=True, mechanical=True, offset=[0,0,5], reference_xy=[0,0],
                                  area={"X":[0,4],"Y":[0,4]}, columns=2, rows=2,
                                  points=[None]*4, samples=[{"z":z} for z in (0,.16,.16,0)])
        work = compensate_program(source, surface, travel=travel)
        codes = [line["code"] for line in work["lines"]]
        self.assertIn("G0Z1.1600", codes)
        self.assertIn("G1X2.00000Y1.00000F175", codes)
        self.assertIn("G1Z0.1800F500", codes)
        self.assertIn("G1Z0.1400F500", codes)
        self.assertEqual(codes.count("G1Z1.1600F500"), 2)
        self.assertTrue(any(c.startswith("F20G1") and c.endswith("Z-1.7200") for c in codes))
        self.assertTrue(any(c.startswith("F20G1") and c.endswith("Z-1.7600") for c in codes))
        self.assertFalse(any(c.endswith("F800") for c in codes))
        checkpoints = track_checkpoints(source, work)
        self.assertEqual(len(checkpoints), 2)
        resumed = checkpoint_execution(work, checkpoints, 1)
        self.assertIn("G1Z0.1400F500", [line["code"] for line in resumed["lines"]])
        sd, _, _ = build_passes(source, work, surface, travel, {})
        self.assertIn("G1Z0.1800F500", sd[0]["content"])
        self.assertIn("G1X0Y0F100", sd[0]["content"])
        with self.assertRaises(ValueError):
            parse_program("manual.nc", sd[0]["content"])
        slow = {**travel, "drilling_travel": {**travel["drilling_travel"], "isolation_approach_mm":0}}
        slow_codes = [l["code"] for l in compensate_program(source, surface, travel=slow)["lines"]]
        self.assertNotIn("G1Z0.1800F500", slow_codes)
        self.assertEqual(slow_codes.count("G1Z1.1600F500"), 2)
        self.assertNotIn("isolation_rapid_z", compensate_program(source, None, travel=travel))
        self.assertNotIn("isolation_rapid_z", compensate_program(source, surface, travel=station))
        with self.assertRaises(ValueError):
            compensate_program({**source, "z_feeds":[30]}, surface, travel=travel)
        store.save({**profile, "values":dict(values, rapidZ=250), "confirmedTools":True,
                    "expectedFingerprint":profile["fingerprint"]}, {})
        with self.assertRaises(ValueError):
            store.mechanical_travel(snapshot, "drilling")

    def test_outline_travel_only_at_full_entries_not_at_tabs(self):
        values = dict(outlineDepthMode="remaining", millDiameterMm=1, millFeed=40,
                      millPlunge=20, retention="tabs", remainingMm=.3, millOverrunMm=.2,
                      stepDownMm=.5, clearanceMm=1, travel=175, rapidZ=500, approach=.1)
        tool = dict(kind="outline", schemaVersion=1, name="Obrys", values=values)
        for change in (dict(rapidZ=1100), dict(rapidZ=25, millPlunge=30), dict(approach=1),
                       dict(approach=True), dict(travel=0), dict(clearanceMm=.75)):
            self.assertRaises(ValueError, preview_profile, dict(tool, values={**values, **change}))
        self.assertRaises(ValueError, preview_profile, dict(tool, values={k:v for k,v in values.items() if k != "rapidZ"}))
        self.save_local(tool)
        store = ProcessProfiles(self.root/"pcb.json")
        profile = store.status()["profiles"][0]
        self.assertEqual(profile["values"], values)
        snapshot, settings, elevation = store.resolve({
            "operations": ["outline"], "processProfiles": {"outline": profile},
            "material": {"thicknessMm": 1.6}, "confirmedSetup": True}, {})
        params = settings["operationSettings"]["outline"]
        self.assertEqual(params, values)
        records, files = outline_program({"bounds":[2.5,2.5,12.5,12.5]},
                                         {**params, "thicknessMm":1.6}, elevation)
        source = parse_program("outline.nc", files["outline.nc"])
        source["pcb_flow"] = {**records[0], "processProfile": snapshot}
        station = {**DEFAULTS, "isolation_rapid_z":800, "isolation_approach_mm":.5}
        travel = {**station, "outline_travel": store.mechanical_travel(snapshot, "outline")}
        surface = SimpleNamespace(valid=True, mechanical=True, offset=[0,0,5], reference_xy=[0,0],
                                  area={"X":[0,16],"Y":[0,16]}, columns=2, rows=2,
                                  points=[None]*4, samples=[{"z":z} for z in (0,.16,.16,0)])
        work = compensate_program(source, surface, travel=travel)
        codes = [line["code"] for line in work["lines"]]
        self.assertEqual(records[0]["passes"], 4)
        self.assertEqual(records[0]["millingMotion"]["entries"], 4)
        self.assertEqual(codes.count("G1X2.00000Y2.00000F175"), 4)
        self.assertEqual(codes.count("G1Z0.1200F500"), 4)
        self.assertEqual(codes.count("G1Z1.1600F500"), 4)
        self.assertEqual(sum(c.endswith("F500") for c in codes), 8)
        # One plunge per level plus four lifts and returns on the last two levels.
        self.assertEqual(sum(c.startswith("F20G1") for c in codes), 4 + 2*4*2)
        self.assertIn("F20G1X2.0000Y2.0000Z-1.7800", codes)
        sd, _, _ = build_passes(source, work, surface, travel, {})
        self.assertEqual(sd[0]["content"].count("G1Z0.1200F500"), 4)
        self.assertIn("G1X0Y0F100", sd[0]["content"])
        self.assertNotIn("isolation_rapid_z", compensate_program(source, None, travel=travel))
        self.assertNotIn("isolation_rapid_z", compensate_program(source, surface, travel=station))
        with self.assertRaises(ValueError):
            compensate_program({**source, "z_feeds":[30]}, surface, travel=travel)
        surface.mechanical = False
        self.assertNotIn("isolation_rapid_z", compensate_program(source, surface, travel=travel))

    def test_compiled_passes_recovery_and_sd(self):
        self.save_local(vtool())
        draft = self.store.data["profiles"][0]
        self.store.select(draft["id"])
        pattern = calibration_pattern([0, 0], configuration(self.store))
        self.assertEqual(set(pattern["z_feeds"]), {10, 20})
        # A synthetic measurement in a temporary test store, never a station profile.
        profile = self.store.update({"source": "profile_measurement", "profile_id": draft["id"],
                                     "profile_fingerprint": draft["fingerprint"], "confirmed": True,
                                     "calibration_method": "groove", "measured_groove": .24,
                                     "passes": 1, "overlap_percent": 0, "used_diameter": .24,
                                     "groove_continuous": True})
        self.assertEqual(profile["cut_passes"], draft["cut_passes"])
        self.assertIsNone(ProfileStore(self.root/"v.json").error)
        text, source = _motion([[(1, 0), (0, 0)]], profile, 3)
        check_cam_program(profile, source, {})
        sections = profile_motion(source, profile)["sections"]
        self.assertEqual([s["motion"]["entries"] for s in sections], [1, 1])
        self.assertEqual([s["motion"]["entrySecondsPerMm"] for s in sections], [3, 6])
        self.assertEqual(sections[0]["lastXY"], [0, 0])
        self.assertEqual(sections[1]["motion"]["firstXY"], [1, 0])
        self.assertEqual(text.count("G4 P3"), 1)
        self.assertFalse(any(m["stop"] for m in source["pass_starts"]))
        with self.assertRaises(ValueError):
            check_cam_program(profile, parse_program("bad.nc", text.replace("F10\n", "F20\n")), {})
        source["pcb_flow"] = {"kind": "isolation"}
        surface = SimpleNamespace(valid=True, offset=[0,0,5], reference_xy=[0,0],
                                  area={"X":[0,1],"Y":[0,1]}, columns=2, rows=2,
                                  points=[None]*4, samples=[{"z":z} for z in (0,.08,.08,0)])
        travel = {**DEFAULTS, "isolation_passes": [p["travel"] for p in profile["cut_passes"]]}
        work = compensate_program(source, surface, travel=travel)
        codes = [line["code"] for line in work["lines"]]
        for code in ("G1Z0.1800F400", "G1Z0.2800F500", "G1Z1.0800F400", "G1Z2.0800F500"):
            self.assertIn(code, codes)
        self.assertTrue(any("G1X1.00000Y0.00000F200" in code for code in codes))
        stream = prepare_passes(source, work, surface, travel, (0, 0), profile)
        self.assertEqual([line["pass_motion"] for line in stream["lines"] if "pass_motion" in line],
                         [profile["motion"]])
        self.assertFalse(any(line.get("park_pass") for line in stream["lines"]))
        tracks = track_checkpoints(source, stream)
        self.assertEqual(len(tracks), 2)
        self.assertEqual(tracks[-1]["clearance"], "G0Z2.0800")
        checkpoint_execution(stream, tracks, 1)
        files, _, _ = build_passes(source, work, surface, travel, profile)
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["lastNumber"], 2)
        with self.assertRaises(ValueError):
            parse_program("untrusted.nc", files[0]["content"])
