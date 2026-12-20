# ---------------------------------------------------------------------------
# test_profiles.py
# 2026-10-24
# - Measured profiles, persistence, path geometry and no-motion interlocks.
# ---------------------------------------------------------------------------
"""All data and serial responses are simulated."""

import json
import copy
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import patch

from monitor.calibration import Calibration, coupon, settings, tool_diameter
from monitor.cnc import Controller
from monitor.jobs import parse_program
from monitor.profiles import (ProfileStore, cut_schedule, fingerprint,
                              fit_profile, groove_evidence, groove_width)


CONFIG = {"tip": 0.1, "angle": 30, "feed": 100, "plunge": 20,
          "power": 300, "width": 1, "depth": 0.05}


def trial(index, depth, measured, used=0.2):
    """The actual tool model in this fixture is D = 0.1 + 2*h."""
    return {**CONFIG, "trial_id": str(index), "depth": depth,
            "width": measured - used + 0.1 + 2 * depth,
            "geometry": {"diameter_mm": used},
            "measured_width": measured, "state": "completed"}


class ProfileTests(unittest.TestCase):
    """Calibration evidence must survive restarts and never scale axes."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "calibration-profiles.json"
        self.store = ProfileStore(self.path)
        for row in (trial(1, 0.05, 1), trial(2, 0.15, 1, used=0.3)):
            self.store.record(row)
        self.payload = {"name": "V30 · test", "samples": [
            {"trial_id": "1", "measured_width": 1},
            {"trial_id": "2", "measured_width": 1},
        ]}

    def activate(self):
        profile = self.store.create(self.payload)
        self.store.select(profile["id"])
        return profile

    def test_fit_uses_actual_generated_diameter(self):
        profile = self.activate()
        self.assertAlmostEqual(profile["model"]["intercept_mm"], 0.1)
        self.assertAlmostEqual(profile["model"]["slope"], 2)
        self.assertAlmostEqual(profile["model"]["rmse_mm"], 0)
        self.assertEqual(ProfileStore(self.path).active, profile)
        self.assertEqual(len(ProfileStore(self.path).data["trials"]), 2)

    def test_default_is_nominal_and_immutable(self):
        self.assertIsNone(self.store.active["model"])
        self.assertEqual(self.store.resolve(CONFIG, {}), CONFIG)
        self.assertAlmostEqual(tool_diameter(CONFIG, 0.05), 0.126794919243)
        with self.assertRaises(ValueError):
            self.store.delete("default")
        profile = self.store.create(self.payload)
        self.assertEqual(self.store.active["id"], "default")
        self.store.select(profile["id"])
        self.store.delete(profile["id"])
        self.assertEqual(self.store.active["id"], "default")
        self.assertEqual(self.store.data["profiles"], [])

    def test_draft_and_completed_double_pass_measurements(self):
        draft = self.store.create({**CONFIG, "source": "settings", "name": "Szkic",
                                   "finishing_overlap_mm": .13,
                                   "corner_feed": 25, "outline_feed": 40, "depth_passes": 2})
        self.store.select(draft["id"])
        store = ProfileStore(self.path)
        self.assertEqual(store.active, draft)
        with self.assertRaisesRegex(ValueError, "kalibrację"):
            store.resolve(CONFIG, {"profile_id": draft["id"]})
        identity = {"id": draft["id"], "fingerprint": draft["fingerprint"]}
        trial = {**CONFIG, "trial_id": "coupon", "mode": "profile_test",
                 "state": "completed", "profile": identity,
                 "geometry": {"diameter_mm": .2, "step_mm": .1, "corner_feed_mm_min": 25,
                              "depth_passes": 2,
                              "strip_widths": [.3, .5, 1]}}
        store.record(trial)
        payload = {"source": "profile_test", "profile_id": draft["id"],
                   "profile_fingerprint": draft["fingerprint"], "trial_id": "coupon",
                   "confirmed": True, "width": 1, "measured_width": .99,
                   "measured_groove": .31}
        for invalid in ({"measured_groove": .19}, {"measured_groove": .45},
                        {"measured_groove": .313}, {"width": 1.2},
                        {"trial_id": "missing"}, {"confirmed": False}):
            with self.assertRaises(ValueError):
                store.update({**payload, **invalid})
        result = store.update(payload)
        self.assertFalse(result.get("draft"))
        self.assertNotIn("finishing_overlap_mm", result)
        self.assertEqual(result["corner_feed"], 25)
        self.assertEqual(result["outline_feed"], 40)
        self.assertEqual(result["depth_passes"], 2)
        self.assertEqual(groove_evidence(result)["samples"][0]["depth_passes"], 2)
        self.assertEqual(groove_evidence(result)["samples"][0]["corner_feed_mm_min"], 25)
        self.assertAlmostEqual(groove_width(result), .21)
        self.assertEqual(result["observations"][0]["groove_measurement"],
                         {"total_mm": .31, "step_mm": .1})
        self.assertEqual(ProfileStore(self.path).active, result)
        current = store.update({**CONFIG, "depth": .06, "source": "settings",
            "name": result["name"], "profile_id": result["id"],
            "profile_fingerprint": result["fingerprint"]})
        self.assertEqual(current["model"], result["model"])
        self.assertEqual(current["observations"], result["observations"])
        self.assertNotIn("groove_verification", current)
        with self.assertRaises(ValueError):
            store.update({**payload, "profile_fingerprint": current["fingerprint"]})

    def test_legacy_overlap_keeps_signed_calibration_and_drops_on_edit(self):
        before = self.activate()
        data = json.loads(self.path.read_text(encoding="utf-8"))
        legacy = next(p for p in data["profiles"] if p["id"] == before["id"])
        legacy["finishing_overlap_mm"] = .2
        legacy["fingerprint"] = fingerprint(legacy)
        self.path.write_text(json.dumps(data), encoding="utf-8")
        store = ProfileStore(self.path)
        self.assertIsNone(store.error)
        self.assertEqual(store.active, legacy)
        updated = store.update({**CONFIG, "source": "settings", "name": "Modified",
                                "profile_id": legacy["id"], "finishing_overlap_mm": .5,
                                "profile_fingerprint": legacy["fingerprint"]})
        self.assertNotIn("finishing_overlap_mm", updated)
        self.assertEqual(updated["model"], before["model"])
        self.assertEqual(groove_evidence(updated), groove_evidence(before))
        self.assertEqual(ProfileStore(self.path).active, updated)

    def test_corner_feed_edit_preserves_measured_model_and_can_be_cleared(self):
        before = self.activate()
        payload = {**CONFIG, "source": "settings", "name": before["name"],
                   "profile_id": before["id"], "profile_fingerprint": before["fingerprint"]}
        for invalid in (.9, 101, True, "25"):
            with self.assertRaisesRegex(ValueError, "Posuw na zakrętach"):
                self.store.update({**payload, "corner_feed": invalid})
        edited = self.store.update({**payload, "corner_feed": 25})
        self.assertEqual(edited["model"], before["model"])
        self.assertEqual(edited["conditions"], before["conditions"])
        self.assertEqual(ProfileStore(self.path).active, edited)
        payload["profile_fingerprint"] = edited["fingerprint"]
        self.assertEqual(self.store.update(payload), edited)
        for invalid in (0, 5.1, True, "1"):
            with self.assertRaisesRegex(ValueError, "Odległość przed zakrętem"):
                self.store.update({**payload, "corner_distance_mm": invalid})
        tuned = self.store.update({**payload, "corner_distance_mm": 1})
        self.assertEqual(tuned["model"], edited["model"])
        self.assertEqual(tuned["observations"], edited["observations"])
        self.assertEqual(tuned["corner_distance_mm"], 1)
        self.assertNotEqual(tuned["fingerprint"], edited["fingerprint"])
        self.assertEqual(ProfileStore(self.path).active, tuned)
        payload["profile_fingerprint"] = tuned["fingerprint"]
        cleared = self.store.update({**payload, "corner_feed": None, "corner_distance_mm": None})
        self.assertNotIn("corner_feed", cleared)
        self.assertNotIn("corner_distance_mm", cleared)

    def test_per_pass_corner_settings_override_legacy_values_and_survive_reload(self):
        before = self.activate()
        payload = {**CONFIG, "source": "settings", "name": before["name"], "profile_id": before["id"],
                   "profile_fingerprint": before["fingerprint"], "corner_feed": 25, "corner_distance_mm": 1}
        legacy = self.store.update(payload)
        cuts = [{"depth": .03, "feed": 20, "power": 300},
                {"depth": .04, "feed": 30, "power": 300, "corner_feed": 12, "corner_distance_mm": .4},
                {"depth": .05, "feed": 40, "power": 300, "corner_feed": None}]
        payload = {**payload, "profile_fingerprint": legacy["fingerprint"], "cut_passes": cuts}
        for invalid in ({"corner_feed": 21}, {"corner_distance_mm": 5.1}):
            with self.assertRaises(ValueError):
                self.store.update({**payload, "cut_passes": [{**cuts[0], **invalid}, *cuts[1:]]})
        updated = self.store.update(payload)
        self.assertEqual(updated["corner_feed"], 25)
        self.assertEqual(updated["cut_passes"], cuts)
        self.assertEqual(updated["model"], legacy["model"])
        self.assertEqual(updated["observations"], legacy["observations"])
        reloaded = ProfileStore(self.path).active
        self.assertEqual(reloaded, updated)
        self.assertEqual(cut_schedule(reloaded), [
            {**cuts[0], "corner_feed": 20, "corner_distance_mm": 1}, *cuts[1:]])

    def test_depth_passes_validate_and_preserve_existing_calibration(self):
        before = self.activate()
        payload = {**CONFIG, "source": "settings", "name": before["name"],
                   "profile_id": before["id"], "profile_fingerprint": before["fingerprint"]}
        for invalid in (0, 5, 2.0, True, "2"):
            with self.assertRaisesRegex(ValueError, "przejść w głąb"):
                self.store.update({**payload, "depth_passes": invalid})
        self.assertEqual(self.store.update({**payload, "depth_passes": 1}), before)
        draft = self.store.update({**payload, "depth_passes": 4})
        self.assertEqual(draft["depth_passes"], 4)
        self.assertEqual(draft["model"], before["model"])
        self.assertEqual(draft["observations"], before["observations"])
        self.assertEqual(ProfileStore(self.path).active, draft)

    def test_tool_geometry_change_keeps_measurements_but_preserves_cam_gate(self):
        before = self.activate()
        changed = self.store.update({**CONFIG, "tip": .2, "source": "settings",
                                     "name": before["name"], "profile_id": before["id"],
                                     "profile_fingerprint": before["fingerprint"]})
        self.assertEqual(changed["observations"], before["observations"])
        reloaded = ProfileStore(self.path)
        self.assertEqual(reloaded.active, changed)
        self.assertFalse(reloaded.status()["calibration_applicable"])

    def test_groove_confirmation_is_explicit_persistent_and_not_a_model_change(self):
        original = self.activate()
        self.assertNotIn("groove_verification", original)
        confirmation = {"evidence": groove_evidence(original),
                        "diameter_mm": groove_width(original)}
        updated = self.store.update({**self.payload,
            "profile_id": original["id"],
            "profile_fingerprint": original["fingerprint"],
            "groove_confirmation": confirmation})
        self.assertEqual(updated["model"], original["model"])
        self.assertEqual(updated["observations"], original["observations"])
        self.assertEqual(updated["groove_verification"]["evidence"], confirmation["evidence"])
        self.assertIn("confirmed_at", updated["groove_verification"])
        self.assertEqual(ProfileStore(self.path).active, updated)
        unconfirmed = self.store.update({**self.payload,
            "profile_id": updated["id"],
            "profile_fingerprint": updated["fingerprint"]})
        self.assertNotIn("groove_verification", unconfirmed)

    def profile_test_measurement(self, step=0, strips=None):
        draft = self.store.create({**CONFIG, "source": "settings", "name": "Próba"})
        self.store.select(draft["id"])
        geometry = {"diameter_mm": .154, "step_mm": step, "strip_widths": [.3, .5, 1]}
        if strips is not None:
            geometry.update(strips=strips, strip_widths=sorted({row["width"] for row in strips}))
        self.store.record({
            **CONFIG, "trial_id": "measurement", "mode": "profile_test", "state": "completed",
            "profile": {"id": draft["id"], "fingerprint": draft["fingerprint"]},
            "geometry": geometry,
        })
        return {"source": "profile_test", "profile_id": draft["id"],
                "profile_fingerprint": draft["fingerprint"], "trial_id": "measurement",
                "confirmed": True}

    def test_four_strip_trial_requires_and_preserves_the_measured_orientation(self):
        strips = [{"orientation": direction, "width": width, "length": 1.45}
                  for direction in ("horizontal", "vertical") for width in (.3, .5)]
        for method, orientation, width, measurement, expected in (
            ("strip", "vertical", .3, {"measured_width": .29}, .164),
            ("groove", "horizontal", .5, {"measured_groove": .15}, .15),
        ):
            with self.subTest(method=method):
                payload = {**self.profile_test_measurement(strips=strips), **measurement,
                           "calibration_method": method, "width": width}
                for invalid in ({}, {"strip_orientation": "diagonal"},
                                {"strip_orientation": orientation, "width": 1}):
                    with self.assertRaisesRegex(ValueError, "szerokość i kierunek"):
                        self.store.update({**payload, **invalid})
                saved = self.store.update({**payload, "strip_orientation": orientation})
                observation = saved["observations"][0]
                self.assertEqual(observation["width"], width)
                self.assertEqual(observation["strip_orientation"], orientation)
                self.assertAlmostEqual(groove_width(saved), expected)
                self.assertEqual(ProfileStore(self.path).active, saved)

    def test_strip_alone_sets_width_without_a_groove_attestation(self):
        payload = self.profile_test_measurement()
        saved = self.store.update({**payload, "calibration_method": "strip",
                                   "width": 1, "measured_width": .8})
        self.assertAlmostEqual(groove_width(saved), .354)
        self.assertNotIn("groove_verification", saved)
        observation = saved["observations"][0]
        self.assertEqual(observation["calibration_method"], "strip")
        self.assertNotIn("groove_measurement", observation)
        self.assertEqual(ProfileStore(self.path).active, saved)

    def test_standalone_groove_uses_direct_measurement_without_a_strip(self):
        payload = self.profile_test_measurement()
        for invalid in ({"measured_groove": .154}, {"measured_groove": True},
                        {"trial_id": "old"}, {"confirmed": False},
                        {"calibration_method": "both"}):
            with self.assertRaises(ValueError):
                self.store.update({**payload, "calibration_method": "groove",
                                   "measured_groove": .15, **invalid})
        saved = self.store.update({**payload, "calibration_method": "groove",
                                   "measured_groove": .15})
        self.assertAlmostEqual(groove_width(saved), .15)
        self.assertNotIn("measured_width", saved["observations"][0])
        self.assertEqual(saved["groove_verification"]["evidence"], groove_evidence(saved))
        self.assertEqual(ProfileStore(self.path).active, saved)

    def test_own_groove_calibrates_without_a_completed_test(self):
        existing_trials = self.store.status()["trials"]
        draft = self.store.create({**CONFIG, "source": "settings", "name": "Pomiar własny",
                                   "depth_passes": 3, "corner_feed": 25})
        self.store.select(draft["id"])
        payload = {"source": "profile_measurement", "profile_id": draft["id"],
                   "profile_fingerprint": draft["fingerprint"], "confirmed": True,
                   "calibration_method": "groove", "measured_groove": .3,
                   "passes": 2, "overlap_percent": 50, "used_diameter": .2,
                   "groove_continuous": True}
        for changes in ({"confirmed": False}, {"groove_continuous": False},
                        {"used_diameter": 0}, {"passes": True}, {"overlap_percent": 20},
                        {"profile_fingerprint": "stale"}):
            with self.assertRaises(ValueError):
                self.store.update({**payload, **changes})
        self.assertEqual(self.store.active, draft)
        saved = self.store.update(payload)
        row = saved["observations"][0]
        self.assertEqual(row["mode"], "manual_calibration")
        self.assertNotIn("state", row)
        self.assertNotIn("trial_id", row)
        self.assertNotIn("width", row)
        self.assertAlmostEqual(groove_width(saved), .2)
        self.assertEqual(saved["depth_passes"], 3)
        self.assertEqual(saved["conditions"], draft["conditions"])
        self.assertEqual(saved["groove_verification"]["evidence"], groove_evidence(saved))
        self.assertEqual(ProfileStore(self.path).active, saved)
        self.assertEqual(self.store.status()["trials"], existing_trials)

    def test_clear_calibration_keeps_settings_and_requires_confirmation(self):
        draft = self.store.create({**CONFIG, "source": "settings", "name": "Frez V",
                                   "depth_passes": 3, "corner_feed": 25, "outline_feed": 40})
        self.store.select(draft["id"])
        saved = self.store.update({
            "source": "profile_measurement", "profile_id": draft["id"],
            "profile_fingerprint": draft["fingerprint"], "confirmed": True,
            "calibration_method": "groove", "measured_groove": .2,
            "passes": 1, "overlap_percent": 0,
        })
        request = {"source": "clear_calibration", "profile_id": saved["id"],
                   "profile_fingerprint": saved["fingerprint"]}
        with self.assertRaises(ValueError):
            self.store.update(request)
        self.assertEqual(self.store.active, saved)
        cleared = self.store.update({**request, "confirmed": True})
        for key in ("id", "name", "depth", "conditions", "depth_passes",
                    "corner_feed", "outline_feed"):
            self.assertEqual(cleared[key], saved[key])
        self.assertTrue(cleared["draft"])
        self.assertIsNone(cleared["model"])
        self.assertEqual(cleared["observations"], [])
        self.assertNotIn("groove_verification", cleared)
        self.assertNotEqual(cleared["fingerprint"], saved["fingerprint"])
        self.assertEqual(ProfileStore(self.path).active, cleared)
        with self.assertRaises(ValueError):
            self.store.update({**request, "confirmed": True})

    def test_own_strip_uses_current_profile_width_as_the_default_basis(self):
        draft = self.store.create({**CONFIG, "source": "settings", "name": "Pasek"})
        self.store.select(draft["id"])
        nominal = tool_diameter(CONFIG, CONFIG["depth"])
        payload = {"source": "profile_measurement", "profile_id": draft["id"],
                   "profile_fingerprint": draft["fingerprint"], "confirmed": True,
                   "calibration_method": "strip", "width": .5, "strip_orientation": "vertical",
                   "measured_width": .45, "passes": 1, "overlap_percent": 0}
        first = self.store.update(payload)
        self.assertAlmostEqual(groove_width(first), nominal + .05)
        self.assertNotIn("groove_verification", first)
        # A second measurement uses the width that generated its paths.
        second = self.store.update({**payload, "profile_fingerprint": first["fingerprint"],
                                    "measured_width": .49})
        self.assertAlmostEqual(groove_width(second), nominal + .06)
        self.assertEqual(ProfileStore(self.path).active, second)

    def test_divergent_optional_measurement_requires_ack_and_is_not_in_the_model(self):
        for method, expected in (("groove", .15), ("strip", .354)):
            with self.subTest(method=method):
                payload = {**self.profile_test_measurement(), "calibration_method": method,
                           "width": 1, "measured_width": .8, "measured_groove": .15}
                with self.assertRaisesRegex(ValueError, "rozbieżne"):
                    self.store.update(payload)
                saved = self.store.update({**payload, "accept_disagreement": True})
                self.assertAlmostEqual(groove_width(saved), expected)
                row = saved["observations"][0]
                self.assertEqual("measured_width" in row, method == "strip")
                self.assertEqual("groove_measurement" in row, method == "groove")

    def test_double_groove_requires_continuity_and_subtracts_saved_step(self):
        payload = {**self.profile_test_measurement(step=.1), "calibration_method": "groove",
                   "measured_groove": .31, "step_mm": .2}
        with self.assertRaisesRegex(ValueError, "ciągły"):
            self.store.update(payload)
        with self.assertRaises(ValueError):
            self.store.update({**payload, "measured_groove": .19, "groove_continuous": True})
        saved = self.store.update({**payload, "groove_continuous": True})
        self.assertAlmostEqual(groove_width(saved), .21)
        self.assertEqual(saved["observations"][0]["groove_measurement"],
                         {"total_mm": .31, "step_mm": .1})

    def test_stale_or_invented_groove_confirmation_is_rejected(self):
        profile = self.activate()
        payload = {**self.payload, "profile_id":profile["id"],
                   "profile_fingerprint":profile["fingerprint"]}
        confirmation = {"evidence":groove_evidence(profile),
                        "diameter_mm":groove_width(profile)}
        invalid = [True, {}, {**confirmation,"diameter_mm":float("nan")},
                   {**confirmation,"diameter_mm":.14}]
        for value in invalid:
            with self.assertRaises(ValueError):
                self.store.update({**payload,"groove_confirmation":value})
        for change in ({"depth":.1}, {"samples":[
                {"trial_id":"1","measured_width":.95},
                {"trial_id":"2","measured_width":1}]}):
            with self.assertRaises(ValueError):
                self.store.update({**payload,**change,
                                   "groove_confirmation":confirmation})
        self.assertEqual(self.store.active,profile)

    def test_manual_confirmation_binds_conditions_and_preserves_old_profiles(self):
        payload = {**CONFIG,"source":"manual","name":"Pomiar",
                   "samples":[{"depth":.05,"width":.7,"measured_width":.5}]}
        profile = self.store.create(payload)
        confirmation = {"evidence":groove_evidence(profile),
                        "diameter_mm":groove_width(profile)}
        for change in ({"feed":80}, {"plunge":10}, {"power":500}, {"angle":60}):
            with self.assertRaises(ValueError):
                self.store.create({**payload,**change,"groove_confirmation":confirmation})
        copied = copy.deepcopy(confirmation)
        copied["evidence"]["samples"][0]["used_diameter"] += .01
        with self.assertRaises(ValueError):
            self.store.create({**payload,"groove_confirmation":copied})
        self.assertIsNone(ProfileStore(self.path).error)
        self.assertNotIn("groove_verification",ProfileStore(self.path).data["profiles"][0])

    def test_manual_profile_needs_no_recorded_trials(self):
        self.store.data["trials"] = []
        payload = {**CONFIG, "source": "manual", "name": "Ręczny",
                   "samples": [
                       {"depth": .05, "width": 1.1, "measured_width": 1,
                        "used_diameter": .1},
                       {"depth": .15, "width": 1.3, "measured_width": 1,
                        "used_diameter": .1},
                   ]}
        profile = self.store.create(payload)
        self.assertAlmostEqual(profile["model"]["slope"], 2)
        self.assertAlmostEqual(profile["model"]["intercept_mm"], .1)
        self.assertEqual(profile["observations"][0]["source"], "manual")
        self.assertEqual(self.store.data["trials"], [])
        self.assertEqual(self.store.active["id"], "default")
        self.assertEqual(ProfileStore(self.path).data["profiles"][0], profile)
        for key, value in (("tip", None), ("angle", 100), ("feed", 0)):
            with self.assertRaises(ValueError):
                self.store.create({**payload, key: value})
        for key, value in (("depth", ""), ("width", None),
                           ("used_diameter", float("nan")),
                           ("measured_width", 0)):
            rows = [payload["samples"][0], {**payload["samples"][1],
                                           key: value}]
            with self.assertRaises(ValueError):
                self.store.create({**payload, "samples": rows})

    def test_edit_keeps_one_list_entry_and_rejects_stale_cam(self):
        original = self.activate()
        updated = self.store.update({**self.payload, "profile_id":original["id"],
                                    "profile_fingerprint":original["fingerprint"],
                                    "name":"Nowe ustawienia", "depth":.1})
        self.assertEqual(updated["id"], original["id"])
        self.assertNotEqual(updated["fingerprint"], original["fingerprint"])
        self.assertEqual(len(self.store.data["profiles"]), 1)
        self.assertEqual(self.store.data["revisions"][0], original)
        self.assertNotIn("revisions", self.store.status())
        self.assertEqual(ProfileStore(self.path).active, updated)
        program = coupon([0,0],CONFIG)
        program["cam_profile"] = {"id":original["id"],
                                  "fingerprint":original["fingerprint"]}
        with self.assertRaises(ValueError):
            self.store.check_program(program,{})
        with self.assertRaises(ValueError):
            self.store.update({**self.payload,"profile_id":original["id"],
                               "profile_fingerprint":original["fingerprint"]})

    def test_manual_nominal_diameter_matches_the_default_generator(self):
        profile = self.store.create({**CONFIG, "source": "manual",
                                    "name": "Nominalny", "samples": [
            {"depth": .05, "width": 1, "measured_width": 1},
            {"depth": .15, "width": 1, "measured_width": 1},
        ]})
        for row in profile["observations"]:
            self.assertAlmostEqual(row["geometry"]["diameter_mm"],
                                   tool_diameter(CONFIG, row["depth"]))

    def test_confirmed_delete_active_invalidates_test_and_file_maps(self):
        cnc = Controller(profile_path=self.path.with_name("preset.json"))
        profile = cnc.calibration.profiles.create(self.payload)
        cnc.action("profile_select", {"profile_id": profile["id"]})
        cnc.surface.map_id, cnc.surface.valid = "file", True
        cnc.calibration.mode = "profile_test"
        cnc.calibration.scan.map_id, cnc.calibration.scan.valid = "test", True
        payload = {"profile_id":profile["id"],
                   "profile_fingerprint":profile["fingerprint"]}
        with self.assertRaises(ValueError):
            cnc.action("profile_delete", payload)
        cnc.action("profile_delete", {**payload,"confirmed":True})
        self.assertEqual(cnc.calibration.profiles.active["id"], "default")
        self.assertFalse(cnc.surface.valid)
        self.assertFalse(cnc.calibration.scan.valid)

    def test_one_measurement_preserves_tool_angle_and_offsets_diameter(self):
        profile = self.store.create({**CONFIG, "source": "manual",
                                    "name": "Jeden pomiar", "samples": [
            {"depth": .05, "width": .7, "measured_width": .5},
        ]})
        model = profile["model"]
        self.assertEqual(model["kind"], "single_offset")
        self.assertAlmostEqual(model["offset_mm"], .2)
        self.assertIsNone(model["rmse_mm"])
        self.store.select(profile["id"])
        for depth in (.03, .05, .1, .2):
            config = {**CONFIG, "depth": depth, "_calibration": profile}
            self.assertAlmostEqual(tool_diameter(config, depth),
                                   tool_diameter(CONFIG, depth) + .2)
            self.assertAlmostEqual(coupon([0, 0], config)["tool_geometry"][
                "strip_width_mm"], CONFIG["width"])
        self.assertEqual(ProfileStore(self.path).active, profile)

    def test_one_recorded_trial_can_create_a_profile(self):
        profile = self.store.create({"name": "Z jednej próby", "samples": [
            {"trial_id": "1", "measured_width": 1},
        ]})
        self.assertEqual(len(profile["observations"]), 1)
        self.assertEqual(profile["model"]["kind"], "single_offset")

    def test_one_point_cannot_generate_negative_diameters(self):
        profile = self.store.create({**CONFIG, "depth": .3, "source": "manual",
                                    "name": "Ujemna korekta", "samples": [
            {"depth": .3, "width": .5, "measured_width": .65},
        ]})
        self.store.select(profile["id"])
        with self.assertRaises(ValueError):
            self.store.resolve({**CONFIG, "depth": .01}, {
                "profile_id": profile["id"],
                "profile_fingerprint": profile["fingerprint"],
            })

    def test_custom_profile_controls_generated_strip_at_each_depth(self):
        profile = self.activate()
        payload = {"profile_id": profile["id"],
                   "profile_fingerprint": profile["fingerprint"]}
        for depth in (0.05, 0.1, 0.15):
            config = {**CONFIG, "depth": depth, "_calibration": profile}
            program = coupon([0, 0], config)
            geometry = program["tool_geometry"]
            self.assertAlmostEqual(geometry["diameter_mm"], 0.1 + 2 * depth)
            self.assertAlmostEqual(geometry["centreline_spacing_mm"]
                                   - geometry["diameter_mm"], 1)
            self.assertEqual(geometry["profile_id"], profile["id"])
        for change in ({"depth": 0.16}, {"feed": 75}, {"tip": 0.2}):
            with self.assertRaises(ValueError):
                self.store.resolve({**CONFIG, **change}, payload)
        with self.assertRaises(ValueError):
            self.store.resolve(CONFIG, {})

    def test_reject_bad_evidence(self):
        for samples in ([self.payload["samples"][0]] * 2,
                        [{"trial_id": "invented", "measured_width": 1}] * 2):
            with self.assertRaises(ValueError):
                self.store.create({**self.payload, "samples": samples})
        rows = [trial(1, 0.05, 1), trial(2, 0.05, 1)]
        with self.assertRaises(ValueError):
            fit_profile(rows)
        rows[1] = trial(2, 0.15, 1)
        for key, value in (("feed", 75), ("measured_width", float("nan"))):
            with self.assertRaises(ValueError):
                fit_profile([rows[0], {**rows[1], key: value}])

    def test_corruption_blocks_execution_and_preserves_file(self):
        profile = self.activate()
        text = self.path.read_text(encoding="utf-8")
        data = json.loads(text)
        data["profiles"][0]["model"]["slope"] = 9
        self.path.write_text(json.dumps(data), encoding="utf-8")
        before = self.path.read_bytes()
        broken = ProfileStore(self.path)
        self.assertTrue(broken.error)
        with self.assertRaises(ValueError):
            broken.resolve(CONFIG, {})
        with self.assertRaises(ValueError):
            broken.select(profile["id"])
        self.assertEqual(self.path.read_bytes(), before)

    def test_cam_identity_and_overrides(self):
        program = coupon([0, 0], CONFIG)
        self.store.check_program(program, {})
        profile = self.activate()
        with self.assertRaises(ValueError):
            self.store.check_program(program, {})
        marker = {"id": profile["id"],
                  "fingerprint": profile["fingerprint"]}
        program["cam_profile"] = marker
        self.store.check_program(program, {})
        for payload in ({"service_depth": True}, {"xy_feed": 100}):
            with self.assertRaises(ValueError):
                self.store.check_program(program, payload)
        self.store.select("default")
        with self.assertRaises(ValueError):
            self.store.check_program(program, {})
        content = "\n".join(row["code"] for row in program["lines"])
        header = (f"; BARK_BEETLE_PROFILE {marker['id']} "
                  f"{marker['fingerprint']}\n")
        self.assertEqual(parse_program("test.nc", header + content)[
            "cam_profile"], marker)
        for invalid in (header + header + content, content + "\n" + header):
            with self.assertRaises(ValueError):
                parse_program("test.nc", invalid)

    def test_selection_never_opens_usb_and_invalidates_maps(self):
        cnc = Controller(profile_path=self.path.with_name("preset.json"))
        profile = cnc.calibration.profiles.create(self.payload)
        cnc.surface.valid = True
        cnc.surface.map_id = "file-map"
        cnc.calibration.scan.valid = True
        cnc.calibration.scan.map_id = "service-map"
        with patch.object(cnc, "_status") as status:
            cnc.action("profile_select", {"profile_id": profile["id"]})
            status.assert_not_called()
        self.assertFalse(cnc.surface.valid)
        self.assertTrue(cnc.calibration.scan.valid)
        cnc.calibration.mode = "profile_test"
        cnc.action("profile_select", {"profile_id": "default"})
        self.assertFalse(cnc.calibration.scan.valid)
        self.assertIsNone(cnc.port)
        cnc.jobs.state = "running"
        with self.assertRaises(ValueError):
            cnc.action("profile_select", {"profile_id": "default"})
        cnc.jobs.state = "empty"
        cnc.port = object()
        cnc.report = {"state": "Jog"}
        with patch.object(cnc, "_status"), self.assertRaises(ValueError):
            cnc.action("profile_select", {"profile_id": "default"})

    def test_pc_helper_exports_and_tags_without_rewriting_paths(self):
        profile = self.activate()
        export = self.path.with_name("export.json")
        export.write_text(json.dumps({"version": 1, "profile": profile}),
                          encoding="utf-8")
        script = Path(__file__).resolve().parents[1] / (
            "scripts/calibration_cam.py"
        )
        result = subprocess.run(
            [sys.executable, str(script), str(export)],
            check=True, capture_output=True, text=True,
        )
        self.assertAlmostEqual(json.loads(result.stdout)[
            "tool_diameter_mm"], 0.2)
        program = coupon([0, 0], CONFIG)
        original = "\n".join(row["code"] for row in program["lines"])
        source = self.path.with_name("source.nc")
        output = self.path.with_name("tagged.nc")
        source.write_text(original, encoding="ascii")
        command = [sys.executable, str(script), str(export), "--tag",
                   str(source), "--output", str(output)]
        self.assertNotEqual(subprocess.run(
            command, capture_output=True
        ).returncode, 0)
        self.assertFalse(output.exists())
        subprocess.run(command + ["--confirm-cam-profile"], check=True,
                       capture_output=True)
        self.assertEqual(output.read_text(encoding="ascii").split("\n", 1)[1],
                         original)
        self.assertEqual(source.read_text(encoding="ascii"), original)

# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
