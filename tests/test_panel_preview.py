# ---------------------------------------------------------------------------
# test_panel_preview.py
# 2026-12-24
# - Verify the full local UI with temporary data and no machine link.
# ---------------------------------------------------------------------------
"""Exercise the real HTTP entry points, including preview restrictions."""

from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from unittest.mock import patch

from monitor.cnc import Controller
from monitor.demo_project import regulator_demo_package
from monitor.panel_preview import OFFLINE, PreviewServer


class PanelPreviewTests(unittest.TestCase):
    """Use only a loopback server and a disposable workstation directory."""

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        server = PreviewServer(0, self.root)
        self.server = server
        self.addCleanup(server.server_close)
        self.host, self.port = server.server_address
        self.assertEqual(self.host, "127.0.0.1")
        worker = Thread(target=server.serve_forever, args=(.02,), daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        self.headers = {"Content-Type": "application/json",
                        "Origin": f"http://{self.host}:{self.port}"}
        self.status = self.request("/api/status")
        self.headers["X-PiloMill-Token"] = self.status["control_token"]

    def request(self, path, body=None, expected=200, **headers):
        """Check status and return the response without logging credentials."""
        client = HTTPConnection(self.host, self.port, timeout=5)
        try:
            data = None if body is None else json.dumps(body)
            client.request("GET" if body is None else "POST", path,
                           data, {**self.headers, **headers})
            response = client.getresponse()
            raw = response.read()
            self.assertEqual(response.status, expected, (path, raw[:200])
                             if response.status >= 400 else path)
            if response.headers.get_content_type() == "application/json":
                return json.loads(raw)
            return raw
        finally:
            client.close()

    def test_dashboard_and_board(self):
        """The target serves the station bundle and real project geometry."""
        self.assertIn(b"app.js", self.request("/"))
        self.assertTrue(self.status["cnc"]["preview"])
        self.assertFalse(self.status["cnc"]["connected"])
        package = self.request("/api/library")["packages"][0]
        self.assertTrue(package["builtin"])
        board = self.request("/api/pcb-projects/preview?packageId="
                             + package["id"])
        self.assertTrue(board["copper"])
        workspace = self.status["panel_workspace"]
        self.request("/api/pcb-projects/session", dict(
            revision=workspace["revision"],
            workspace_revision=workspace["revision"],
            command_revision=self.status["cnc"]["command_revision"],
            changes={"packageId": package["id"]}))
        saved = self.request("/api/status")["panel_workspace"]
        self.assertEqual(saved["packageId"], package["id"])

    def test_profile_edits_and_reopen(self):
        """Reopening the sandbox retains edits and does not reseed examples."""
        cnc = self.status["cnc"]
        profiles = cnc["calibration_profiles"]["profiles"]
        draft = next(p for p in profiles if p.get("depth_passes") == 2)
        self.assertFalse(draft.get("model"))
        self.request("/api/cnc/action", dict(
            action="profile_update", source="settings",
            profile_id=draft["id"], profile_fingerprint=draft["fingerprint"],
            name="Edited V", isolation_overlap_percent=75, **draft["conditions"],
            command_revision=cnc["command_revision"]))
        uri = "/api/pcb-profiles"
        records = self.request(uri)["profiles"]
        self.assertEqual({p["kind"] for p in records}, {"drilling", "outline"})
        for tool in records:
            self.request(uri + "/save", dict(
                id=tool["id"], kind=tool["kind"], values=tool["values"],
                expectedFingerprint=tool["fingerprint"], confirmedTools=True,
                name="Edited " + tool["name"]))
        with PreviewServer(0, self.root) as reopened:
            tools = reopened.process_profiles.status()["profiles"]
            self.assertEqual(len(tools), len(records))
            self.assertTrue(all(p["name"].startswith("Edited ") for p in tools))
            saved = reopened.cnc.status()["calibration_profiles"]["profiles"]
            self.assertEqual(len(saved), len(profiles))
            self.assertIn("Edited V", [p["name"] for p in saved])
            edited = next(p for p in saved if p["id"] == draft["id"])
            self.assertEqual(edited["isolation_overlap_percent"], 75)
            self.assertEqual(edited["depth_passes"], 2)

    def select(self, **changes):
        state = self.request("/api/status")["panel_workspace"]
        return self.request("/api/pcb-projects/session", dict(
            revision=state["revision"], changes=changes))

    def test_old_stage_and_rectangular_grid(self):
        package = self.request("/api/library")["packages"][0]
        self.select(packageId=package["id"])
        workspace = self.select(columns=3, rows=11, thicknessMm=1.55)
        for change in (dict(stage="cleanup"), dict(cleanup={}), dict(overlap=50),
                       dict(rows=12), dict(columns=2), dict(columns=3.5), dict(thicknessMm=0)):
            self.request("/api/pcb-projects/session", dict(
                revision=workspace["revision"], changes=change), 400)
        path = self.server.pcb_projects.workspace_path
        path.write_text(json.dumps({**workspace, "stage": "cleanup", "overlap": 50}), encoding="utf-8")
        with PreviewServer(0, self.root) as reopened:
            migrated = reopened.pcb_projects.workspace_status()
            self.assertEqual(migrated["stage"], "isolation")
            self.assertNotEqual(workspace["revision"], migrated["revision"])
            for name in ("columns", "rows", "thicknessMm", "setupId", "profiles"):
                self.assertEqual(workspace[name], migrated[name])
            self.assertEqual(migrated["overlap"], 50)
            self.assertFalse(reopened.cnc.status()["connected"])

    def test_project_profile_assignment_preserves_stage_and_recipe(self):
        package = self.request("/api/library")["packages"][0]
        self.select(packageId=package["id"])
        self.select(stage="outline")
        tools = self.request("/api/pcb-profiles")
        drill = next(p for p in tools["profiles"] if p["kind"] == "drilling")
        saved = self.select(profileStage="drilling", profileId=drill["id"])
        self.assertEqual(saved["stage"], "outline")
        self.assertEqual(saved["profiles"], {"drilling": drill["id"]})
        self.assertNotIn("profileStage", saved)
        for changes in (dict(profileStage="isolation", profileId=drill["id"]),
                        dict(profileStage="cleanup", profileId=drill["id"]),
                        dict(profileStage="outline"),
                        dict(profileStage="drilling", profileId=drill["id"], stage="drilling")):
            self.request("/api/pcb-projects/session", dict(
                revision=saved["revision"], changes=changes), 400)
        self.select(closeProject=True)
        restored = self.select(packageId=package["id"])
        self.assertEqual(restored["profiles"], saved["profiles"])
        self.assertEqual(self.request("/api/pcb-profiles"), tools)

    def test_switching_projects_restores_all_three_tools(self):
        primary = self.request("/api/library")["packages"][0]["id"]
        second = regulator_demo_package()
        second["project"].update(id="second-fixture", name="Second board")
        # Test fixture only. External ingestion stays disabled in the preview.
        other = self.server.library.import_package(second)["package"]["id"]
        tools = self.request("/api/pcb-profiles")["profiles"]
        drafts = self.status["cnc"]["calibration_profiles"]["profiles"][1:]
        expected = {}
        for index, key in enumerate((primary, other)):
            self.select(packageId=key)
            expected[key] = {"isolation": drafts[index]["id"]}
            for kind in ("drilling", "outline"):
                expected[key][kind] = [p["id"] for p in tools if p["kind"] == kind][index]
            for stage, identity in expected[key].items():
                self.select(profileStage=stage, profileId=identity)
        for key in (primary, other):
            restored = self.select(packageId=key)
            self.assertEqual(restored["profiles"], expected[key])
            self.assertEqual(restored["stage"], "isolation")

    def test_plan_estimates_are_read_only_and_profile_specific(self):
        package = self.request("/api/library")["packages"][0]
        workspace = self.select(packageId=package["id"])
        endpoint = "/api/pcb-projects/estimate"
        tools = self.request("/api/pcb-profiles")["profiles"]
        drafts = self.status["cnc"]["calibration_profiles"]["profiles"][1:]
        self.request(endpoint, {}, 403, Origin="https://invalid")
        self.request(endpoint, {}, 403, **{"X-PiloMill-Token": "invalid"})

        def estimate(profile, settings):
            payload = dict(packageId=package["id"], stage=profile.get("kind", "isolation"),
                           profileId=profile["id"], fingerprint=profile["fingerprint"],
                           settings=settings)
            self.request(endpoint, {**payload, "fingerprint": "stale"}, 400)
            self.request(endpoint, {**payload, "packageId": "other"}, 400)
            self.request(endpoint, {**payload, "settings": 0}, 400)
            self.assertTrue(self.request(endpoint, payload, 202)["pending"])
            end = time.monotonic() + 20
            while self.server.pcb_projects.estimates.running and time.monotonic() < end:
                time.sleep(.05)
            result = self.request(endpoint, payload)
            self.assertEqual(self.request(endpoint, payload), result)
            return result

        with patch.object(Controller, "action") as dispatch:
            single, double = [estimate(p, [0, 0])["motions"][0] for p in drafts]
            self.assertTrue(single["strokes"])
            self.assertEqual(single["strokes"], double["strokes"])
            self.assertGreater(double["fixedSeconds"], single["fixedSeconds"])
            self.assertEqual(len(double["sections"]), 2)
            # An explicitly saved width overrides a legacy board value.
            with patch.object(self.server.cnc.calibration.profiles, "status",
                              return_value={"profiles": [{**drafts[0], "isolation_overlap_percent": 75}]}):
                wider = estimate(drafts[0], [75, 0])["motions"][0]
                self.assertGreater(wider["cuttingMm"], single["cuttingMm"])
                self.request(endpoint, dict(packageId=package["id"], stage="isolation",
                    profileId=drafts[0]["id"], fingerprint=drafts[0]["fingerprint"], settings=[0, 0]), 400)
            drill = next(p for p in tools if p["values"].get("drillDiameterMm") == 0)
            wrong = next(p for p in tools if p["values"].get("drillDiameterMm") == .8)
            shape = next(p for p in tools if p["values"].get("retention") == "tabs")
            holes = estimate(drill, 1.5)["motions"][0]
            self.assertEqual(holes["entries"], 4)
            self.assertIn("Średnica", estimate(wrong, 1.5)["error"])
            self.assertGreater(estimate(shape, 1.5)["motions"][0]["cuttingMm"], 0)
            self.assertEqual(self.request("/api/status")["panel_workspace"], workspace)
            self.assertFalse(self.request("/api/pcb-projects/current")["stageStates"])
            self.assertFalse(list((self.root / "cam").iterdir()))
            self.assertFalse(list(self.root.rglob("*.nc")))
            self.assertEqual(self.request("/api/status")["cnc"]["calibration_profiles"]
                             ["profiles"][1:], drafts)
            self.select(thicknessMm=1)
            self.assertLess(estimate(drill, 1)["motions"][0]["fixedSeconds"],
                            holes["fixedSeconds"])
            dispatch.assert_not_called()

    def test_manual_choices_only_edit_workspace(self):
        """Manual feed and spindle settings never dispatch a machine action."""
        workspace = self.status["panel_workspace"]
        with patch.object(Controller, "action") as dispatch:
            for change in ({"feed": 75}, {"power": 600}, {"step": 20}):
                self.request("/api/pcb-projects/session", dict(
                    revision=workspace["revision"], changes={"manual": change}))
                workspace = self.request("/api/status")["panel_workspace"]
            for step in (True, "custom", 25):
                self.request("/api/pcb-projects/session", dict(
                    revision=workspace["revision"],
                    changes={"manual": {"step": step}}), 400)
            dispatch.assert_not_called()
        self.assertEqual(workspace["manual"]["step"], 20)
        self.assertEqual(workspace["manual"]["feed"], 75)
        self.assertEqual(workspace["manual"]["power"], 600)

    def test_legacy_jog_does_not_increase_distance(self):
        """Only legacy distances that match a preset remain selected."""
        for value, expected in ((None, None), (2.5, None), (20, 20)):
            workspace = self.status["panel_workspace"]
            workspace["manual"].update(step="custom", customStep=value)
            path = self.root / "projects" / "panel" / "workspace.json"
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(workspace), encoding="utf-8")
            with PreviewServer(0, self.root) as reopened:
                manual = reopened.pcb_projects.workspace_status()["manual"]
                self.assertEqual(manual["step"], expected)
                self.assertNotIn("customStep", manual)

    def test_hardware_and_ingestion_are_unavailable(self):
        """Even a same-origin operator cannot dispatch commands or calibrate."""
        with patch.object(Controller, "action") as dispatch:
            for action in ("connect", "jog", "spindle_on", "probe",
                           "job_start", "profile_test", "profile_update"):
                reply = self.request("/api/cnc/action", {"action": action}, 400)
                self.assertEqual(reply["error"], OFFLINE)
            dispatch.assert_not_called()
        for path in ("execute", "measure", "xy", "load"):
            self.request("/api/pcb-projects/" + path, {}, 403)
        self.request("/api/library/profiles", {}, 403)
        self.request("/camera.mjpg", expected=503)
        self.request("/camera.jpg", expected=503)

    def test_writes_need_origin_and_token(self):
        """Keep normal operator authentication in the preview."""
        self.request("/api/cnc/action", {}, 403, Origin="https://invalid")
        self.request("/api/cnc/action", {}, 403,
                     **{"X-PiloMill-Token": "invalid"})


# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
