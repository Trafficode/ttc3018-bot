# ---------------------------------------------------------------------------
# cnc.py
# 2026-11-13
# - Single connection owner with explicit drill-tip overrun and fresh-Z gates.
# ---------------------------------------------------------------------------
"""Single-owner CNC access with bounded TCP retry and operator-authorized work."""

import logging
import math
import secrets
import threading
import time
from monitor.jobs import JobRunner, parse_program
from monitor.probes import ZProbe
from monitor.probe_settings import ProbeSettings
from monitor.surfaces import SurfaceScan
from monitor.compensation import compensate_program, live_offset
from monitor.feed import with_xy_feed
from monitor.pass_parking import prepare_passes
from monitor.pass_motion import PassMotion
from monitor.calibration import Calibration, with_cut_depth
from monitor.profile_test import preview as profile_preview
from monitor.project_cycle import ProjectCycle
from monitor.cnc_tcp import GrblTcp
from monitor.isolation_recovery import checkpoint_execution, track_checkpoints

SERIAL_PATH = "/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0"
WIFI_ADDRESS = ("192.168.1.20", 23)
WIFI_ENDPOINT = "{}:{}".format(*WIFI_ADDRESS)
JOG_LIMITS_MM = {"X": 300, "Y": 180, "Z": 10}
LINK_LOST = "Połączenie CNC zostało przerwane."
TCP_RETRY_COUNT = 10
TCP_RETRY_SECONDS = 2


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
        self.port = None
        self.transport = None
        self.report = None
        self.report_time = None
        self.offset = None
        self.project_datum = None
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
        self.isolation_recovery = None
        self.tcp_events = {"epoch": secrets.token_hex(8), "disconnects": 0, "returns": 0, "resumes": 0}
        self.tcp_retry_at = None
        self.tcp_attempt = 0
        self.tcp_lost = False

    def _close(self, error, *, link_failure=False):
        if link_failure and self.port is not None and self.transport == "wifi":
            self.tcp_events["disconnects"] += 1
            self.tcp_lost = True
            self.tcp_attempt = 0
            if self.probe_settings.values["tcp_auto_reconnect"]:
                self.tcp_retry_at = time.monotonic() + TCP_RETRY_SECONDS
        if self.project_cycle.active():
            self.project_cycle.fail(error)
        self.calibration.cancel_cycle()
        self.project_datum = None
        self.calibration.invalidate("Połączenie CNC zostało przerwane.")
        if self.surface.valid:
            self.surface.invalidate(LINK_LOST)
        self.probe_tested = False
        if self.port is not None:
            self.port.close()
        self.port = None
        self.transport = None
        self.report = None
        self.report_time = None
        self.offset = None
        self.error = error
        self.info = []

    def _read(self):
        line = self.port.readline(1025)
        if len(line) > 1024:
            raise RuntimeError("Oversized controller reply")
        return line.decode("ascii", errors="replace").strip()

    def _status(self, starting=False):
        self.port.write(b"?")
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            line = self._read()
            if line.startswith("<"):
                self._accept_status(line)
                return
            if starting and line.startswith("Grbl"):
                saved = self.isolation_recovery
                if saved and saved.get("interruption"):
                    saved["interruption"]["stable_xy"] = None
                continue
            if line.startswith(("Grbl", "ALARM:")):
                raise RuntimeError("Controller reset or alarm: " + line)
        raise TimeoutError("Brak aktualnego statusu CNC.")

    def _accept_status(self, line):
        """Update cached coordinates from either polling or the job reader."""
        report = parse_status(line)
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
        raise RuntimeError("Reply timeout; command outcome unknown")

    def connect(self, transport="wifi"):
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
                else:
                    if self.isolation_recovery and self.isolation_recovery.get("interruption"):
                        self.isolation_recovery["interruption"]["stable_xy"] = None
                    import serial

                    port = serial.Serial(
                        port=None, baudrate=115200, timeout=0.2,
                        write_timeout=1, exclusive=True,
                    )
                    port.dtr = False
                    port.rts = False
                    port.port = SERIAL_PATH
                    self.port = port
                    port.open()
                    # Opening USB may reset the ESP32, which boots in seconds.
                    time.sleep(7)
                    port.reset_input_buffer()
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
                if transport == "wifi" and self.tcp_lost:
                    self.tcp_events["returns"] += 1
                    self.tcp_lost = False
            except Exception as error:
                label = f"Wi-Fi ({WIFI_ENDPOINT})" if transport == "wifi" else "USB"
                reason = f"{label}: {error}"
                logging.warning("CNC connect failed: transport=%s cause=%s detail=%s",
                                transport, type(error).__name__, error)
                if not isinstance(error, OSError) and self.isolation_recovery and self.isolation_recovery.get("interruption"):
                    self.isolation_recovery["interruption"]["stable_xy"] = None
                self._close(reason)
                raise RuntimeError(reason) from error

    def cancel_tcp_retry(self):
        self.tcp_retry_at = None
        self.cancel_auto_resume()

    def cancel_auto_resume(self):
        saved = self.isolation_recovery
        if saved and saved.get("interruption"):
            saved["interruption"]["auto_lease"] = None

    def tick_tcp_retry(self):
        if self.port is not None or self.tcp_retry_at is None or time.monotonic() < self.tcp_retry_at:
            return
        self.tcp_attempt += 1
        try:
            self.connect("wifi")
        except RuntimeError:
            if self.tcp_attempt < TCP_RETRY_COUNT:
                self.tcp_retry_at = time.monotonic() + TCP_RETRY_SECONDS
            else:
                self.cancel_tcp_retry()
            return
        self.tcp_retry_at = None
        ready = self.isolation_recovery_status()
        if ready and ready["autoPending"]:
            try:
                self.resume_isolation({"recovery_id": ready["id"], "confirmed": True}, automatic=True)
            except (RuntimeError, OSError) as error:
                self.cancel_tcp_retry()
                self._close(str(error), link_failure=isinstance(error, OSError))
                return
            except ValueError as error:
                logging.warning("CNC automatic resume skipped: %s", error)
        self.cancel_tcp_retry()

    def status(self):
        """Return a cached report without accessing the link."""
        with self.lock:
            age = None
            if self.report_time is not None:
                age = time.monotonic() - self.report_time
            connected = self.port is not None
            fresh = connected and age is not None and age < 2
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
                "transport": self.transport,
                "wifi_endpoint": WIFI_ENDPOINT,
                "fresh": fresh,
                "state": self.report["state"] if fresh else None,
                "position": self.report["position"] if fresh else None,
                "project_datum": self.project_datum,
                "project_cycle": self.project_cycle.status(),
                "project_recovery": self.isolation_recovery_status(),
                "tcp_recovery": {**self.tcp_events, "retrying": self.tcp_retry_at is not None,
                                 "attempt": self.tcp_attempt, "limit": TCP_RETRY_COUNT},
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

    def load_flow_program(self, payload, operation):
        """Attach trusted workflow metadata only through the internal loader."""
        with self.lock:
            self.action("job_load", payload)
            self.probe.completed_job_id = None
            self.jobs.program["pcb_flow"] = operation

    def save_isolation_interruption(self, runner, cause, detail, was_running=False):
        saved = self.isolation_recovery
        if (runner is not self.jobs or not saved or saved["job_id"] != runner.job_id
            or self.transport != "wifi" or not self.surface.valid
            or not self.project_cycle.active()):
            return
        report = self.report or {}
        stable = report.get("position") if runner.checkpoint_idle and report.get("state") == "Idle" else None
        owner = self.project_cycle
        saved["interruption"] = {
            "id": secrets.token_hex(16),
            "cause": cause, "detail": detail, "first": runner.checkpoint,
            "stable_xy": stable[:2] if stable else None, "stable_position": stable,
            "auto_lease": owner.lease if stable and was_running and owner.record.get("autoResume")
            and self.probe_settings.values["tcp_auto_resume"] else None,
            "auto_heartbeat": owner.heartbeat_at,
        }

    def isolation_recovery_status(self):
        saved = self.isolation_recovery
        if (not saved or not saved.get("interruption") or self.jobs.state != "failed"
            or self.jobs.job_id != saved["job_id"] or self.surface.map_id != saved["map_id"]
            or self.surface.reason != LINK_LOST
            or self.calibration.profiles.active["fingerprint"] != saved["fingerprint"]):
            return None
        failure = saved["interruption"]
        position = (self.report or {}).get("position")
        stable_xy = failure["stable_xy"]
        verify = stable_xy is None or not position or any(
            abs(a-b) > .002 for a, b in zip(position[:2], stable_xy))
        block = None
        if self.port is None or self.transport != "wifi":
            block = "Połącz ponownie przez Wi-Fi."
        elif (self.report_time is None or time.monotonic()-self.report_time >= 2
              or not position or self.report["state"] != "Idle"):
            block = "Poczekaj na aktualną pozycję i stan Idle."
        elif self.report["probe_triggered"]:
            block = "Odsuń frez od miedzi. Sonda ma być rozwarta."
        elif self.offset is not None and any(abs(a-b) > .002 for a, b in zip(self.offset, saved["offset"])):
            block = "Zera X/Y/Z różnią się od zapisanej mapy."
        return {"id": failure["id"], "setupId": saved["datum"]["setupId"],
                "camId": saved["cam_id"], "track": failure["first"]+1,
                "total": len(saved["tracks"]), "point": saved["tracks"][failure["first"]]["start"],
                "requiresReference": verify, "referenceXY": self.surface.reference_xy,
                "reason": block, "detail": failure["detail"],
                "autoPending": bool(failure["auto_lease"] and failure["stable_xy"] is not None
                                    and time.monotonic()-failure["auto_heartbeat"] <= 8)}

    def resume_isolation(self, payload, *, automatic=False):
        ready = self.isolation_recovery_status()
        if (not ready or ready["id"] != payload.get("recovery_id") or
            payload.get("confirmed") is not True or self.project_cycle.active()):
            raise ValueError("Brak aktualnego punktu wznowienia.")
        if ready["reason"]:
            raise ValueError(ready["reason"])
        self._status()
        ready = self.isolation_recovery_status()
        if not ready:
            raise ValueError("Punkt wznowienia zmienił się.")
        if ready["reason"]:
            raise ValueError(ready["reason"])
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
        if any(abs(a-b) > .002 for a, b in zip(offset, saved["offset"])):
            raise ValueError("Zera X/Y/Z różnią się od zapisanej mapy.")
        self.calibration.profiles.check_program(self.jobs.program, {})
        first = saved["interruption"]["first"]
        execution = checkpoint_execution(saved["execution"], saved["tracks"], first)
        if automatic and time.monotonic()-interruption["auto_heartbeat"] > 8:
            raise ValueError("Sesja operatora wygasła. Wznów ręcznie.")
        self.jobs.start(self.jobs.job_id, execution, checkpoint=first)
        datum = saved["datum"]
        result = self.project_cycle.reserve(datum["setupId"], "isolation", datum["id"],
                                            self.report["position"], auto_resume=automatic)
        if automatic:
            self.project_cycle.lease = interruption["auto_lease"]
            self.project_cycle.heartbeat_at = interruption["auto_heartbeat"]
        self.project_cycle.record.update(phase="cutting", jobId=self.jobs.job_id)
        result["cycle"] = self.project_cycle.status()
        self.project_datum = datum
        self.surface.valid, self.surface.reason = True, None
        saved["interruption"] = None
        self.tcp_events["resumes"] += 1
        logging.info("CNC isolation resumed: id=%s track=%s map=%s", saved["job_id"], first+1, saved["map_id"])
        return result

    def action(self, action, payload, *, project_cycle=False):
        """Exclude all other senders while a probe owns the serial stream."""
        with self.lock:
            if action == "project_cycle_heartbeat":
                saved = self.isolation_recovery
                interruption = saved.get("interruption") if saved else None
                lease = payload.get("lease")
                if not self.project_cycle.active() and interruption and interruption["auto_lease"] and isinstance(lease, str) and secrets.compare_digest(lease, interruption["auto_lease"]):
                    if time.monotonic()-interruption["auto_heartbeat"] > 8:
                        interruption["auto_lease"] = None
                        raise ValueError("Sesja automatycznego wznowienia wygasła.")
                    interruption["auto_heartbeat"] = time.monotonic()
                    return
                return self.project_cycle.heartbeat(payload.get("lease"), self)
            if action == "tcp_retry_cancel":
                return self.cancel_tcp_retry()
            if action == "project_cycle_stop":
                self.cancel_tcp_retry()
                return self.project_cycle.stop(self)
            if self.project_cycle.active() and self.project_cycle.record["phase"] != "loading" and not project_cycle and action not in ("job_pause", "job_resume", "job_pass_start", "job_stop", "probe_stop", "job_heartbeat"):
                raise ValueError("Etap PCB jest aktywny. Użyj Pauzy lub Stop.")
            if action == "profile_test_heartbeat":
                return self.calibration.heartbeat_cycle(payload.get("lease"))
            if action == "probe_stop":
                self.project_cycle.stop(self)
                self.calibration.cancel_cycle()
                return self.last_probe.cancel()
            if action == "probe_heartbeat":
                return self.last_probe.heartbeat(payload.get("lease"))
            if self.last_probe.active():
                raise ValueError("Sondowanie aktywne — użyj Przerwij sondę.")
            if self.calibration.runner.active() and action not in (
                "job_pause", "job_resume", "job_pass_start", "job_stop", "job_heartbeat"
            ):
                raise ValueError("Próba aktywna — użyj Pauzy lub Stop.")
            if action == "project_recover":
                try:
                    return self.resume_isolation(payload)
                except (RuntimeError, OSError) as error:
                    if self.isolation_recovery and self.isolation_recovery.get("interruption"):
                        self.isolation_recovery["interruption"]["stable_xy"] = None
                    self._close(str(error))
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
                if any(saved[key] != value for key, value in before.items()
                       if key not in ("tcp_auto_reconnect", "tcp_auto_resume")):
                    reason = "Zmieniono ustawienia sondowania i przejazdów."
                    self.surface.invalidate(reason)
                    self.calibration.invalidate(reason)
                    self.probe.completed_job_id = None
                return saved
            if action in ("probe_start", "surface_start", "job_start"):
                if not self.jobs.active():
                    self.check_project_datum()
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
            return self._action(action, payload, project_cycle=project_cycle)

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
            raise ValueError("Zero X/Y projektu zmieniło się. Ustaw je ponownie.")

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
            self.calibration.invalidate("Zmiana polaryzacji sondy.")

    def _action(self, action, payload, *, project_cycle=False):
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
        if action == "job_heartbeat":
            return runner.heartbeat(payload.get("lease"))
        if action == "job_clear":
            result = self.jobs.clear()
            self.surface.invalidate("Usunięto plik.")
            return result
        if action == "job_load":
            program = parse_program(payload.get("name"), payload.get("content"))
            with self.lock:
                self.jobs.load(program)
                self.surface.invalidate("Wczytano inny plik.")
            return
        if action == "job_start":
            with self.lock:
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
                    mechanical_map = bool(project_cycle and
                                          flow["kind"] in ("drilling", "outline"))
                    if mechanical_map:
                        if not payload.get("surface_map_id") or not getattr(
                            self.surface, "mechanical", False
                        ):
                            raise ValueError("Wykonaj świeży pomiar Z na ramie PCB.")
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
                execution = compensate_program(
                    execution or self.jobs.program, surface, travel=travel,
                    preserve_clearance=not flow,
                )
                if any(mark["stop"] for mark in self.jobs.program.get("pass_starts", ())) and (
                    not flow or flow["kind"] != "isolation"
                ):
                    raise ValueError("Plan z zatrzymaniami uruchom z etapu Ścieżki w projekcie.")
                profile = self.calibration.profiles.active
                execution = prepare_passes(self.jobs.program, execution, surface, travel, (0, 0),
                                           profile if self.jobs.program.get("cam_profile") else None)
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
                self.isolation_recovery = None
                cycle = self.project_cycle.record
                if (project_cycle and cycle and cycle["stage"] == "isolation" and flow and surface
                    and self.project_datum and self.transport == "wifi"):
                    tracks = track_checkpoints(self.jobs.program, execution)
                    if tracks:
                        self.isolation_recovery = {
                            "job_id": self.jobs.job_id, "datum": self.project_datum.copy(),
                            "cam_id": flow["id"], "map_id": surface.map_id, "offset": surface.offset[:],
                            "fingerprint": profile["fingerprint"], "execution": execution, "tracks": tracks,
                        }
                        execution = checkpoint_execution(execution, tracks)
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
            return self.connect(payload.get("transport", "wifi"))
        if action == "disconnect":
            self.cancel_tcp_retry()
            return self.disconnect()
        if action == "jog_cancel":
            with self.lock:
                if self.port is None:
                    raise ValueError("Connect first")
                try:
                    self.port.write(b"\x85")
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
                    if action == "zero_xy":
                        self.project_datum = None
                    self.probe.completed_job_id = None
                    self.offset = None
                    self.surface.invalidate("Ręcznie zmieniono zero materiału.")
                    self.calibration.invalidate("Ręcznie zmieniono zero.")
                self._status()
            except ValueError:
                raise
            except Exception as error:
                self._close(str(error))
                raise RuntimeError(str(error)) from error

    def worker(self, stop):
        """Poll the owned link and retry an unexpected TCP loss."""
        last_poll = 0
        while not stop.wait(0.02):
            with self.lock:
                if self.last_probe.active():
                    self.last_probe.tick(self)
                elif self.calibration.runner.active():
                    self.calibration.runner.tick(self)
                elif self.jobs.active():
                    self.jobs.tick(self)
                elif self.port is not None and (
                    time.monotonic() - last_poll >= 0.1
                ):
                    last_poll = time.monotonic()
                    try:
                        self._status()
                    except Exception as error:
                        self._close(str(error), link_failure=isinstance(error, OSError))
                self.calibration.tick_cycle(self)
                self.project_cycle.tick(self)
                self.tick_tcp_retry()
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

# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
