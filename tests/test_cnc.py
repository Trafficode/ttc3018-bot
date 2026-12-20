# ---------------------------------------------------------------------------
# test_cnc.py
# 2026-10-10
# - Hardware-free commands, connection freshness and safe disconnect tests.
# ---------------------------------------------------------------------------
"""Test manual CNC integration without opening USB or moving a machine."""

from socketserver import StreamRequestHandler, TCPServer
import threading
import time
import unittest
from unittest.mock import patch

from monitor.cnc import manual_command, parse_status
from controller_fixture import Controller


class FakePort:
    """Minimal serial fixture with prerecorded controller replies."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.writes = []
        self.closed = False

    def write(self, data):
        self.writes.append(data)

    @property
    def in_waiting(self):
        return 0

    def readline(self, size):
        if self.replies:
            return self.replies.pop(0).encode() + b"\n"
        return b""

    def close(self):
        self.closed = True


class CncTests(unittest.TestCase):
    """Verify bounded commands and conservative device failure handling."""

    def test_wifi_default_connects_and_reads_work_position_without_motion(self):
        commands = []
        replies = {
            b"?": b"<Idle|MPos:10,20,30|WCO:1,2,3>\r\n",
            b"$I\n": b"[VER:fixture]\r\nok\r\n",
            b"$$\n": b"$30=1000\r\n$32=0\r\nok\r\n",
            b"$G\n": b"[GC:G0 G54 G21 M5]\r\nok\r\n",
        }

        class GrblHandler(StreamRequestHandler):
            def handle(self):
                self.wfile.write(b"Grbl fixture\r\n")
                while (first := self.rfile.read(1)):
                    command = first if first == b"?" else first + self.rfile.readline()
                    commands.append(command)
                    reply = replies[command]
                    if command == b"$I\n":
                        self.wfile.write(reply[:6])
                        time.sleep(.24)  # Split the response across a read timeout.
                        self.wfile.write(reply[6:])
                    else:
                        self.wfile.write(reply)

        cnc = Controller()
        with TCPServer(("127.0.0.1", 0), GrblHandler) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with patch("monitor.cnc.WIFI_ADDRESS", server.server_address):
                    cnc.action("connect", {})
                status = cnc.status()
                self.assertEqual(status["transport"], "wifi")
                self.assertEqual(status["state"], "Idle")
                self.assertEqual(status["position"], [9, 18, 27])
                cnc.action("disconnect", {})
                self.assertIsNone(cnc.status()["transport"])
                self.assertEqual(commands, [b"?", b"$I\n", b"$$\n", b"$G\n", b"?", b"?", b"$G\n"])
            finally:
                if cnc.port is not None:
                    cnc.port.close()
                server.shutdown()
                worker.join(timeout=2)

    def test_tcp_retry_attempts_ten_times_with_two_second_spacing(self):
        cnc = Controller()
        cnc.port = FakePort([])
        cnc.transport = "wifi"
        with patch("monitor.cnc.time.monotonic", return_value=100) as clock, patch.object(
            cnc, "connect", side_effect=RuntimeError("temporary TCP failure")
        ) as connect:
            cnc._close("TCP timeout", link_failure=True)
            self.assertEqual(cnc.tcp_events["disconnects"], 1)
            for attempt in range(1, 11):
                clock.return_value = 100 + attempt * 2 - .01
                cnc.tick_tcp_retry()
                self.assertEqual(connect.call_count, attempt-1)
                clock.return_value += .01
                cnc.tick_tcp_retry()
                self.assertEqual(connect.call_count, attempt)
            self.assertIsNone(cnc.tcp_retry_at)
            self.assertTrue(all(call.args == ("wifi",) for call in connect.call_args_list))

    def test_failed_wifi_does_not_fall_back_to_usb(self):
        cnc = Controller()
        with patch("monitor.cnc.GrblTcp", side_effect=OSError("unreachable")) as tcp, patch("serial.Serial") as usb:
            with self.assertRaisesRegex(RuntimeError, "Wi-Fi"):
                cnc.action("connect", {"transport": "wifi"})
            usb.assert_not_called()
            with self.assertRaises(ValueError):
                cnc.action("connect", {"transport": "arbitrary"})
            self.assertEqual(tcp.call_count, 1)
        self.assertFalse(cnc.status()["connected"])

    def test_usb_can_still_be_explicitly_selected(self):
        cnc = Controller()
        port = FakePort(["<Idle|WPos:1,2,3>", "[VER:fixture]", "ok",
                         "$30=1000", "$32=0", "ok", "[GC:G0 G54 M5]", "ok",
                         "<Idle|WPos:1,2,3>"])
        with patch("serial.Serial", return_value=port), patch("monitor.cnc.GrblTcp") as tcp, patch("monitor.cnc.time.sleep"), patch.object(port, "open", create=True):
            cnc.action("connect", {"transport": "usb"})
            tcp.assert_not_called()
        self.assertTrue(cnc.status()["usb_console"]["active"])
        self.assertEqual(cnc.status()["transport"], "usb")
        self.assertEqual(cnc.status()["position"], [1, 2, 3])

    def test_project_datum_blocks_probe_and_start_before_any_serial_write(self):
        cnc = Controller()
        cnc.port = FakePort([])
        cnc.jobs.program = {"pcb_flow": {"projectSetupId": "setup", "datumId": "old"}}
        for action in ("probe_start", "surface_start", "job_start"):
            with self.assertRaisesRegex(ValueError, "zero X/Y"):
                cnc.action(action, {})
        self.assertEqual(cnc.port.writes, [])

    def test_project_datum_survives_z_only_but_not_xy_or_disconnect(self):
        cnc = Controller()
        datum = {"id": "current", "setupId": "setup", "offset": [12, 18]}
        cnc.project_datum = datum.copy()
        cnc._accept_status("<Idle|MPos:12,18,6|WCO:12,18,5>")
        self.assertEqual(cnc.project_datum, datum)
        cnc._accept_status("<Idle|MPos:12,18,6|WCO:12,18,5.5>")
        self.assertEqual(cnc.project_datum, datum)
        cnc._accept_status("<Idle|MPos:12,18,6|WCO:12.01,18,5.5>")
        self.assertIsNone(cnc.project_datum)
        cnc.project_datum = datum.copy()
        cnc._close("fixture disconnect")
        self.assertIsNone(cnc.project_datum)

    def test_project_live_offset_recheck_rejects_changed_xy(self):
        cnc = Controller()
        cnc.port = FakePort([])
        cnc.project_datum = {"id": "current", "setupId": "setup", "offset": [12, 18]}
        cnc.jobs.program = {"pcb_flow": {"projectSetupId": "setup", "datumId": "current"}}
        with patch.object(cnc, "_line", return_value=["[G54:12,18,5]", "[G92:0,0,0]", "[TLO:0]"]):
            cnc.check_project_datum()
        with patch.object(cnc, "_line", return_value=["[G54:13,18,5]", "[G92:0,0,0]", "[TLO:0]"]):
            with self.assertRaisesRegex(ValueError, "zmieniło"):
                cnc.check_project_datum()
        self.assertIsNone(cnc.project_datum)

    def test_stale_reading_keeps_connection_but_hides_position(self):
        cnc = Controller()
        cnc.port = FakePort(["<Idle|WPos:1,2,3>"])
        cnc._status()
        cnc.report_time = time.monotonic() - 3
        status = cnc.status()
        self.assertTrue(status["connected"])
        self.assertFalse(status["fresh"])
        self.assertIsNone(status["state"])
        self.assertIsNone(status["position"])

    def test_disconnect_checks_idle_and_m5_then_clears_data(self):
        cnc = Controller()
        port = FakePort([
            "<Idle|WPos:1,2,3>", "[GC:G0 G54 G17 G21 M5]", "ok",
        ])
        cnc.port = port
        cnc.info = ["old firmware"]
        cnc.offset = [1, 2, 3]
        cnc.action("disconnect", {})
        self.assertTrue(port.closed)
        self.assertEqual(port.writes, [b"?", b"$G\n"])
        self.assertFalse(cnc.status()["connected"])
        self.assertFalse(cnc.status()["fresh"])
        self.assertIsNone(cnc.status()["position"])
        self.assertIsNone(cnc.offset)
        self.assertEqual(cnc.info, [])
        cnc.action("disconnect", {})
        self.assertEqual(port.writes, [b"?", b"$G\n"])

    def test_disconnect_rejects_busy_machine_without_closing(self):
        cnc = Controller()
        port = FakePort(["<Jog|WPos:1,2,3>"])
        cnc.port = port
        with self.assertRaises(ValueError):
            cnc.action("disconnect", {})
        self.assertFalse(port.closed)
        self.assertEqual(port.writes, [b"?"])

    def test_disconnect_rejects_running_or_unknown_spindle(self):
        for modal in ("[GC:G0 G54 M3 S300]", "[GC:G0 G54]"):
            cnc = Controller()
            port = FakePort(["<Idle|WPos:1,2,3>", modal, "ok"])
            cnc.port = port
            with self.assertRaises(ValueError):
                cnc.action("disconnect", {})
            self.assertFalse(port.closed)
            self.assertEqual(port.writes, [b"?", b"$G\n"])

    def test_disconnect_reset_closes_without_commands_or_retry(self):
        cnc = Controller()
        port = FakePort(["Grbl 1.1h"])
        cnc.port = port
        with self.assertRaises(RuntimeError):
            cnc.action("disconnect", {})
        self.assertTrue(port.closed)
        self.assertEqual(port.writes, [b"?"])

    def test_commands(self):
        self.assertEqual(
            manual_command("jog", {"axis": "Z", "distance": -0.1,
                                   "feed": 100}),
            "$J=G91 G21 Z-0.1 F100",
        )
        self.assertEqual(manual_command("zero_z", {}), "G10 L20 P1 Z0")
        self.assertEqual(manual_command("spindle_off", {}), "M5")
        self.assertEqual(
            manual_command("spindle_on", {"power": 300}), "M3 S300",
        )

    def test_invalid_commands(self):
        for action in ("home", "reset", "unlock", "start", "G0 X50"):
            with self.assertRaises(ValueError):
                manual_command(action, {})
        for distance in (0, 301, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                manual_command("jog", {
                    "axis": "X", "distance": distance, "feed": 100,
                })
        with self.assertRaises(ValueError):
            manual_command("jog", {
                "axis": "X\nM3", "distance": 1, "feed": 100,
            })

    def test_work_position_and_cached_offset(self):
        cnc = Controller()
        cnc.port = FakePort([
            "<Idle|MPos:10,20,30|WCO:1,2,3>",
            "<Idle|MPos:11,22,33>",
        ])
        cnc._status()
        self.assertEqual(cnc.status()["position"], [9, 18, 27])
        cnc._status()
        self.assertEqual(cnc.status()["position"], [10, 20, 30])

    def test_custom_jog_distance_and_axis_limits(self):
        self.assertEqual(manual_command("jog", {
            "axis": "X", "distance": 2.5, "feed": 75,
        }), "$J=G91 G21 X2.5 F75")
        self.assertEqual(manual_command("jog", {
            "axis": "Y", "distance": -25, "feed": 100,
        }), "$J=G91 G21 Y-25 F100")
        for axis, distance in (("Z", 10.01), ("Y", 180.01),
                               ("X", 300.01), ("X", .001)):
            with self.assertRaises(ValueError):
                manual_command("jog", {"axis": axis,
                                       "distance": distance, "feed": 100})
        cnc = Controller()
        self.assertEqual(cnc.status()["jog_limits_mm"],
                         {"X": 300, "Y": 180, "Z": 10})
        self.assertIsNone(cnc.status()["geometry_model"]["correction"])

    def test_unknown_position_is_not_zero(self):
        cnc = Controller()
        cnc.port = FakePort(["<Idle|MPos:10,20,30>"])
        cnc._status()
        self.assertIsNone(cnc.status()["position"])
        with self.assertRaises(ValueError):
            parse_status("<Idle|WPos:nan,1,2>")

    def test_usb_console_is_not_opened_by_loading_the_service(self):
        cnc = Controller()
        with patch("serial.Serial") as serial:
            self.assertFalse(cnc.status()["usb_console"]["active"])
            serial.assert_not_called()

    def test_usb_sender_reuses_the_open_diagnostic_port(self):
        cnc = Controller()
        port = FakePort(["<Idle|WPos:1,2,3>", "[VER:fixture]", "ok",
                         "$30=1000", "$32=0", "ok", "[GC:G0 G54 M5]", "ok",
                         "<Idle|WPos:1,2,3>"])
        cnc.usb_console.port = port
        with patch("serial.Serial") as serial:
            cnc.connect("usb")
            cnc._close("fixture")
            serial.assert_not_called()
        self.assertTrue(cnc.status()["usb_console"]["active"])
        self.assertFalse(port.closed)

    def test_busy_machine_rejects_motion(self):
        cnc = Controller()
        cnc.port = FakePort(["<Run|WPos:1,2,3>"])
        with self.assertRaises(ValueError):
            cnc.action("jog", {"axis": "X", "distance": 1, "feed": 100})
        self.assertEqual(cnc.port.writes, [b"?"])

    def test_acknowledged_manual_command(self):
        cnc = Controller()
        cnc.port = FakePort([
            "<Idle|WPos:0,0,0>", "[GC:G0 G54 G17 G21]", "ok",
            "ok", "<Jog|WPos:0.1,0,0>",
        ])
        cnc.action("jog", {"axis": "X", "distance": 0.1, "feed": 100})
        self.assertIn(b"$J=G91 G21 X0.1 F100\n", cnc.port.writes)
        self.assertEqual(cnc.status()["state"], "Jog")

    def test_wifi_late_position_after_jog_keeps_link_and_never_repeats_motion(self):
        cnc = Controller()
        cnc.transport = "wifi"
        cnc.port = FakePort(["<Idle|WPos:0,0,0>", "[GC:G0 G54 G21]", "ok", "ok"])
        clock = [100.]
        original_read = cnc._read

        def delayed_read(*, starting=False):
            clock[0] += .2
            return original_read(starting=starting)

        with patch("monitor.cnc.time.monotonic", side_effect=lambda: clock[0]), patch.object(cnc, "_read", delayed_read):
            jog = {"axis":"X", "distance":10, "feed":300}
            cnc.action("jog", jog)
            status = cnc.status()
            self.assertTrue(status["connected"] and status["awaiting_status"])
            self.assertFalse(status["fresh"])
            self.assertIsNone(status["position"])
            sent = cnc.port.writes[:]
            with self.assertRaisesRegex(ValueError, "aktualny odczyt"):
                cnc.action("jog", jog)
            cnc._manual_wifi_status()
            self.assertEqual(cnc.port.writes, sent)
            self.assertEqual(sent, [b"?", b"$G\n", b"$J=G91 G21 X10 F300\n", b"?"])
            cnc.action("jog_cancel", {})
            self.assertEqual(cnc.port.writes[len(sent):], [b"\x85"])
            cnc.port.replies.append("<Jog|WPos:5,0,0>")
            cnc._manual_wifi_status()
            self.assertEqual(cnc.status()["state"], "Jog")
            self.assertFalse(cnc.status()["awaiting_status"])
            self.assertEqual(cnc.tcp_events["disconnects"], 0)

    def test_wifi_manual_status_expires_and_socket_errors_propagate(self):
        cnc = Controller()
        cnc.transport = "wifi"
        cnc.port = FakePort([])
        cnc.manual_status_deadline = time.monotonic() - .1
        with self.assertRaisesRegex(TimeoutError, "4 s"):
            cnc._manual_wifi_status()
        self.assertEqual(cnc.port.writes, [])
        cnc.manual_status_deadline = None
        with patch.object(cnc, "_read", side_effect=ConnectionResetError("peer reset")):
            with self.assertRaises(ConnectionResetError):
                cnc._manual_wifi_status()
        self.assertIsNone(cnc.manual_status_deadline)

    def test_reset_closes_without_retry(self):
        cnc = Controller()
        port = FakePort(["Grbl 1.1h"])
        cnc.port = port
        with self.assertRaises(RuntimeError):
            cnc.action("spindle_off", {})
        self.assertTrue(port.closed)
        self.assertIsNone(cnc.port)
        self.assertEqual(port.writes, [b"?"])

    def test_jog_cancel_does_not_require_idle(self):
        cnc = Controller()
        cnc.port = FakePort(["<Jog|WPos:1,2,3>"])
        cnc.action("jog_cancel", {})
        self.assertEqual(cnc.port.writes, [b"\x85", b"?"])


if __name__ == "__main__":
    unittest.main()

# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
