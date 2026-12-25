# ---------------------------------------------------------------------------
# jobs.py
# 2026-10-19
# - Validated original/adjusted GRBL streams and one asynchronous sender.
# ---------------------------------------------------------------------------
"""Upload never touches USB; only explicit operator start/resume runs code."""

import logging
import math
import re
import secrets
import threading
import time

from monitor.probe_settings import ISOLATION_Z_RATES

MAX_FILE_BYTES = 1024 * 1024
MAX_PROGRAM_COMMANDS = 60_000
ACTIVE = {"running", "draining", "pausing", "paused", "resuming"}
WORD = re.compile(r"([A-Z])([+-]?(?:\d+(?:\.\d*)?|\.\d+))")
G_CODES = {0, 1, 4, 17, 21, 40, 49, 54, 80, 90, 94}
M_CODES = {2, 3, 5, 30}


def parse_program(name, content, *, generated_z_feed=None):
    """Accept bounded, absolute linear mill jobs, with explicit units/modes."""
    if not isinstance(name, str) or not isinstance(content, str):
        raise ValueError("Nazwa i zawartość pliku muszą być tekstem.")
    name = name.replace("\\", "/").split("/")[-1]
    if len(name) > 128 or not name.lower().endswith(
        (".nc", ".gcode", ".tap", ".ngc")
    ):
        raise ValueError("Wybierz plik .nc, .gcode, .tap lub .ngc.")
    if len(content.encode("utf-8")) > MAX_FILE_BYTES:
        raise ValueError("Limit pliku: 1 MiB.")
    lines = []
    modes = set()
    motion = None
    feed = None
    power = None
    spindle_on = False
    ended = False
    point = {"X": None, "Y": None, "Z": None}
    bounds = {axis: [None, None] for axis in point}
    first_move = True
    max_feed = 0
    max_power = 0
    z_feeds = set()
    cam_profile = None
    v_outline_start = None
    pass_starts = []
    for number, raw in enumerate(content.splitlines(), 1):
        if not raw.isascii() or any(
            ord(char) < 32 and char != "\t" for char in raw
        ):
            raise ValueError(f"Linia {number}: wymagany tekst ASCII.")
        if "BARK_BEETLE_PROFILE" in raw:
            match = re.fullmatch(
                r"; BARK_BEETLE_PROFILE ([0-9a-f]{16}) ([0-9a-f]{64})",
                raw.strip(),
            )
            if match is None or cam_profile is not None or lines:
                raise ValueError("Niepoprawny nagłówek profilu CAM.")
            cam_profile = {"id": match[1], "fingerprint": match[2]}
        if raw.strip() == "; BARK_BEETLE_V_OUTLINE":
            if not cam_profile or v_outline_start is not None or not lines:
                raise ValueError("Niepoprawny nagłówek obrysu frezem V.")
            v_outline_start = len(lines)
        marker = re.fullmatch(r"; BARK_BEETLE_PASS (isolation|outline) ([1-4]) ([01])", raw.strip())
        if marker:
            kind, ordinal, stop = marker.groups()
            if pass_starts and pass_starts[-1]["index"] == len(lines):
                raise ValueError("Brak poleceń między przejazdami.")
            pass_starts.append({"index": len(lines), "kind": kind,
                                "number": int(ordinal), "stop": stop == "1"})
        raw = raw.split(";", 1)[0]
        raw = re.sub(r"\([^()]*\)", "", raw)
        if "(" in raw or ")" in raw:
            raise ValueError(f"Linia {number}: błędny komentarz.")
        command = "".join(raw.upper().split())
        if not command or command == "%":
            continue
        if ended:
            raise ValueError(f"Linia {number}: kod po końcu programu.")
        words = WORD.findall(command)
        if "".join(letter + value for letter, value in words) != command:
            raise ValueError(f"Linia {number}: niedozwolona składnia.")
        values = {}
        codes = {"G": [], "M": []}
        normalized = []
        for letter, value in words:
            value_number = float(value)
            if not math.isfinite(value_number) or abs(value_number) > 100000:
                raise ValueError(f"Linia {number}: wartość poza zakresem.")
            if letter == "N":
                if value_number < 0 or not value_number.is_integer():
                    raise ValueError("Niepoprawny numer linii.")
                continue
            if letter in codes:
                allowed = G_CODES if letter == "G" else M_CODES
                if value_number not in allowed:
                    raise ValueError(
                        f"Linia {number}: {letter}{value} nieobsługiwane. "
                        "Użyj liniowego G-code GRBL, bez M6/probing/homing."
                    )
                codes[letter].append(int(value_number))
            elif letter in "XYZFSP":
                if letter in values:
                    raise ValueError(f"Linia {number}: powtórzone {letter}.")
                values[letter] = value_number
            else:
                raise ValueError(f"Linia {number}: słowo {letter} zabronione.")
            normalized.append(letter + value)
        if len(codes["M"]) > 1:
            raise ValueError("Jedna funkcja M na linię.")
        move_codes = [code for code in codes["G"] if code in (0, 1, 4)]
        if len(move_codes) > 1:
            raise ValueError("Jedna funkcja ruchu na linię.")
        modes.update(codes["G"])
        if move_codes and move_codes[0] in (0, 1):
            motion = move_codes[0]
        if "F" in values:
            feed = values["F"]
            # Only the internal compensated stream may specify a faster
            # vertical travel. Never infer this permission from file contents.
            vertical_travel = (
                (feed in generated_z_feed if isinstance(generated_z_feed, list)
                 else feed == generated_z_feed) and feed in ISOLATION_Z_RATES
                and re.fullmatch(r"G1Z-?\d+\.\d{4}F\d+", command)
            )
            if not 1 <= feed <= 300 and not vertical_travel:
                raise ValueError("Posuw F musi być 1–300 mm/min.")
            max_feed = max(max_feed, feed)
        if "S" in values:
            power = values["S"]
            if not 0 <= power <= 1000:
                raise ValueError("Moc S musi być 0–1000; to nie RPM.")
            max_power = max(max_power, power)
        if 3 in codes["M"]:
            if power is None or power <= 0:
                raise ValueError("M3 wymaga wcześniejszej lub tej samej S>0.")
            spindle_on = True
        if 5 in codes["M"]:
            spindle_on = False
        axes = [axis for axis in point if axis in values]
        if 4 in move_codes:
            if axes or "P" not in values or not 0 <= values["P"] <= 10:
                raise ValueError("G4 wymaga P od 0 do 10 s, bez osi.")
        elif "P" in values:
            raise ValueError("P jest dostępne tylko dla G4.")
        if axes:
            if not {21, 90, 94, 54}.issubset(modes) or motion not in (0, 1):
                raise ValueError("Przed ruchem wymagane G21 G90 G94 G54.")
            if motion == 1 and feed is None:
                raise ValueError("G1 wymaga określonego posuwu F.")
            if motion == 1 and feed > 300 and "F" not in values:
                raise ValueError("Przywróć posuw po szybkim ruchu Z.")
            if motion == 1 and "Z" in axes and not any(
                axis in axes for axis in ("X", "Y")
            ):
                z_feeds.add(feed)
            if first_move:
                if axes != ["Z"] or values["Z"] <= 0 or motion != 0:
                    raise ValueError("Pierwszy ruch: G0 Z>0, bez X/Y.")
                first_move = False
            if any(axis in axes for axis in ("X", "Y")):
                if point["X"] is None or point["Y"] is None:
                    if not {"X", "Y"}.issubset(values):
                        raise ValueError("Pierwszy ruch XY musi podać X i Y.")
            for axis in axes:
                point[axis] = values[axis]
                limits = bounds[axis]
                limits[0] = (values[axis] if limits[0] is None
                             else min(limits[0], values[axis]))
                limits[1] = (values[axis] if limits[1] is None
                             else max(limits[1], values[axis]))
        if 2 in codes["M"] or 30 in codes["M"]:
            if spindle_on:
                raise ValueError("Przed końcem programu wymagane M5.")
            ended = True
        normalized = "".join(normalized)
        if len(normalized) > 78:
            raise ValueError(f"Linia {number}: maksymalnie 78 znaków.")
        if normalized:
            lines.append({"source_line": number, "code": normalized})
        if len(lines) > MAX_PROGRAM_COMMANDS:
            raise ValueError(f"Limit: {MAX_PROGRAM_COMMANDS} poleceń.")
    if first_move or point["X"] is None or point["Y"] is None:
        raise ValueError("Plik musi zawierać ruch Z i XY.")
    if spindle_on or not any(line["code"] == "M5" for line in lines):
        raise ValueError(
            "Wymagana osobna linia M5 i wyłączone wrzeciono na końcu."
        )
    if pass_starts and pass_starts[-1]["index"] >= len(lines):
        raise ValueError("Brak poleceń po znaczniku przejazdu.")
    for axis, maximum in (("X", 300), ("Y", 180), ("Z", 20)):
        low, high = bounds[axis]
        if low is not None and (low < -maximum or high > maximum):
            raise ValueError(f"Zakres {axis} przekracza limit ±{maximum} mm.")
    return {"name": name, "lines": lines, "bounds_mm": bounds,
            "max_feed": max_feed, "max_power": max_power,
            "z_feeds": sorted(z_feeds), "cam_profile": cam_profile,
            **({"v_outline_start": v_outline_start} if v_outline_start is not None else {}),
            **({"pass_starts": pass_starts} if pass_starts else {})}


