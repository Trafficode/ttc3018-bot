"""Diagnostics tests use synthetic status, never a live controller."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location(
    'recorder', Path(__file__).resolve().parents[1] /
    'scripts/record-cnc-diagnostics.py')
recorder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recorder)


class DiagnosticsTests(unittest.TestCase):
    def test_read_only_usb_console_records_only_firmware_events(self):
        from monitor.usb_console import UsbConsole
        from unittest.mock import Mock
        console = UsbConsole("fixture")
        port = Mock(in_waiting=8)
        port.read.side_effect = [b"private-key=never-log\n" + b"x"*600,
                                 b"Grbl 9.9\nrs", b"t:0xc (SW_CPU_RESET),boot:0x13\r\n",
                                 OSError("USB removal")]
        console.port = port
        with self.assertLogs(level="INFO") as records:
            for _ in range(4):
                console.drain()
        self.assertEqual(console.status()["last"]["event"], "ESP32 reset 0xc SW_CPU_RESET")
        self.assertNotIn("never-log", str(records.output))
        self.assertNotIn("Grbl 9.9", str(records.output))
        port.write.assert_not_called()
        port.close.assert_called_once()

    def test_correlated_evidence_and_journal_filter(self):
        status = recorder.diagnostic_status({"cnc":{"transport":"wifi", "awaiting_status":True,
            "tcp_recovery":{"disconnects":1}, "info":["$100=400.000", "wifi-key=private"]},
            "cnc_usb":{"available":True}})
        self.assertEqual(status["axisSettings"], ["$100=400.000"])
        self.assertTrue(status["cnc_usb"]["available"])
        self.assertTrue(status["cnc"]["awaiting_status"])
        self.assertNotIn("wifi-key", str(status))
        for message in ("usb 3-1: USB disconnect", "ch341-uart converter now attached to ttyUSB0"):
            self.assertEqual(recorder.journal_source({"_TRANSPORT":"kernel","MESSAGE":message}), "kernel")
        self.assertIsNone(recorder.journal_source({"_SYSTEMD_USER_UNIT":"ttc-monitor.service",
                                                   "MESSAGE":"Camera capture process ended"}))
    def test_credentials_and_unrelated_payload_are_excluded(self):
        result = recorder.diagnostic_status({
            'control_token': 'operator-secret', 'image': 'private-image',
            'cnc': {'connected': True, 'state': 'Idle', 'control_token': 'x',
                    'job': {'state': 'failed', 'error': 'ALARM:5',
                            'token': 'nested-secret'},
                    'calibration_profiles': {'token': 'profile-secret'}},
            'camera': {'ok': False, 'error': 'unavailable', 'frame': 'private'},
            'cam_preparing': False})
        encoded = json.dumps(result)
        self.assertNotIn('secret', encoded)
        self.assertNotIn('token', encoded)
        self.assertNotIn('private', encoded)
        self.assertEqual(result['cnc']['job']['error'], 'ALARM:5')
        self.assertEqual(result['cnc']['state'], 'Idle')

    def test_json_log_rotates_and_keeps_timestamped_machine_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            logger = recorder.open_log(Path(directory))
            handler = logger.handlers[-1]
            handler.maxBytes = 200
            try:
                for index in range(10):
                    recorder.emit(logger, 'status', sequence=index, cnc={
                        'state': 'Hold', 'job': {'state': 'paused'}})
                logs = list(Path(directory).glob('cnc-diagnostics.jsonl*'))
                self.assertGreater(len(logs), 1)
                self.assertLessEqual(len(logs), 6)
                record = json.loads((Path(directory) /
                                     'cnc-diagnostics.jsonl').read_text())
                self.assertEqual(record['sequence'], 9)
                self.assertEqual(record['cnc']['job']['state'], 'paused')
                self.assertIn('time', record)
            finally:
                handler.close()
                logger.removeHandler(handler)
