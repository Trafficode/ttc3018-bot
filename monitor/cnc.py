# ---------------------------------------------------------------------------
# cnc.py
# 2026-11-13
# - Single connection owner with explicit drill-tip overrun and fresh-Z gates.
# ---------------------------------------------------------------------------
"""Single-owner CNC access with bounded TCP retry and operator-authorized work."""

import copy
import logging
import math
import secrets
import threading
import time
from monitor.jobs import JobRunner, parse_program
from monitor.probes import ZProbe
from monitor.probe_settings import COMPENSATION_DEFAULTS, PROBE_MOTION_FIELDS, ProbeSettings
from monitor.surfaces import SurfaceScan
from monitor.project_grid import grid_status, require_grid
from monitor.compensation import compensate_program, live_offset
from monitor.feed import with_xy_feed
from monitor.pass_parking import append_tool_return, prepare_passes
from monitor.pass_motion import PassMotion
from monitor.calibration import Calibration, with_cut_depth
from monitor.profile_test import preview as profile_preview
from monitor.project_cycle import ProjectCycle
from monitor.project_journal import ProjectJournal
from monitor.sd_project import SdProject
from monitor.cnc_tcp import GrblTcp
from monitor.usb_console import UsbConsole
from monitor.isolation_recovery import checkpoint_execution, track_checkpoints

SERIAL_PATH = "/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0"
WIFI_ADDRESS = ("192.168.1.20", 23)
WIFI_ENDPOINT = "{}:{}".format(*WIFI_ADDRESS)
JOG_LIMITS_MM = {"X": 300, "Y": 180, "Z": 10}
LINK_LOST = "Połączenie CNC zostało przerwane."
TCP_RETRY_COUNT = 10
TCP_RETRY_SECONDS = 2


class ReplyTimeout(TimeoutError, RuntimeError):
    """Keep synchronous command failure handling and identify a lost TCP reply."""


class StatusReportTimeout(TimeoutError):
    """The socket stayed open but no complete GRBL status arrived."""


def parse_status(line):
    """Parse GRBL positions; work coordinates require WPos or MPos and WCO."""
    if not line.startswith("<") or not line.endswith(">"):
        raise ValueError("Invalid status report")
    parts = line[1:-1].split("|")
    result = {"state": parts[0], "position": None, "offset": None,
              "probe_triggered": False}
    values = {}
    for part in parts[1:]:
        key, _, value = part.partition(":")
        if key == "Pn":
            result["probe_triggered"] = "P" in value
        if key == "SD":
            percent, comma, filename = value.partition(",")
            if comma and filename:
                try:
                    percent = float(percent)
                except ValueError:
                    continue
                if 0 <= percent <= 100:
                    result.update(sdFile=filename.strip(), sdPercent=percent)
        if key in ("MPos", "WPos", "WCO"):
            coordinates = [float(item) for item in value.split(",")[:3]]
            if len(coordinates) != 3:
                raise ValueError("Invalid position")
            if not all(math.isfinite(item) for item in coordinates):
                raise ValueError("Nonfinite position")
            values[key] = coordinates
    result.update(values)
    return result


def manual_command(action, payload):
    """Build only allowlisted commands; user input cannot contain G-code."""
    if action == "jog":
        axis = payload.get("axis")
        distance = float(payload.get("distance", 0))
        feed = float(payload.get("feed", 0))
        if axis not in ("X", "Y", "Z"):
            raise ValueError("Invalid axis")
        if not math.isfinite(distance) or not (
            0.01 <= abs(distance) <= JOG_LIMITS_MM[axis]
        ):
            raise ValueError(
                f"Krok osi {axis}: 0,01–{JOG_LIMITS_MM[axis]} mm."
            )
        if not math.isfinite(feed) or not 1 <= feed <= 300:
            raise ValueError("Feed must be 1 to 300 mm/min")
        return f"$J=G91 G21 {axis}{distance:g} F{feed:g}"
    if action == "zero_xy":
        return "G10 L20 P1 X0 Y0"
    if action == "zero_z":
        return "G10 L20 P1 Z0"
    if action == "spindle_on":
        power = int(payload.get("power", 0))
        if not 1 <= power <= 1000:
            raise ValueError("Power must be 1 to 1000; it is not RPM")
        return f"M3 S{power}"
    if action == "spindle_off":
        return "M5"
    raise ValueError("Unsupported action")