class JobRunner:
    """One serial reader runs ticks; HTTP controls only queue state requests."""

    def __init__(self):
        self.lock = threading.RLock()
        self.program = None
        self.execution = None
        self.job_id = None
        self.state = "empty"
        self.acknowledged = 0
        self.pending = None
        self.error = None
        self.requested = None
        self.query_at = 0
        self.pending_at = 0
        self.receive = b""
        self.waiting_resume = False
        self.error_line = None
        self.checkpoint = 0
        self.wait_checkpoint = None
        self.checkpoint_idle = False
        self.wait_park = None
        self.parked = None
        self.wait_motion = None
        self.motion_idle = False
        self.motion_used = False
        self.drain_idle = False
        self.tool_returning = False
        self.return_ready = None

    def active(self):
        """Include held/draining jobs, so manual commands cannot interleave."""
        with self.lock:
            return self.state in ACTIVE

    def load(self, program):
        """Replace a validated in-memory program only when no job owns USB."""
        with self.lock:
            if self.active():
                raise ValueError("Najpierw zakończ lub przerwij zadanie.")
            self.program = program
            self.execution = None
            self.job_id = secrets.token_hex(12)
            self.state = "ready"
            self.acknowledged = 0
            self.error = None
            self.pending = None
            self.error_line = None

    def start(self, job_id, execution=None, *, checkpoint=0):
        """Start the validated program on the station."""
        with self.lock:
            if self.state not in ("ready", "completed", "stopped", "failed"):
                raise ValueError("Zadanie nie jest gotowe.")
            if self.program is None or job_id != self.job_id:
                raise ValueError("Plik się zmienił — odśwież podgląd.")
            self.execution = execution
            self.state = "running"
            self.acknowledged = 0
            self.pending = None
            self.error = None
            self.requested = None
            self.receive = b""
            self.error_line = None
            self.waiting_resume = False
            self.query_at = 0
            self.checkpoint = checkpoint
            self.wait_checkpoint = None
            self.checkpoint_idle = False
            self.wait_park = None
            self.parked = None
            self.wait_motion = None
            self.motion_idle = False
            self.motion_used = False
            self.drain_idle = False
            self.tool_returning = False
            self.return_ready = None
            return

    def clear(self):
        """Forget an inactive upload without any serial or filesystem access."""
        with self.lock:
            if self.active():
                raise ValueError("Najpierw przerwij aktywne zadanie.")
            self.program = None
            self.execution = None
            self.job_id = None
            self.state = "empty"
            self.acknowledged = 0
            self.pending = None
            self.error = None
            self.error_line = None
            self.parked = None

    def control(self, action, job_id=None):
        """Queue hold, explicit resume or abort for the serial worker."""
        with self.lock:
            if action == "pause" and self.state in ("running", "draining"):
                self.requested = "pause"
                self.state = "pausing"
                self.waiting_resume = False
            elif action == "pass_start" and self.state == "paused" and self.parked:
                if job_id != self.job_id:
                    raise ValueError("Program się zmienił.")
                self.parked = None
                self.state = "running"
                return
            elif action == "resume" and self.state == "paused" and not self.parked:
                if job_id != self.job_id:
                    raise ValueError("Plik się zmienił.")
                self.requested = "resume"
                self.state = "resuming"
                self.return_ready = None
                return
            elif action == "stop" and self.active():
                self.requested = "stop"
            else:
                raise ValueError("Akcja niedostępna w tym stanie zadania.")

    def status(self):
        """Report accepted lines separately from physical job completion."""
        with self.lock:
            program = self.execution or self.program
            total = len(program["lines"]) if program else 0
            source_line = self.error_line
            if self.pending is not None and program:
                source_line = program["lines"][self.pending]["source_line"]
            return {
                "id": self.job_id, "state": self.state,
                "name": program["name"] if program else None,
                "total": total, "acknowledged": self.acknowledged,
                "parked_pass": ({key: self.parked[key] for key in ("number", "kind")}
                                if self.parked else None),
                "tool_returning": self.tool_returning and self.state in ACTIVE,
                "tool_returned": self.tool_returning and self.state == "completed",
                "source_line": source_line, "error": self.error,
                "bounds_mm": program["bounds_mm"] if program else None,
                "max_feed": program["max_feed"] if program else None,
                "max_power": program["max_power"] if program else None,
                "compensated": bool(program and program.get("compensated")),
                "pcb_flow": program.get("pcb_flow") if program else None,
                "tool_geometry": program.get("tool_geometry")
                if program else None,
                "xy_feed": program.get("xy_feed") if program else None,
                "cam_profile": program.get("cam_profile") if program else None,
                "z_feeds": self.program.get("z_feeds", [])
                if self.program else [],
            }

    def abort(self, controller, reason, state="failed", *, failure=None):
        """Attempt GRBL hold/reset, discard the stream and require reconnect."""
        with self.lock:
            report = controller.report or {}
            was_running = self.state == "running"
            reset = "unavailable"
            try:
                if controller.port is not None:
                    controller.port.write(b"!\x18")
                    reset = "sent"
            except Exception as error:
                reset = type(error).__name__
            self.state = state
            if self.pending is not None and self.program:
                program = self.execution or self.program
                command = program["lines"][self.pending]
                self.error_line = command["source_line"]
            self.error = reason + (
                " Sprawdź wrzeciono; połącz i ustaw zero ponownie."
            )
            if self.motion_used and controller.pass_motion.path.is_file():
                self.error += " Nastawy ruchu zostaną przywrócone po połączeniu w Idle."
            logging.warning(
                "CNC job interrupted: id=%s transport=%s cause=%s detail=%s "
                "last_state=%s work_position=%s machine_position=%s status_age_s=%s "
                "accepted=%s source_line=%s completed_tracks=%s stop_reset=%s tool_return=%s",
                self.job_id, controller.transport, failure or state, reason, report.get("state"),
                report.get("position"), report.get("MPos"),
                round(time.monotonic()-controller.report_time, 3) if controller.report_time is not None else None,
                self.acknowledged, self.error_line, self.checkpoint, reset,
                self.tool_returning,
            )
            controller.save_isolation_interruption(self, failure or state, reason, was_running)
            if controller.isolation_recovery and controller.isolation_recovery["job_id"] == self.job_id:
                self.error = reason + " Postęp zapisany. Sprawdź wrzeciono i otwórz wznowienie w projekcie."
            self.pending = None
            self.parked = None
            self.requested = None
            controller._close(self.error, link_failure=failure in ("tcp", "status_timeout"))

    def tick(self, controller):
        """Nonblocking send-response pump, called only by the serial owner."""
        with self.lock:
            if not self.active():
                return
            now = time.monotonic()
            if controller.port is None:
                self.abort(controller, "Utrata połączenia ze sterownikiem CNC.")
                return
            try:
                checkpoint_confirmed = False
                if self.requested == "stop":
                    self.abort(controller, "Przerwano zadanie.", "stopped")
                    return
                if self.requested == "resume":
                    if controller.report_time is None or (
                        now - controller.report_time > 2
                    ):
                        raise RuntimeError("Status nieaktualny; nie wznowiono.")
                    controller.port.write(b"~")
                    self.waiting_resume = True
                    self.pending_at = now
                    self.requested = None
                if self.requested == "pause":
                    controller.port.write(b"!")
                    self.requested = None
                available = controller.port.in_waiting
                if available:
                    self.receive += controller.port.read(min(available, 4096))
                    if len(self.receive) > 8192:
                        raise RuntimeError("Za długa odpowiedź sterownika.")
                    while b"\n" in self.receive:
                        raw, self.receive = self.receive.split(b"\n", 1)
                        line = raw.decode("ascii", errors="replace").strip()
                        if line.startswith("<"):
                            controller._accept_status(line)
                            machine = controller.report["state"]
                            if machine.startswith("Alarm"):
                                raise RuntimeError("Alarm sterownika.")
                            if machine not in (
                                "Idle", "Run", "Hold:0", "Hold:1"
                            ):
                                raise RuntimeError(
                                    "Nieoczekiwany stan: " + machine
                                )
                            if self.wait_checkpoint is not None and machine == "Idle":
                                controller.confirm_project_checkpoint(self, self.wait_checkpoint)
                                self.checkpoint = self.wait_checkpoint
                                self.wait_checkpoint = None
                                self.checkpoint_idle = True
                                checkpoint_confirmed = True
                            if self.wait_park is not None and machine == "Idle":
                                parked = self.wait_park
                                position = controller.report["position"]
                                if position is None or any(abs(a-b) > .01 for a, b in zip(position, parked["position"])):
                                    raise RuntimeError("Nie potwierdzono pozycji oczekiwania.")
                                self.parked, self.wait_park = parked, None
                                self.state = "paused"
                            if self.wait_motion is not None:
                                self.motion_idle = machine == "Idle"
                            if self.state == "pausing" and machine in (
                                "Hold:0", "Idle"
                            ):
                                self.state = "paused"
                            if machine.startswith("Hold") and self.state in (
                                "running", "draining"
                            ):
                                self.state = (
                                    "paused" if machine == "Hold:0"
                                    else "pausing"
                                )
                            if self.state == "resuming" and machine in (
                                "Run", "Idle"
                            ):
                                self.waiting_resume = False
                                self.state = "running"
                                self.error = None
                            if self.state == "draining":
                                self.drain_idle = machine == "Idle"
                        elif line == "ok":
                            if self.pending is None:
                                raise RuntimeError(
                                    "Nieoczekiwane potwierdzenie."
                                )
                            command = (self.execution or self.program)["lines"][self.pending]
                            if "checkpoint" in command:
                                self.wait_checkpoint = command["checkpoint"]
                                self.query_at = 0
                            if "park_pass" in command:
                                self.wait_park = command["park_pass"]
                                self.query_at = 0
                            if "pass_motion" in command:
                                self.wait_motion = command["pass_motion"]
                                self.motion_idle = False
                                self.query_at = 0
                            self.acknowledged += 1
                            self.pending = None
                        elif line.startswith(("error:", "ALARM:", "Grbl")):
                            raise RuntimeError(line)
                if self.state == "draining" and self.drain_idle and not self.receive:
                    program = self.execution or self.program
                    target = program.get("tool_return")
                    if self.acknowledged < len(program["lines"]):
                        step = program["lines"][self.acknowledged]["tool_return_step"]
                        controller.check_tool_return(target, step)
                        if step == "lift" and self.motion_used:
                            controller.pass_motion.restore(controller)
                            self.motion_used = False
                        self.return_ready = self.acknowledged
                        self.state = "running"
                        return
                    if target:
                        controller.check_tool_return(target, "arrived")
                    if self.motion_used:
                        controller.pass_motion.restore(controller)
                    controller.finish_project_journal(self)
                    self.state = "completed"
                    return
                if (self.state == "running" and self.wait_motion is not None
                    and self.motion_idle and not self.receive):
                    self.motion_used = True
                    controller.pass_motion.apply(controller, self.wait_motion)
                    self.wait_motion = None
                    return
                if now - self.query_at >= 0.5:
                    controller.port.write(b"?")
                    self.query_at = now
                if controller.report_time is None or (
                    now - controller.report_time > 3
                ):
                    self.abort(controller, "Brak aktualnego statusu CNC przez 3 s.",
                               failure="status_timeout")
                    return
                waiting = any(value is not None for value in (
                    self.pending, self.wait_checkpoint, self.wait_park, self.wait_motion))
                if waiting and self.state == "running":
                    if now - self.pending_at > 120:
                        raise TimeoutError(
                            "Brak potwierdzenia linii; bez ponawiania."
                        )
                if not checkpoint_confirmed and self.state == "running" and not waiting:
                    commands = (self.execution or self.program)["lines"]
                    if self.acknowledged == len(commands):
                        # ok means accepted; only a subsequent Idle means done.
                        self.state = "draining"
                        self.drain_idle = False
                    else:
                        next_line = commands[self.acknowledged]
                        if (next_line.get("tool_return_step")
                                and self.return_ready != self.acknowledged):
                            self.tool_returning = True
                            self.state = "draining"
                            self.drain_idle = False
                            self.query_at = 0
                            return
                        self.pending = self.acknowledged
                        code = next_line["code"] + "\n"
                        self.checkpoint_idle = False
                        controller.port.write(code.encode("ascii"))
                        self.pending_at = now
            except OSError as error:
                self.abort(controller, str(error), failure="tcp" if controller.transport == "wifi" else "io")
            except Exception as error:
                self.abort(controller, str(error))

# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
