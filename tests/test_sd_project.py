import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from monitor.project_journal import ProjectJournal
from monitor.sd_project import LEGACY_MISSING_FINISH_AT_END, SdProject


class SdPassConfirmationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.journal = ProjectJournal(Path(temp.name) / "project.sqlite3")
        self.data = {
            "cycle": {"id": "cycle", "datumId": "datum", "jobId": "job"},
            "passes": [
                {"name": "FIRST.NC", "number": 1, "end": [1, 2, 3], "stop": False},
                {"name": "SECOND.NC", "number": 2, "end": [0, 0, 2], "stop": False,
                 "content": "M30\n", "motion": {}},
            ],
            "phase": "review", "error": LEGACY_MISSING_FINISH_AT_END,
            "finished": 0, "park": [0, 0, 2], "offset": [-41, -2, 5],
            "retry": True, "receipt": {"mapId": "map"},
        }
        self.responses = {"$I": ["[VER:1.1h]"], "$G": ["[GC:G54 M5]"],
                          "$#": ["[G54:-41,-2,5]", "[G92:0,0,0]", "[TLO:0]"]}
        self.cnc = SimpleNamespace(
            journal=self.journal, project_cycle=SimpleNamespace(), port=Mock(),
            transport="wifi", _status=Mock(), _line=Mock(side_effect=self.responses.__getitem__),
            report={"state": "Idle", "position": [1, 2, 3], "probe_triggered": False},
            offset=self.data["offset"], pass_motion=Mock(), jobs=SimpleNamespace(job_id=None),
        )
        self.request = {"cycle_id": "cycle", "file": "FIRST.NC", "confirmed": True}

    def restore(self):
        self.journal.save_sd(self.data)
        return SdProject(self.cnc, "fixture")

    def test_time_estimate_is_shared_across_files_and_never_completes_an_sd_job(self):
        self.data.update(phase="running", error=None)
        self.assertNotIn("estimatedSeconds", self.restore().status())
        first, second = self.data["passes"]
        first["timeByReadOffset"] = [i * .5 for i in range(1001)]
        second["timeByReadOffset"] = [i * .1 for i in range(1001)]
        sd = self.restore()
        self.assertEqual(sd.status()["estimatedSeconds"], 600)
        self.assertNotIn("remainingSeconds", sd.status())
        sd.percent = 50
        self.assertEqual(sd.status()["remainingSeconds"], 350)
        sd.percent = 100
        self.assertEqual(sd.status()["finishedFiles"], 0)
        self.assertEqual(sd.status()["remainingSeconds"], 100)
        sd.change("waiting", finished=1)
        self.assertEqual(sd.status()["remainingSeconds"], 100)
        sd.change("running")
        self.assertNotIn("remainingSeconds", sd.status())
        self.assertEqual(sd.phase, "running")
        sd.change("stopped")
        self.assertNotIn("estimatedSeconds", sd.status())

    @patch("monitor.sd_project.upload_pass")
    def test_existing_review_survives_restart_and_starts_only_the_next_file(self, upload):
        sd = self.restore()
        self.assertTrue(sd.status()["canConfirmPass"])
        sd.observe("Grbl 1.1h", starting=True)
        status = sd.confirm_pass(self.request)
        self.assertEqual((status["finished"], status["phase"]), (1, "between"))
        self.assertEqual(self.journal.restore_sd()["operatorConfirmations"][0]["file"], "FIRST.NC")
        self.cnc.port.write.assert_not_called()
        with self.assertRaises(ValueError):
            sd.confirm_pass(self.request)
        sd.begin_upload()
        sd.transfer.result(timeout=2)
        upload.assert_called_once_with("fixture", "SECOND.NC", "M30\n")
        sd.start_uploaded()
        self.cnc.port.write.assert_called_once_with(b"$SD/Run=/SECOND.NC\n")
        self.cnc.report["position"] = [0, 0, 2]
        sd.observe("SD Print Finish!")
        sd.tick_file(self.cnc.report, 0)
        self.assertEqual((sd.phase, sd.status()["finished"]), ("completed", 2))
        self.assertEqual(self.journal.receipt("job")["operatorConfirmations"][0]["file"], "FIRST.NC")

    def test_explicit_pause_still_waits_after_confirmation_and_restart(self):
        self.data["passes"][1]["stop"] = True
        sd = self.restore()
        self.assertTrue(sd.status()["nextPassPauses"])
        sd.confirm_pass(self.request)
        sd = SdProject(self.cnc, "fixture")
        self.assertEqual((sd.phase, sd.status()["finished"]), ("waiting", 1))
        self.cnc.port.write.assert_not_called()
        sd.authorize({"cycle_id": "cycle", "confirmed": True})
        self.assertEqual(sd.phase, "between")

    def test_a_group_counts_all_its_passes_only_after_the_file_is_confirmed(self):
        self.data["passes"][0]["lastNumber"] = 2
        self.data["passes"][1].update(number=3, lastNumber=3, stop=True)
        sd = self.restore()
        self.assertEqual((sd.status()["finished"], sd.status()["lastPassNumber"]), (0, 2))
        status = sd.confirm_pass(self.request)
        self.assertEqual((status["finished"], status["total"], status["finishedFiles"]), (2, 3, 1))
        self.assertEqual(status["phase"], "waiting")
        self.cnc.port.write.assert_not_called()

    def test_confirmation_requires_exact_file_idle_position_spindle_and_offsets(self):
        sd = self.restore()
        with self.assertRaises(ValueError):
            sd.confirm_pass({**self.request, "file": "SECOND.NC"})
        for key, value in (("position", [0, 0, 2]), ("state", "Run"),
                           ("sdFile", "/FIRST.NC"), ("probe_triggered", True)):
            previous = self.cnc.report.copy()
            with self.subTest(key=key):
                self.cnc.report[key] = value
                with self.assertRaises(ValueError):
                    sd.confirm_pass(self.request)
                self.cnc.report = previous
        for command, response in (("$G", ["[GC:G54 M3]"]),
                                  ("$#", ["[G54:-41,-2,6]", "[G92:0,0,0]", "[TLO:0]"])):
            with self.subTest(command=command):
                previous = self.responses[command]
                self.responses[command] = response
                with self.assertRaises(ValueError):
                    sd.confirm_pass(self.request)
                self.responses[command] = previous
        sd.observe("ALARM:1")
        sd = SdProject(self.cnc, "fixture")
        self.assertFalse(sd.status()["canConfirmPass"])
        with self.assertRaises(ValueError):
            sd.confirm_pass(self.request)
        self.assertEqual(self.journal.restore_sd()["finished"], 0)
        self.cnc.port.write.assert_not_called()

    def test_offer_confirmation_only_if_exact_file_was_seen_running(self):
        self.data.update(phase="running", error=None)
        sd = self.restore()
        with self.assertRaises(ValueError):
            sd.tick_file(self.cnc.report, sd.deadline)
        run = {"state": "Run", "position": [4, 5, 6], "sdFile": "/FIRST.NC"}
        sd.tick_file(run, 0)
        sd.tick_file(self.cnc.report, sd.deadline)
        self.assertTrue(SdProject(self.cnc, "fixture").status()["canConfirmPass"])

    def test_retry_uses_the_same_unconfirmed_file_at_the_saved_start(self):
        self.data.update(phase="running", error=None, finished=1)
        sd = self.restore()
        sd.tick_file(self.cnc.report, sd.deadline)
        self.assertTrue(SdProject(self.cnc, "fixture").status()["canRetryFile"])
        request = {"cycle_id": "cycle", "file": "SECOND.NC", "confirmed": True}
        self.cnc.report["position"] = [2, 2, 3]
        with self.assertRaises(ValueError):
            sd.authorize(request)
        self.cnc.report["position"] = [1, 2, 3]
        status = sd.authorize(request)
        self.assertEqual((status["phase"], status["file"], status["finished"]), ("between", "SECOND.NC", 1))
        self.cnc.port.write.assert_not_called()