class Controller:
    """Serialize polling and commands through one connection owner."""

    def __init__(self, profile_path=None):
        self.lock = threading.RLock()
        self.command_revision = secrets.token_hex(16)
        self.usb_console = UsbConsole(SERIAL_PATH)
        self.port = None
        self.transport = None
        self.report = None
        self.report_time = None
        self.manual_status_deadline = None
        self.offset = None
        self.project_datum = None
        self.project_grid = None
        self.error = "Niepodłączona — połącz przy maszynie."
        self.info = []
        self.jobs = JobRunner()
        self.probe = ZProbe()
        self.surface = SurfaceScan()
        self.last_probe = self.probe
        self.probe_tested = False
        self.calibration = Calibration(profile_path)
        self.pass_motion = PassMotion(self.calibration.profile_path.with_name("pass-motion-restore.json"))
        self.profile_preview_cache = None
        self.probe_settings = ProbeSettings(
            self.calibration.profile_path.with_name("probe-settings.json"))
        self.project_cycle = ProjectCycle()
        self.journal = ProjectJournal(self.calibration.profile_path.with_name("wifi-project.sqlite3"))
        self.isolation_recovery = None
        self.journal_error = None
        try:
            saved = self.journal.restore()
            if saved:
                self.isolation_recovery = saved
                self.bind_saved_job(saved)
                self.jobs.error = "Etap przerwany przez restart serwisu."
                self.record_interruption(saved, "restart", self.jobs.error)
        except Exception as error:
            logging.exception("Cannot read CNC project journal")
            self.journal_error = f"Nie można odczytać historii obróbki: {error}"
        self.tcp_events = {"epoch": secrets.token_hex(8), "disconnects": 0, "returns": 0, "resumes": 0}
        self.tcp_retry_at = None
        self.tcp_attempt = 0
        self.tcp_lost = False
        self.sd = SdProject(self, WIFI_ADDRESS[0])
        if self.sd.active() and self.sd.data["retry"]:
            self.tcp_retry_at = time.monotonic()

    def _close(self, error, *, link_failure=False):
        sd_active = self.sd.active()
        if self.transport == "wifi" and hasattr(self.port, "traffic"):
            logging.info("CNC TCP final observation: %s", self.port.traffic())
        if self.port is not None and link_failure:
            logging.warning("CNC link lost: transport=%s last_state=%s reason=%s",
                            self.transport, (self.report or {}).get("state"), error)
        elif self.port is not None:
            logging.info("CNC connection closed: transport=%s last_state=%s reason=%s",
                         self.transport, (self.report or {}).get("state"), error)
        if link_failure and self.port is not None and self.transport == "wifi":
            self.tcp_events["disconnects"] += 1
            self.tcp_lost = True
            self.tcp_attempt = 0
            if ((sd_active and self.sd.data["retry"]) or
                    (not sd_active and self.probe_settings.values["tcp_auto_reconnect"])):
                self.tcp_retry_at = time.monotonic() + TCP_RETRY_SECONDS
        if sd_active and link_failure:
            self.sd.lost(error)
            if not self.sd.data["retry"]:
                self.tcp_retry_at = None
        if self.project_cycle.active() and not sd_active:
            self.project_cycle.fail(error)
        self.calibration.cancel_cycle()
        self.calibration.invalidate("Połączenie CNC zostało przerwane.")
        self.project_grid = None
        if not (sd_active and link_failure):
            self.project_datum = None
            if self.surface.valid:
                self.surface.invalidate(LINK_LOST)
        self.probe_tested = False
        if self.port is not None and self.port is not self.usb_console:
            self.port.close()
        self.port = None
        self.transport = None
        self.report = None
        self.report_time = None
        self.manual_status_deadline = None
        self.offset = None
        self.error = error
        if not (sd_active and link_failure):
            self.info = []

    def _read(self, *, starting=False):
        line = self.port.readline(1025)
        if len(line) > 1024:
            raise RuntimeError("Oversized controller reply")
        decoded = line.decode("ascii", errors="replace").strip()
        self.sd.observe(decoded, starting=starting)
        return decoded

    def _status(self, starting=False):
        if self.manual_status_deadline is not None:
            raise ValueError("Poczekaj na aktualny odczyt CNC.")
        self.port.write(b"?")
        self._wait_status(time.monotonic() + 2, starting)

    def _wait_status(self, deadline, starting=False):
        while time.monotonic() < deadline:
            line = self._read(starting=starting)
            if line.startswith("<"):
                self._accept_status(line)
                return
            if starting and line.startswith("Grbl"):
                saved = self.isolation_recovery
                if saved and saved.get("interruption"):
                    saved["interruption"]["stable_xy"] = None
                continue
            if line.startswith(("Grbl", "ALARM:")):
                if self.sd.active():
                    continue
                raise RuntimeError("Controller reset or alarm: " + line)
        raise StatusReportTimeout("Brak aktualnego statusu CNC.")

    def _manual_wifi_status(self):
        """One outstanding read-only query. Yield the lock between late reads."""
        deadline = self.manual_status_deadline
        if deadline is None:
            try:
                self._status()
            except StatusReportTimeout:
                self.manual_status_deadline = time.monotonic() + 2
                logging.warning("CNC Wi-Fi status delayed: last_state=%s", (self.report or {}).get("state"))
            return
        if time.monotonic() < deadline:
            try:
                self._wait_status(min(deadline, time.monotonic() + .2))
            except StatusReportTimeout:
                return
            self.manual_status_deadline = None
            logging.info("CNC Wi-Fi status returned without reconnect")
            return
        raise StatusReportTimeout("Brak raportu stanu przez 4 s na otwartym połączeniu Wi-Fi.")

    def _accept_status(self, line):
        """Update cached coordinates from either polling or the job reader."""
        report = parse_status(line)
        if report["state"].split(":")[0] in ("Alarm", "Home", "Check", "Sleep"):
            self.project_grid = None
        if report["probe_triggered"] and not self.last_probe.active() and (
            not self.jobs.active() and not self.calibration.runner.active()
        ):
            self.probe_tested = True
        if "WCO" in report:
            self.offset = report["WCO"]
            if self.project_datum and any(abs(a-b) > .002 for a, b in zip(
                self.offset[:2], self.project_datum["offset"]
            )):
                self.project_datum = None
                self.project_grid = None
            scan = self.calibration.scan
            if scan.offset is not None and any(
                abs(a - b) > 0.002 for a, b in zip(self.offset, scan.offset)
            ):
                self.calibration.invalidate("Zero materiału zmieniło się.")
                if self.calibration.runner.active():
                    raise RuntimeError("Zero zmieniło się podczas próby.")
            if self.surface.valid and any(abs(a - b) > 0.002 for a, b in zip(
                self.offset, self.surface.offset
            )):
                self.surface.invalidate("Zero materiału zmieniło się.")
                if self.jobs.active() and self.jobs.status()["compensated"]:
                    raise RuntimeError(
                        "Zero mapy zmieniło się podczas programu."
                    )
        position = report.get("WPos")
        if position is None and "MPos" in report and self.offset is not None:
            position = []
            for index in range(3):
                position.append(report["MPos"][index] - self.offset[index])
        report["position"] = position
        self.report = report
        self.report_time = time.monotonic()

    def _line(self, command):
        self.port.write((command + "\n").encode("ascii"))
        replies = []
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            line = self._read()
            if line == "ok":
                return replies
            if line.startswith(("error:", "ALARM:", "Grbl")):
                raise RuntimeError(line)
            if line:
                replies.append(line)
        # Never retry: the command may already have been executed.
        raise ReplyTimeout("Reply timeout; command outcome unknown")

    def connect(self, transport="wifi", *, log_usb=False):
        """Open the selected link only after an explicit operator request."""
        with self.lock:
            if self.port is not None:
                raise ValueError("Already connected")
            if transport not in ("wifi", "usb"):
                raise ValueError("Wybierz połączenie Wi-Fi lub USB.")
            try:
                self.transport = transport
                if transport == "wifi":
                    self.port = GrblTcp(*WIFI_ADDRESS)
                    if log_usb and self.usb_console.port is None and self.usb_console.path.exists():
                        self._status(starting=True)
                        modal = self._line("$G") if self.report["state"] == "Idle" else []
                        if any(line.startswith("[GC:") and "M5" in line.rstrip("]").split() for line in modal):
                            try:
                                opened = self.usb_console.open()
                            except OSError:
                                opened = False  # The journal already has the USB failure.
                            if opened:
                                interruption = (self.isolation_recovery or {}).get("interruption")
                                if interruption:
                                    interruption.update(stable_xy=None, stable_position=None, auto_resume=False)
                                self.port.close()
                                self.port = None
                                self.wait_usb_boot()
                                self.port = GrblTcp(*WIFI_ADDRESS)
                        else:
                            self.usb_console.error = "Otwarcie USB wymaga potwierdzonego Idle i M5."
                else:
                    if self.isolation_recovery and self.isolation_recovery.get("interruption"):
                        self.isolation_recovery["interruption"]["stable_xy"] = None
                    if self.usb_console.open():
                        self.wait_usb_boot()
                    if self.usb_console.port is None:
                        raise OSError("Port USB niedostępny po rozruchu.")
                    self.usb_console.drain()
                    self.port = self.usb_console
                self._status(starting=True)
                if self.report["state"] != "Idle":
                    raise RuntimeError("Machine is not Idle; no commands sent")
                self.info = self._line("$I")
                self.info.extend(self._line("$$"))
                settings = {}
                for line in self.info:
                    if line.startswith("$") and "=" in line:
                        key, value = line.split("=", 1)
                        settings[key] = float(value)
                if settings.get("$30") != 1000 or settings.get("$32") != 0:
                    raise RuntimeError("Unexpected spindle scale or laser mode")
                self.pass_motion.restore(self)
                self._line("$G")
                self._status()
                self.error = None
                logging.info("CNC connected: transport=%s USB logging=%s", transport,
                             self.usb_console.port is not None)
                if transport == "wifi" and self.tcp_lost:
                    self.tcp_events["returns"] += 1
                    self.tcp_lost = False
                    logging.info("CNC Wi-Fi connection restored: attempt=%s", self.tcp_attempt)
            except Exception as error:
                label = f"Wi-Fi ({WIFI_ENDPOINT})" if transport == "wifi" else "USB"
                reason = f"{label}: {error}"
                logging.warning("CNC connect failed: transport=%s cause=%s detail=%s",
                                transport, type(error).__name__, error)
                if not isinstance(error, OSError) and self.isolation_recovery and self.isolation_recovery.get("interruption"):
                    self.isolation_recovery["interruption"]["stable_xy"] = None
                self._close(reason)
                raise RuntimeError(reason) from error

    def wait_usb_boot(self):
        # Opening the bridge can reset ESP32. Capture its boot output before
        # the sender starts its command handshake.
        for _ in range(35):
            time.sleep(.2)
            self.usb_console.drain()

    def cancel_tcp_retry(self):
        self.tcp_retry_at = None
        self.cancel_auto_resume()

    def cancel_auto_resume(self):
        saved = self.isolation_recovery
        if saved and saved.get("interruption") and not self.project_cycle.active():
            saved["interruption"]["auto_resume"] = False

    def tick_tcp_retry(self):
        if self.port is not None or self.tcp_retry_at is None or time.monotonic() < self.tcp_retry_at:
            return
        self.tcp_attempt += 1
        if self.sd.active():
            try:
                self.connect_sd_watch()
            except (OSError, ValueError, RuntimeError) as error:
                self.error = str(error)
                self.tcp_retry_at = time.monotonic() + min(15, 2 ** min(self.tcp_attempt, 4))
                logging.info("CNC SD Wi-Fi retry failed: attempt=%s phase=%s detail=%s",
                             self.tcp_attempt, self.sd.phase, error)
                return
            self.tcp_retry_at = None
            return
        try:
            self.connect("wifi")
        except RuntimeError:
            if self.tcp_attempt < TCP_RETRY_COUNT:
                self.tcp_retry_at = time.monotonic() + TCP_RETRY_SECONDS
            else:
                self.cancel_tcp_retry()
            return
        # Reconnecting may observe a native SD job. It never authorizes a
        # new stream, including when a legacy journal requested auto-resume.
        self.cancel_tcp_retry()

    def connect_sd_watch(self):
        """Only request live status when reattaching to a native SD job."""
        self.port = GrblTcp(*WIFI_ADDRESS)
        self.transport = "wifi"
        try:
            self._status(starting=True)
            self.sd.reattached(self.report)
            self.tcp_events["returns"] += 1
            self.tcp_lost = False
            self.error = None
            logging.info("CNC SD Wi-Fi status restored: attempt=%s phase=%s",
                         self.tcp_attempt, self.sd.phase)
        except Exception:
            self.port.close()
            self.port, self.transport, self.report, self.report_time, self.offset = (None,) * 5
            raise

    def claim_command(self, revision):
        if revision != self.command_revision:
            raise ValueError("Stan panelu zmienił się. Sprawdź bieżący etap i ponów decyzję.")
        self.command_revision = secrets.token_hex(16)

    def panel_action(self, action, payload):
        """Serialize decisions from independent screens before touching the sender."""
        with self.lock:
            if action in ("panel_heartbeat", "job_heartbeat", "probe_heartbeat",
                          "project_cycle_heartbeat", "profile_test_heartbeat"):
                # Older open panels may still send heartbeats after an update.
                return
            if action in ("job_start", "project_recover", "project_recovery_measure"):
                raise ValueError("Obróbkę rozpocznij z karty SD w zakładce Projekty.")
            if action == "probe_settings_save":
                # Keep former recipe defaults internal. No panel may enable
                # automatic execution after reconnecting to a controller.
                allowed = {"revision", "command_revision", "map_clearance_mm", "map_travel_mm_min",
                           "max_descent_mm", "z_feed_mm_min", *COMPENSATION_DEFAULTS}
                payload = {k: v for k, v in payload.items() if k in allowed}
                payload.update(tcp_auto_reconnect=True, tcp_auto_resume=False)
            if action == "project_interrupt":
                # This confirmation can outlive the cycle it named. Never
                # apply it to a later tool. The immediate Stop stays unscoped.
                cycle = self.project_cycle.record
                if (payload.get("confirmed") is not True or not self.project_cycle.active()
                        or cycle["id"] != payload.get("cycle_id")
                        or cycle["setupId"] != payload.get("setup_id")):
                    raise ValueError("Etap zmienił się. Sprawdź bieżący projekt.")
                action = "project_cycle_stop"
            if action in ("job_stop", "probe_stop", "project_cycle_stop", "jog_cancel", "spindle_off", "tcp_retry_cancel"):
                self.command_revision = secrets.token_hex(16)
            elif (self.transport in ("wifi", "usb") or "command_revision" in payload
                  or (isinstance(action, str) and action.startswith("project_sd_"))):
                self.claim_command(payload.get("command_revision"))
            return self.action(action, {key: value for key, value in payload.items() if key != "command_revision"})

    def status(self):
        """Return a cached report without accessing the link."""
        with self.lock:
            age = None
            if self.report_time is not None:
                age = time.monotonic() - self.report_time
            connected = self.port is not None
            fresh = connected and self.manual_status_deadline is None and age is not None and age < 2
            profiles = self.calibration.profiles
            preview_key = (profiles.active["fingerprint"], profiles.error)
            if self.profile_preview_cache is None or self.profile_preview_cache[0] != preview_key:
                self.profile_preview_cache = (preview_key, profile_preview(profiles))
            inverted = None
            if connected:
                for line in self.info:
                    if line == "$6=0":
                        inverted = False
                    elif line == "$6=1":
                        inverted = True
            return {
                "connected": connected,
                "command_revision": self.command_revision,
                "usb_console": self.usb_console.status(),
                "transport": self.transport,
                "wifi_endpoint": WIFI_ENDPOINT,
                "fresh": fresh,
                "awaiting_status": self.manual_status_deadline is not None,
                "state": self.report["state"] if fresh else None,
                "position": self.report["position"] if fresh else None,
                "project_datum": self.project_datum,
                "project_grid": grid_status(self),
                "project_cycle": self.project_cycle.status(),
                "project_sd": self.sd.status(),
                "project_recovery": self.isolation_recovery_status(),
                "project_history_error": self.journal_error,
                "tcp_recovery": {**self.tcp_events, "retrying": self.tcp_retry_at is not None,
                                 "attempt": self.tcp_attempt, "limit": None if self.sd.active() else TCP_RETRY_COUNT},
                "reason": self.error,
                "age_seconds": age,
                "info": self.info,
                "job": self.jobs.status(),
                "probe_triggered": (
                    self.report["probe_triggered"] if fresh else None
                ),
                "probe_tested": self.probe_tested,
                "probe_inverted": inverted,
                "probe_settings": self.probe_settings.status(),
                "z_probe": self.last_probe.status(),
                "surface_map": self.surface.status(),
                "jog_limits_mm": JOG_LIMITS_MM.copy(),
                "geometry_model": {
                    "type": "V",
                    "correction": self.calibration.profiles.active["model"],
                },
                "calibration": self.calibration.status(),
                "calibration_profiles": self.calibration.profiles.status(),
                "profile_test_plan": self.profile_preview_cache[1],
            }

    def disconnect(self):
        """Release the link only after fresh Idle and M5 checks."""
        with self.lock:
            if self.port is None:
                return
            try:
                self._status()
                if self.report["state"] != "Idle":
                    raise ValueError("Rozłączanie wymaga bezczynnej frezarki.")
                modal = self._line("$G")
                spindle_off = False
                for line in modal:
                    if line.startswith("[GC:") and line.endswith("]"):
                        spindle_off = "M5" in line[4:-1].split()
                if not spindle_off:
                    raise ValueError(
                        "Wyłącz wrzeciono przed rozłączeniem (wymagane M5)."
                    )
                self._close("CNC rozłączone przez operatora.")
            except ValueError:
                raise
            except Exception as error:
                self._close(str(error))
                raise RuntimeError(str(error)) from error

    def load_flow_program(self, payload, operation, *, reuse_map=None):
        """Attach trusted workflow metadata only through the internal loader."""
        with self.lock:
            if reuse_map:
                if (operation["kind"] != "cleanup" or not self.surface.valid
                        or self.surface.map_id != reuse_map or self.surface.job_id != self.jobs.job_id
                        or any(abs(a-b) > .002 for a, b in zip(live_offset(self._line("$#")), self.surface.offset))):
                    raise ValueError("Mapa Z zmieniła się. Zmierz Z ponownie.")
                self.action("job_load", payload, reuse_map=reuse_map)
            else:
                self.action("job_load", payload)
            self.probe.completed_job_id = None
            self.jobs.program["pcb_flow"] = operation

    def bind_saved_job(self, saved):
        self.jobs.load(saved["program"])
        self.jobs.job_id = saved["job_id"]
        self.jobs.state = "failed"
        self.jobs.checkpoint = saved["finished"]

    def record_interruption(self, saved, cause, detail, stable=None, automatic=False):
        saved["interruption"] = {
            "id": secrets.token_hex(16), "cause": cause, "detail": detail, "first": saved["finished"],
            "stable_xy": stable[:2] if stable else None, "stable_position": stable,
            "auto_resume": bool(automatic),
        }

    def save_isolation_interruption(self, runner, cause, detail, was_running=False):
        saved = self.isolation_recovery
        if runner is not self.jobs or not saved or saved["job_id"] != runner.job_id:
            return
        report = self.report or {}
        stable = report.get("position") if (self.transport == "wifi" and cause in ("tcp", "status_timeout") and runner.checkpoint_idle
                 and not runner.tool_returning and report.get("state") == "Idle") else None
        owner = self.project_cycle
        automatic = (self.transport == "wifi" and stable and was_running and owner.active() and owner.record.get("autoResume")
                     and self.probe_settings.values["tcp_auto_resume"] and self.surface.valid)
        self.record_interruption(saved, cause, detail, stable, automatic)

    def confirm_project_checkpoint(self, runner, number):
        saved = self.isolation_recovery
        if runner is self.jobs and saved and saved["job_id"] == runner.job_id:
            position = (self.report or {}).get("position")
            retract_z = float(saved["tracks"][number-1]["clearance"].removeprefix("G0Z"))
            if not position or abs(position[2]-retract_z) > .01:
                raise RuntimeError("Sterownik nie potwierdził wysokości wycofania narzędzia.")
            self.journal.advance(runner.job_id, number)
            saved["finished"] = number

    def finish_project_journal(self, runner):
        saved = self.isolation_recovery
        if runner is self.jobs and saved and saved["job_id"] == runner.job_id:
            if saved["finished"] != len(saved["tracks"]):
                raise ValueError("Brak potwierdzenia ostatniego przejazdu.")
            heights = [s["z"] for s in saved["surface"]["samples"]]
            self.journal.close(runner.job_id, {"camId": saved["cam_id"],
                "index": saved["program"]["pcb_flow"]["index"], "mapId": saved["map_id"],
                "commands": runner.acknowledged, "xyOffset": saved["offset"][:2],
                "surfaceSpreadMm": max(heights)-min(heights)})
            self.isolation_recovery = None

    def isolation_recovery_status(self):
        saved = self.isolation_recovery
        if (not saved or not saved.get("interruption") or self.jobs.active()
                or self.project_cycle.active()):
            return None
        failure = saved["interruption"]
        position = (self.report or {}).get("position")
        stable_xy = failure["stable_xy"]
        verify = stable_xy is None or not position or any(
            abs(a-b) > .002 for a, b in zip(position[:2], stable_xy))
        block = None
        transport = saved.get("transport", "wifi")
        if self.port is None or self.transport != transport:
            block = "Połącz ponownie przez " + ("Wi-Fi." if transport == "wifi" else "USB.")
        elif (self.report_time is None or time.monotonic()-self.report_time >= 2
              or not position or self.report["state"] != "Idle"):
            block = "Poczekaj na aktualną pozycję i stan Idle."
        elif self.report["probe_triggered"]:
            block = "Odsuń frez od miedzi. Sonda ma być rozwarta."
        elif self.controller_signature() != saved["controller"]:
            block = "Podłącz ten sam sterownik."
        elif self.calibration.profiles.active["fingerprint"] != saved["fingerprint"]:
            block = "Wybierz zapisany profil narzędzia w zakładce Profile."
        elif self.offset is None or any(abs(a-b) > .002 for a, b in zip(self.offset[:2], saved["offset"][:2])):
            block = "Przywróć zapisane zero X/Y płytki."
        recipes = getattr(self, "process_profiles", None)
        snapshot = saved["program"]["pcb_flow"].get("processProfile")
        if not block and recipes and snapshot:
            try:
                recipes.assert_snapshot(snapshot)
            except ValueError as error:
                block = str(error)
        remap_reason = block
        ref = saved["surface"]["reference_xy"]
        mechanical = saved["stage"] in ("drilling", "outline")
        if mechanical:
            remap_reason = "Mapę Z można mierzyć wyłącznie w etapie Ścieżki."
        if not block and (saved.get("needs_z") or abs(self.offset[2]-saved["offset"][2]) > .002):
            block = ("Nie można potwierdzić zera Z. Wznowienie zablokowane." if mechanical else
                     "Zera Z nie można potwierdzić. Zmierz Z do wznowienia.")
        if not remap_reason and any(abs(a-b) > .01 for a, b in zip(position[:2], ref)):
            remap_reason = "Ustaw narzędzie nad zapisanym punktem odniesienia X/Y."
        first = saved["finished"]
        total = len(saved["tracks"])
        return {"id": failure["id"], "setupId": saved["datum"]["setupId"],
                "camId": saved["cam_id"], "stage": saved["stage"], "track": min(first+1,total),
                "finished": first, "returnOnly": first == total, "total": total,
                "packageId": saved["program"]["pcb_flow"]["packageId"],
                "point": saved["tracks"][first]["start"] if first < total else None,
                "requiresReference": verify, "referenceXY": ref, "remapReason": remap_reason,
                "reason": block, "detail": failure["detail"],
                "autoPending": bool(failure["auto_resume"] and failure["stable_xy"] is not None)}

    def controller_signature(self):
        endpoint = SERIAL_PATH if self.transport == "usb" else WIFI_ENDPOINT
        return [endpoint, *sorted(line for line in self.info if line.startswith(("[VER:", "[OPT:", "$100=", "$101=", "$102=")))]

    def recovery_snapshot(self, execution, tracks, surface, travel, datum):
        program = self.jobs.program
        fields = ("map_id", "job_id", "columns", "rows", "area", "samples", "points",
                  "offset", "reference", "reference_xy", "perimeter", "mechanical")
        return {"job_id": self.jobs.job_id, "datum": {**datum, "referenceXY": datum.get("referenceXY") or surface.reference_xy[:]},
                "cam_id": program["pcb_flow"]["id"], "stage": program["pcb_flow"]["kind"], "transport": self.transport,
                "map_id": surface.map_id, "offset": surface.offset[:], "controller": self.controller_signature(),
                "fingerprint": self.calibration.profiles.active["fingerprint"], "execution": execution,
                "program": copy.deepcopy(program), "surface": {k: copy.deepcopy(getattr(surface,k)) for k in fields},
                "travel": travel, "tracks": tracks, "finished": 0, "needs_z": False}

    def finish_recovery_measure(self):
        old = self.isolation_recovery
        source, surface = old["program"], self.surface
        if not surface.valid or surface.job_id != old["job_id"] or self.transport != old.get("transport", "wifi"):
            raise ValueError("Pomiar do wznowienia jest nieaktualny.")
        if any(abs(a-b) > .002 for a,b in zip(surface.offset[:2], old["offset"][:2])):
            raise ValueError("Zero X/Y zmieniło się podczas pomiaru.")
        travel = old["travel"]
        execution = compensate_program(source, surface, travel=travel)
        profile = self.calibration.profiles.active if source.get("cam_profile") else None
        execution = prepare_passes(source, execution, surface, travel, (0,0), profile)
        if old["stage"] in ("drilling", "isolation", "cleanup"):
            execution = append_tool_return(execution, surface, travel, old["datum"])
        tracks = track_checkpoints(source, execution)
        if [(t["first"],t["last"]) for t in tracks] != [(t["first"],t["last"]) for t in old["tracks"]]:
            raise ValueError("Nowa mapa nie odpowiada zapisanym przejazdom.")
        saved = self.recovery_snapshot(execution, tracks, surface, travel, old["datum"])
        saved["finished"] = old["finished"]
        self.journal.snapshot(saved, replace=True)
        self.record_interruption(saved, "measured", "Zapisano nową mapę Z.", self.report["position"])
        self.isolation_recovery = saved

    def resume_isolation(self, payload, *, automatic=False, measure=False):
        ready = self.isolation_recovery_status()
        if (not ready or ready["id"] != payload.get("recovery_id") or
            payload.get("confirmed") is not True or self.project_cycle.active()):
            raise ValueError("Brak aktualnego punktu wznowienia.")
        reason_key = "remapReason" if measure else "reason"
        if ready[reason_key]:
            raise ValueError(ready[reason_key])
        self._status()
        ready = self.isolation_recovery_status()
        if not ready:
            raise ValueError("Punkt wznowienia zmienił się.")
        if ready[reason_key]:
            raise ValueError(ready[reason_key])
        if ready["requiresReference"] and payload.get("reference_verified") is not True:
            raise ValueError("Sprawdź fizycznie odniesienie X/Y i Z przed wznowieniem.")
        saved = self.isolation_recovery
        interruption = saved["interruption"]
        if automatic and (not ready["autoPending"] or
            any(abs(a-b) > .002 for a, b in zip(self.report["position"], interruption["stable_position"]))):
            raise ValueError("Pozycja zmieniła się. Wznów ręcznie.")
        modal = self._line("$G")
        if not any(line.startswith("[GC:") and line.endswith("]")
                   and {"G54", "G21", "G90", "G94", "M5"}.issubset(line[4:-1].split())
                   for line in modal):
            raise ValueError("Wznowienie wymaga G54 G21 G90 G94 i wyłączonego wrzeciona (M5).")
        offset = live_offset(self._line("$#"))
        if any(abs(a-b) > .002 for a, b in zip(offset[:2] if measure else offset, saved["offset"])):
            raise ValueError("Zera X/Y/Z różnią się od zapisanej mapy.")
        program = saved["program"]
        self.calibration.profiles.check_program(program, {})
        recipes = getattr(self, "process_profiles", None)
        if recipes and program["pcb_flow"].get("processProfile"):
            recipes.assert_snapshot(program["pcb_flow"]["processProfile"])
        if self.jobs.job_id != saved["job_id"]:
            self.bind_saved_job(saved)
        datum = saved["datum"]
        if measure:
            self.project_grid = None
            self.journal.require_z(saved["job_id"])
            saved["needs_z"] = True
            result = self.project_cycle.reserve(datum["setupId"], saved["stage"], datum["id"],
                                                self.report["position"], measure_only=True)
            self.project_datum = datum
            scan = saved["surface"]
            try:
                options = {**payload, "position": self.report["position"][:], "job_id": saved["job_id"],
                           "columns": scan["columns"], "rows": scan["rows"], "area": scan["area"],
                           "perimeterOnly": scan["perimeter"], "mechanical": scan["mechanical"],
                           "distance": min(10, self.probe_settings.snapshot(payload)["max_descent_mm"])}
                self.surface.start(self, options, recoverable_miss=True)
            except Exception as error:
                self.project_cycle.fail(error)
                raise
            self.project_cycle.probe = self.last_probe = self.surface
            self.project_cycle.record.update(phase="probing", jobId=self.jobs.job_id, recoveryMeasure=True)
            result["cycle"] = self.project_cycle.status()
            return result
        first = saved["finished"]
        execution = checkpoint_execution(saved["execution"], saved["tracks"], first)
        self.jobs.start(self.jobs.job_id, execution, checkpoint=first)
        result = self.project_cycle.reserve(datum["setupId"], saved["stage"], datum["id"],
                                            self.report["position"], auto_resume=automatic)
        self.project_cycle.record.update(phase="cutting", jobId=self.jobs.job_id)
        result["cycle"] = self.project_cycle.status()
        self.project_datum = datum
        self.surface.inherited = None
        for key, value in saved["surface"].items():
            setattr(self.surface, key, copy.deepcopy(value))
        self.surface.valid, self.surface.reason = True, None
        self.surface.state = "completed"
        self.last_probe = self.surface
        if self.transport == "wifi":
            self.tcp_events["resumes"] += 1
        logging.info("CNC project resumed: id=%s stage=%s completed=%s map=%s",
                     saved["job_id"], saved["stage"], first, saved["map_id"])
        return result

    def action(self, action, payload, *, project_cycle=False, reuse_map=None):
        """Exclude all other senders while a probe owns the serial stream."""
        with self.lock:
            if (self.project_cycle.active() and self.project_cycle.record["phase"] == "tool_lowering"
                    and action in ("project_cycle_stop", "job_stop", "jog_cancel")):
                return self.project_cycle.stop(self)
            if self.manual_status_deadline is not None and action not in (
                "jog_cancel", "spindle_off", "job_stop", "probe_stop", "project_cycle_stop", "tcp_retry_cancel", "project_recovery_discard"
            ):
                raise ValueError("Poczekaj na aktualny odczyt CNC.")
            if action == "tcp_retry_cancel":
                if self.sd.active():
                    self.sd.data["retry"] = False
                    self.sd.save()
                return self.cancel_tcp_retry()
            if self.sd.active():
                if action in ("project_cycle_stop", "job_stop"):
                    self.cancel_tcp_retry()
                    return self.sd.stop()
                try:
                    if action == "project_sd_start":
                        return self.sd.authorize(payload)
                    if action == "project_sd_confirm_pass":
                        return self.sd.confirm_pass(payload)
                    if action in ("project_sd_mark_park", "project_sd_restore_park"):
                        return self.sd.park_recovery.command(action, payload)
                    if action in ("project_sd_pause", "project_sd_resume"):
                        self.sd.check_request(payload)
                        return self.sd.pause(action == "project_sd_resume")
                    if action == "project_sd_reconnect":
                        self.sd.check_request(payload)
                        if self.port is None:
                            self.sd.data["retry"] = True
                            self.sd.save()
                            self.tcp_retry_at = time.monotonic()
                        return self.sd.status()
                except OSError as error:
                    self._close(str(error), link_failure=True)
                    raise RuntimeError(str(error)) from error
                raise ValueError("Etap SD jest aktywny. Użyj jego przycisków sterowania.")
            if action == "project_cycle_stop":
                self.cancel_tcp_retry()
                return self.project_cycle.stop(self)
            if self.project_cycle.active() and self.project_cycle.record["phase"] != "loading" and not project_cycle and action not in ("job_pause", "job_resume", "job_pass_start", "job_stop", "probe_stop"):
                raise ValueError("Etap PCB jest aktywny. Użyj Pauzy lub Stop.")
            if action == "probe_stop":
                self.project_cycle.stop(self)
                self.calibration.cancel_cycle()
                return self.last_probe.cancel()
            if self.last_probe.active():
                raise ValueError("Sondowanie aktywne — użyj Przerwij sondę.")
            if self.calibration.runner.active() and action not in (
                "job_pause", "job_resume", "job_pass_start", "job_stop"
            ):
                raise ValueError("Próba aktywna — użyj Pauzy lub Stop.")
            if action == "project_recovery_discard":
                ready = self.isolation_recovery_status()
                if not ready or payload.get("confirmed") is not True or ready["id"] != payload.get("recovery_id"):
                    raise ValueError("Potwierdź zamknięcie aktualnego zapisu.")
                job_id = self.isolation_recovery["job_id"]
                self.journal.close(job_id)
                self.isolation_recovery = None
                if self.jobs.job_id == job_id:
                    self.jobs.clear()
                record = self.project_cycle.record
                if record and record["setupId"] == ready["setupId"] and record["stage"] == ready["stage"]:
                    self.project_cycle.record = None
                logging.info("CNC recovery discarded: job=%s stage=%s finished=%s total=%s",
                             job_id, ready["stage"], ready["finished"], ready["total"])
                return
            if action in ("project_recover", "project_recovery_measure"):
                try:
                    return self.resume_isolation(payload, measure=action == "project_recovery_measure")
                except (RuntimeError, OSError) as error:
                    if self.isolation_recovery and self.isolation_recovery.get("interruption"):
                        self.isolation_recovery["interruption"]["stable_xy"] = None
                    self._close(str(error), link_failure=isinstance(error, OSError))
                    raise RuntimeError(str(error)) from error
            if action == "probe_settings_save":
                if (self.project_cycle.active() or self.jobs.active()
                        or (self.calibration.cycle or {}).get("active")
                        or (self.port is not None and
                            (self.report_time is None or time.monotonic() - self.report_time >= 2
                             or not self.report or self.report["state"] != "Idle"))):
                    raise ValueError("Zapis ustawień sondowania wymaga bezczynnej frezarki.")
                before = self.probe_settings.values.copy()
                saved = self.probe_settings.save(payload)
                if not saved["tcp_auto_reconnect"]:
                    self.cancel_tcp_retry()
                elif not saved["tcp_auto_resume"]:
                    self.cancel_auto_resume()
                if any(saved[key] != before[key] for key in PROBE_MOTION_FIELDS):
                    reason = "Zmieniono ustawienia sondowania i przejazdów."
                    self.surface.invalidate(reason)
                    self.project_grid = None
                    self.calibration.invalidate(reason)
                    self.probe.completed_job_id = None
                return saved
            if action in ("probe_start", "surface_start", "job_start"):
                if not self.jobs.active():
                    self.check_project_datum()
            saved = self.isolation_recovery
            if saved and saved.get("interruption") and action in (
                "zero_xy", "zero_z", "probe_polarity", "probe_start", "surface_start",
                "profile_test_start", "profile_test_prepare", "service_prepare"
            ):
                self.journal.require_z(saved["job_id"])
                saved["needs_z"] = True
                saved["interruption"].update(stable_xy=None, auto_resume=False)
            if action in ("profile_create", "profile_update", "profile_select",
                          "profile_delete"):
                if self.jobs.active() or (self.calibration.cycle or {}).get("active"):
                    raise ValueError("Najpierw zakończ aktywny program.")
                # Read only through the existing owner; never open USB here.
                if self.port is not None:
                    self._status()
                    if self.report["state"] != "Idle":
                        raise ValueError("Zmiana profilu wymaga Idle.")
                store = self.calibration.profiles
                if action == "profile_create":
                    return store.create(payload)
                if action == "profile_update":
                    result = store.update(payload)
                    if result["fingerprint"] != payload.get("profile_fingerprint"):
                        self.surface.invalidate("Zmieniono parametry profilu.")
                        if self.calibration.mode == "profile_test":
                            self.calibration.invalidate("Zmieniono profil testu.")
                    return result
                if action == "profile_delete":
                    target = next((item for item in store.data["profiles"]
                                   if item["id"] == payload.get("profile_id")),
                                  None)
                    if payload.get("confirmed") is not True or (
                        target is None or payload.get("profile_fingerprint")
                        != target["fingerprint"]
                    ):
                        raise ValueError("Potwierdź usunięcie aktualnego profilu.")
                    was_active = payload.get("profile_id") == store.active["id"]
                    result = store.delete(payload.get("profile_id"))
                    if was_active:
                        self.surface.invalidate("Usunięto aktywny profil.")
                        if self.calibration.mode == "profile_test":
                            self.calibration.invalidate("Usunięto profil testu.")
                    return result
                store.select(payload.get("profile_id"))
                self.surface.invalidate("Zmieniono profil kalibracji.")
                if self.calibration.mode == "profile_test":
                    self.calibration.invalidate("Zmieniono profil kalibracji.")
                return
            if action in ("service_prepare", "service_cut", "service_save",
                          "profile_test_prepare", "profile_test_cut",
                          "profile_test_finish", "profile_test_start"):
                if self.jobs.active() or self.calibration.runner.active():
                    raise ValueError("Najpierw zakończ aktywny program.")
                if action == "service_save":
                    return self.calibration.save(payload)
                if self.port is None:
                    raise ValueError("Najpierw połącz CNC.")
                try:
                    if action == "profile_test_start":
                        return self.calibration.start_cycle(self, payload)
                    if action == "profile_test_finish":
                        return self.calibration.finish(self, payload)
                    if action in ("service_prepare", "profile_test_prepare"):
                        return self.calibration.prepare(
                            self, payload, action == "profile_test_prepare"
                        )
                    return self.calibration.cut(
                        self, payload, action == "profile_test_cut"
                    )
                except RuntimeError as error:
                    self._close(str(error))
                    raise
            if action in ("probe_start", "surface_start"):
                try:
                    flow = (self.jobs.program or {}).get("pcb_flow") or {}
                    if (not project_cycle and flow.get("projectSetupId")
                            and flow.get("kind") in ("drilling", "outline")):
                        raise ValueError("Pomiar narzędzia jest częścią wykonania etapu.")
                    runner = (
                        self.surface if action == "surface_start"
                        else self.probe
                    )
                    result = runner.start(self, payload, recoverable_miss=project_cycle)
                    self.calibration.invalidate_repeat("Rozpoczęto sondowanie.")
                    self.last_probe = runner
                    if action == "probe_start":
                        self.surface.invalidate("Ponownie ustawiono zero Z.")
                        self.calibration.invalidate("Ponownie ustawiono zero Z.")
                    return result
                except RuntimeError as error:
                    self._close(str(error))
                    raise
            if action == "probe_polarity":
                return self._probe_polarity(payload)
            return self._action(action, payload, project_cycle=project_cycle, reuse_map=reuse_map)

    def check_project_datum(self):
        """Project jobs require the explicit, still-live material setup."""
        flow = (self.jobs.program or {}).get("pcb_flow") or {}
        if not flow.get("projectSetupId"):
            return
        datum = self.project_datum
        if self.port is None or not datum or datum["setupId"] != flow["projectSetupId"] or (
            datum["id"] != flow.get("datumId")
        ):
            raise ValueError("Potwierdź zero X/Y w projekcie i wczytaj etap ponownie.")
        offset = live_offset(self._line("$#"))[:2]
        if any(abs(a-b) > .002 for a, b in zip(offset, datum["offset"])):
            self.project_datum = None
            self.project_grid = None
            raise ValueError("Zero X/Y projektu zmieniło się. Ustaw je ponownie.")

    def check_tool_return(self, target, step):
        """Check the real stage, offset and fresh Idle before either return move."""
        self.project_cycle.require_active()
        datum = self.project_datum
        report = self.report or {}
        position = report.get("position")
        if (not datum or datum["id"] != target["datumId"] or not self.surface.valid
                or self.project_cycle.record["jobId"] != self.jobs.job_id
                or not position or report.get("state") != "Idle"
                or report.get("probe_triggered") or self.report_time is None
                or time.monotonic() - self.report_time >= 2
                or self.offset is None or any(abs(a-b) > .002 for a, b in
                                              zip(self.offset, target["offset"]))):
            raise RuntimeError("Stan CNC zmienił się przed powrotem do punktu wymiany.")
        expected = target["position"]
        travel_z = target.get("travelZ", expected[2])
        if step == "travel" and abs(position[2] - travel_z) > .01:
            raise RuntimeError("Nie potwierdzono wysokości powrotu. Ruch X/Y anulowany.")
        if step == "raise" and not self.sd.near(position, [*expected[:2], travel_z]):
            raise RuntimeError("Nie potwierdzono położenia przed podniesieniem do wymiany.")
        if step == "arrived" and any(abs(a-b) > .01 for a, b in zip(position, expected)):
            raise RuntimeError("Nie potwierdzono pozycji wymiany narzędzia.")
        if step == "lift":
            modal = self._line("$G")
            if not any(line.startswith("[GC:") and line.endswith("]") and
                       {"G54", "G21", "G90", "G94", "M5"}.issubset(line[4:-1].split())
                       for line in modal):
                raise RuntimeError("Powrót wymaga G54, G21, G90, G94 i wyłączonego wrzeciona.")
            offset = live_offset(self._line("$#"))
            if any(abs(a-b) > .002 for a, b in zip(offset, target["offset"])):
                raise RuntimeError("Zero materiału zmieniło się przed powrotem.")
        self.project_cycle.require_active()

    def lower_project_tool(self, park_id, probe_options, bounds):
        cycle = self.project_cycle
        cycle.require_active()
        datum = self.project_datum
        park = (datum or {}).get("toolChange")
        if not park or datum["id"] != cycle.record["datumId"] or park["id"] != park_id:
            raise ValueError("Pozycja wymiany zmieniła się przed pomiarem.")
        if (not self.port or cycle.record["phase"] != "loading" or self.sd.active() or self.jobs.active()
                or self.last_probe.active() or self.calibration.runner.active()
                or (self.calibration.cycle or {}).get("active")):
            raise ValueError("Opuszczenie narzędzia wymaga bezczynnej frezarki i aktualnej pozycji.")
        self.probe_settings.snapshot(probe_options)
        try:
            self._status()
            report = self.report
            if (report["state"] != "Idle" or report.get("sdFile") or report["probe_triggered"]
                    or not self.sd.near(report["position"], park["position"])):
                raise ValueError("Wróć do pozycji wymiany i sprawdź prześwit pod narzędziem.")
            if not any(line.startswith("[GC:") and line.endswith("]") and
                       {"G54", "M5"}.issubset(line[4:-1].split()) for line in self._line("$G")):
                raise ValueError("Opuszczenie wymaga G54 i wyłączonego wrzeciona.")
            if not self.sd.near(live_offset(self._line("$#")), park["offset"], .002):
                raise ValueError("Zero materiału zmieniło się od parkowania.")
            position = [*report["position"][:2], round(report["position"][2] - park["dropMm"], 4)]
            cycle.start_tool_lowering(position, park["offset"], probe_options, bounds)
            self._line(manual_command("jog", {"axis": "Z", "distance": -park["dropMm"], "feed": 300}))
        except (OSError, RuntimeError) as error:
            self._close(str(error), link_failure=isinstance(error, OSError))
            raise RuntimeError(str(error)) from error

    def _probe_polarity(self, payload):
        """Change only $6 after explicit confirmation; never invert UI alone."""
        if payload.get("confirmed") is not True or (
            not isinstance(payload.get("inverted"), bool)
            or not isinstance(payload.get("before"), bool)
        ):
            raise ValueError("Wymagane potwierdzenie zmiany polaryzacji.")
        if self.port is None or self.jobs.active():
            raise ValueError("Połącz CNC i zakończ aktywny program.")
        try:
            self._status()
            if self.report["state"] != "Idle":
                raise ValueError("Zmiana polaryzacji wymaga Idle.")
            modal = self._line("$G")
            spindle_off = any(
                line.startswith("[GC:") and line.endswith("]")
                and "M5" in line[4:-1].split() for line in modal
            )
            if not spindle_off:
                raise ValueError("Wyłącz wrzeciono przed zmianą polaryzacji.")
            settings = self._line("$$")
            before = f"$6={int(payload['before'])}"
            if before not in settings:
                raise ValueError("Polaryzacja zmieniła się; odśwież panel.")
            command = f"$6={int(payload['inverted'])}"
            self._line(command)
            settings = self._line("$$")
            if command not in settings:
                raise RuntimeError("Nie potwierdzono zapisu polaryzacji.")
            self.info = [line for line in self.info if not line.startswith("$")]
            self.info.extend(settings)
            self._status()
        except ValueError:
            raise
        except Exception as error:
            self._close(str(error))
            raise RuntimeError(str(error)) from error
        finally:
            # A polarity change invalidates every previous contact test.
            self.probe_tested = False
            self.surface.invalidate("Zmiana polaryzacji sondy.")
            self.project_grid = None
            self.calibration.invalidate("Zmiana polaryzacji sondy.")

    def _action(self, action, payload, *, project_cycle=False, reuse_map=None):
        """Perform one manual command; failures close and never retry USB."""
        runner = (self.calibration.runner if self.calibration.runner.active()
                  else self.jobs)
        if action == "job_pass_start":
            parked = runner.parked
            if (self.port is None or not parked or payload.get("confirmed") is not True
                or payload.get("job_id") != runner.job_id or payload.get("pass_kind") != parked["kind"]
                or payload.get("pass_number") != parked["number"]):
                raise ValueError("Frezarka nie oczekuje na ten przejazd.")
            try:
                self._status()
                position = self.report["position"]
                if (self.report["state"] != "Idle" or self.report["probe_triggered"] or
                    position is None or any(abs(a-b) > .01 for a,b in zip(position, parked["position"]))):
                    raise ValueError("Nie potwierdzono pozycji oczekiwania i rozwartej sondy.")
                modal = self._line("$G")
                if not any(line.startswith("[GC:") and line.endswith("]") and
                           {"G54", "G21", "G90", "G94", "M5"}.issubset(line[4:-1].split()) for line in modal):
                    raise ValueError("Przejazd wymaga G54, G21, G90, G94 i wyłączonego wrzeciona.")
                offset = live_offset(self._line("$#"))
                if any(abs(a-b) > .002 for a,b in zip(offset, parked["offset"])):
                    raise ValueError("Zero materiału zmieniło się od pomiaru mapy Z.")
                return runner.control("pass_start", runner.job_id)
            except (RuntimeError, OSError) as error:
                runner.abort(self, str(error), failure="tcp" if isinstance(error, OSError) and self.transport == "wifi" else None)
                raise RuntimeError(str(error)) from error
        if action in ("job_pause", "job_resume", "job_stop"):
            if action == "job_stop":
                self.project_cycle.stop(self)
                self.calibration.cancel_cycle()
            if action == "job_resume" and payload.get("confirmed") is not True:
                raise ValueError("Wymagane potwierdzenie wznowienia.")
            return runner.control(action[4:], payload.get("job_id"))
        if action == "job_clear":
            result = self.jobs.clear()
            self.surface.invalidate("Usunięto plik.")
            return result
        if action == "job_load":
            program = parse_program(payload.get("name"), payload.get("content"))
            with self.lock:
                self.jobs.load(program)
                if reuse_map and self.surface.valid and self.surface.map_id == reuse_map:
                    self.surface.job_id = self.jobs.job_id
                else:
                    self.surface.invalidate("Wczytano inny plik.")
            return
        if action == "job_start":
            with self.lock:
                if self.isolation_recovery or (self.journal_error and project_cycle):
                    raise ValueError(self.journal_error or "Wznów zapisany etap lub zamknij jego zapis.")
                if self.jobs.active() or self.port is None:
                    raise ValueError("Połącz CNC; zakończ poprzednie zadanie.")
                if payload.get("confirmed") is not True:
                    raise ValueError("Wymagane potwierdzenie operatora.")
                if self.jobs.program is None or payload.get("job_id") != self.jobs.job_id:
                    raise ValueError("Plik się zmienił — odśwież podgląd.")
                travel = self.probe_settings.snapshot(payload)
                flow = self.jobs.program.get("pcb_flow")
                if flow:
                    if flow.get("padTrimReviewId") and flow.get("padTrimAcceptedId") != flow["padTrimReviewId"]:
                        raise ValueError("Brak akceptacji zwężenia padów dla tego programu.")
                    recipes = getattr(self, "process_profiles", None)
                    if recipes and flow.get("processProfile"):
                        recipes.assert_snapshot(flow["processProfile"])
                    if self.jobs.state in ("completed", "stopped", "failed"):
                        raise ValueError("Wczytaj etap ponownie i powtórz Z; "
                                         "nie uruchamiaj go drugi raz.")
                    if "xy_feed" in payload or payload.get("service_depth"):
                        raise ValueError("Zlecenie PCB wymaga parametrów CAM.")
                    if (flow.get("projectSetupId") and flow["kind"] in ("drilling", "outline")
                            and not project_cycle):
                        raise ValueError("Uruchom narzędzie przez Wykonaj etap.")
                    mechanical_map = bool(project_cycle and
                                          flow["kind"] in ("drilling", "outline"))
                    if mechanical_map:
                        cycle = self.project_cycle.record
                        grid = require_grid(self, flow["projectSetupId"], flow["packageId"],
                                            cycle["thicknessMm"], cycle["baseMapId"],
                                            self.jobs.program["bounds_mm"])
                        if (not payload.get("surface_map_id") or not self.surface.mechanical
                                or self.surface.inherited is not grid or self.surface.state != "completed"
                                or self.surface.samples != grid["samples"]):
                            raise ValueError("Brak pomiaru narzędzia dla aktualnej mapy Z.")
                    elif flow["zPreparation"] == "grid3":
                        if not payload.get("surface_map_id") or (
                            getattr(self.surface, "columns", 0) < 3
                            or getattr(self.surface, "rows", 0) < 3
                        ):
                            raise ValueError("Ten etap wymaga nowej mapy "
                                             "Z co najmniej 3×3.")
                    elif self.probe.completed_job_id != self.jobs.job_id:
                        raise ValueError("Wykonaj nowy pomiar zera Z "
                                         "po zmianie wiertła.")
                    offset = live_offset(self._line("$#"))
                    if flow["kind"] == "drilling" and not mechanical_map and (
                        self.probe.completed_offset is None or any(
                            abs(a-b) > .002 for a, b in zip(
                                offset, self.probe.completed_offset)
                        )
                    ):
                        raise ValueError("Zero Z zmieniło się po pomiarze.")
                    expected = flow.get("xyOffset")
                    if expected is not None and any(
                        abs(a-b) > .002 for a, b in zip(offset[:2], expected)
                    ):
                        raise ValueError("Zero X/Y zlecenia zmieniło się.")
                    flow["xyOffset"] = offset[:2]
                    if flow["kind"] == "outline" and not mechanical_map and not getattr(
                        self.surface, "perimeter", False
                    ):
                        raise ValueError("Obrys wymaga pomiaru 8 punktów "
                                         "na nieobrobionej ramie miedzi.")
                self.calibration.profiles.check_program(
                    self.jobs.program, payload
                )
                self._status()
                if self.report["state"] != "Idle":
                    raise ValueError("Start wymaga stanu Idle.")
                if self.report["position"] is None:
                    raise ValueError(
                        "Brak współrzędnych roboczych; ustaw zero."
                    )
                modal = self._line("$G")
                tokens = []
                for line in modal:
                    if line.startswith("[GC:") and line.endswith("]"):
                        tokens = line[4:-1].split()
                if "G54" not in tokens or "M5" not in tokens:
                    raise ValueError(
                        "Start wymaga G54 i wyłączonego wrzeciona."
                    )
                execution = None
                if payload.get("service_depth") is True:
                    profile = self.calibration.profile
                    if profile is None or (
                        payload.get("expected_depth") != profile["depth"]
                    ):
                        raise ValueError("Profil Z zmienił się; odśwież panel.")
                    execution = with_cut_depth(
                        self.jobs.program, profile["depth"]
                    )
                if "xy_feed" in payload:
                    execution = with_xy_feed(
                        execution or self.jobs.program, payload["xy_feed"]
                    )
                surface = None
                if payload.get("surface_map_id") is not None:
                    surface = self.surface
                    if not surface.valid or surface.map_id != payload.get(
                        "surface_map_id"
                    ) or surface.job_id != self.jobs.job_id:
                        raise ValueError(
                            "Mapa jest nieaktualna; powtórz pomiar."
                        )
                    offset = live_offset(self._line("$#"))
                    if any(abs(a - b) > 0.002 for a, b in zip(
                        offset, surface.offset
                    )):
                        surface.invalidate("Zero materiału zmieniło się.")
                        raise ValueError("Zero mapy zmieniło się.")
                profile = self.calibration.profiles.active
                if (flow and flow["kind"] == "isolation" and surface is not None
                        and self.jobs.program.get("cam_profile") == {
                            "id": profile["id"], "fingerprint": profile["fingerprint"]}):
                    # Preserve the verified schedule in the same recovery snapshot as the map.
                    overrides = [row.get("travel") for row in profile.get("cut_passes", [])]
                    if any(overrides):
                        travel = {**travel, "isolation_passes": overrides}
                if flow and mechanical_map and recipes and flow.get("processProfile"):
                    kind = flow["kind"]
                    override = recipes.mechanical_travel(flow["processProfile"], kind)
                    if override:
                        travel = {**travel, kind + "_travel": override}
                execution = compensate_program(
                    execution or self.jobs.program, surface, travel=travel,
                    preserve_clearance=not flow,
                )
                if any(mark["stop"] for mark in self.jobs.program.get("pass_starts", ())) and (
                    not flow or flow["kind"] != "isolation"
                ):
                    raise ValueError("Plan z zatrzymaniami uruchom z etapu Ścieżki w projekcie.")
                cycle = self.project_cycle.record
                native_sd = project_cycle and cycle and cycle.get("delivery") == "sd"
                if not native_sd:
                    execution = prepare_passes(self.jobs.program, execution, surface, travel, (0, 0),
                                               profile if self.jobs.program.get("cam_profile") else None)
                if project_cycle and flow:
                    datum = self.project_datum
                    if not datum or datum["id"] != flow.get("datumId"):
                        raise ValueError("Zero X/Y projektu zmieniło się przed startem.")
                    if not native_sd and flow["kind"] in ("isolation", "cleanup", "drilling"):
                        execution = append_tool_return(execution, surface, travel, datum)
                if flow and flow["kind"] == "drilling":
                    # New profiles declare the entire tip overrun. Their user
                    # supplies the allowance; old recipes keep the prior gate.
                    if "drillOverrunMm" not in flow and (
                        flow.get("breakthroughMm", 0) <
                        flow.get("surfaceSpreadMm", 0)
                        + flow.get("uncertaintyMm", 0)
                    ):
                        raise ValueError("Zapas wiercenia jest mniejszy niż "
                                         "zmierzona nierówność i budżet błędu.")
                    if self.calibration.profiles.active["id"] != "default":
                        raise ValueError("Wiercenie wymaga profilu roboczego "
                                         "bez korekty frezu V.")
                if native_sd:
                    if self.transport != "wifi" or not flow or surface is None:
                        raise ValueError("Tryb SD wymaga projektu, Wi-Fi i aktualnej mapy Z.")
                    self.sd.prepare(self.jobs.program, execution, surface, travel, profile)
                    return self.sd.status()
                if (project_cycle and cycle and flow and surface
                    and self.project_datum and self.transport in ("wifi", "usb")):
                    tracks = track_checkpoints(self.jobs.program, execution)
                    if not tracks:
                        raise ValueError("Program projektu nie ma rozpoznanych granic wznowienia.")
                    saved = self.recovery_snapshot(execution, tracks, surface, travel, self.project_datum)
                    execution = checkpoint_execution(execution, tracks)
                    self.journal.snapshot(saved)
                    self.isolation_recovery = saved
                result = self.jobs.start(payload.get("job_id"), execution)
                self.calibration.invalidate_repeat("Uruchomiono inny program.")
                return result
        with self.lock:
            if self.jobs.active():
                raise ValueError(
                    "Zadanie aktywne — użyj Pauzy lub Stop zadania."
                )
            return self._manual_action(action, payload)

    def _manual_action(self, action, payload):
        """Keep existing manual operations isolated from the job sender."""
        if action == "connect":
            self.cancel_tcp_retry()
            transport = payload.get("transport", "wifi")
            return self.connect(transport, log_usb=True) if payload.get("log_usb") is True else self.connect(transport)
        if action == "disconnect":
            self.cancel_tcp_retry()
            return self.disconnect()
        if action == "jog_cancel":
            with self.lock:
                if self.port is None:
                    raise ValueError("Connect first")
                try:
                    self.port.write(b"\x85")
                    if self.manual_status_deadline is None:
                        self._status()
                except Exception as error:
                    self._close(str(error))
                    raise RuntimeError(str(error)) from error
            return
        command = manual_command(action, payload)
        with self.lock:
            if self.port is None:
                raise ValueError("Connect first")
            try:
                self._status()
                if self.report["state"] != "Idle":
                    raise ValueError("Machine must be Idle")
                modal = self._line("$G")
                if not any("G54" in line.split() for line in modal):
                    raise ValueError("G54 work coordinates required")
                self._line(command)
                # Changing zero invalidates the cached work offset.
                if action.startswith("zero_"):
                    self.project_grid = None
                    if action == "zero_xy":
                        self.project_datum = None
                    self.probe.completed_job_id = None
                    self.offset = None
                    self.surface.invalidate("Ręcznie zmieniono zero materiału.")
                    self.calibration.invalidate("Ręcznie zmieniono zero.")
                if action == "jog" and self.transport == "wifi":
                    self._manual_wifi_status()
                else:
                    self._status()
            except ValueError:
                raise
            except Exception as error:
                self._close(str(error), link_failure=isinstance(error, OSError))
                raise RuntimeError(str(error)) from error

    def worker(self, stop):
        """Poll the owned link and retry an unexpected TCP loss."""
        last_poll = 0
        while not stop.wait(0.02):
            with self.lock:
                # The UI samples twice per second. Avoid ten TCP queries per
                # second while idle, especially on a lossy Wi-Fi link.
                interval = 1 if self.sd.active() else .5 if (self.transport == "wifi" and self.manual_status_deadline is None
                                  and (self.report or {}).get("state") == "Idle"
                                  and not self.project_cycle.active()
                                  and not (self.calibration.cycle or {}).get("active")) else .1
                if self.last_probe.active():
                    self.last_probe.tick(self)
                elif self.calibration.runner.active():
                    self.calibration.runner.tick(self)
                elif self.jobs.active():
                    self.jobs.tick(self)
                elif self.port is not None and (
                    time.monotonic() - last_poll >= interval
                ):
                    last_poll = time.monotonic()
                    try:
                        if (self.transport == "wifi" and not self.project_cycle.active()
                            and not (self.calibration.cycle or {}).get("active")
                            and (self.report or {}).get("state") in ("Idle", "Jog")):
                            self._manual_wifi_status()
                        else:
                            self._status()
                    except Exception as error:
                        self._close(str(error), link_failure=self.sd.active() or isinstance(error, OSError))
                self.calibration.tick_cycle(self)
                self.project_cycle.tick(self)
                self.sd.tick()
                self.tick_tcp_retry()
                if self.port is not self.usb_console:
                    self.usb_console.drain()
        with self.lock:
            if self.last_probe.active():
                self.last_probe.abort(
                    self, "Usługa zatrzymana podczas sondowania."
                )
            if self.jobs.active():
                self.jobs.abort(self, "Usługa zatrzymana podczas zadania.")
            if self.calibration.runner.active():
                self.calibration.runner.abort(
                    self, "Usługa zatrzymana podczas próby."
                )
            self._close("Service stopped")
            self.usb_console.close()

# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
