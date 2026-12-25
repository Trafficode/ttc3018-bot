# ---------------------------------------------------------------------------
# surfaces.py
# 2026-10-24
# - Guarded file grids with a 1.4 mm limit on every probe descent.
# ---------------------------------------------------------------------------
"""Reference touch, safe Z travel, serpentine sampling and map validity."""

import math
import secrets
import time

from monitor.pass_parking import needs_parking_touch
from monitor.project_grid import WRONG_POINT, at_reference, require_grid, valid_grid
from monitor.probes import ZProbe, probe_target_z

MAX_PROBE_TRAVEL = 1.4
GRID_APPROACH_MM = 1


def plan_grid(bounds, payload):
    """Build coordinates on the RPi; never trust a client point list."""
    counts = []
    for name in ("columns", "rows"):
        value = payload.get(name)
        if isinstance(value, bool) or not isinstance(value, int) or (
            not 2 <= value <= 11
        ):
            raise ValueError("Siatka: 2–11 punktów na każdej osi.")
        counts.append(value)
    columns, rows = counts
    area = payload.get("area")
    if not isinstance(area, dict):
        raise ValueError("Brak obszaru pomiaru.")
    result = {}
    for axis, limit in (("X", 300), ("Y", 180)):
        values = area.get(axis)
        if not isinstance(values, list) or len(values) != 2 or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(v) for v in values
        ):
            raise ValueError("Niepoprawne granice pomiaru.")
        low, high = values
        original = bounds[axis]
        if not -limit <= low < high <= limit or (
            original[0] is None or original[1] is None
            or low > original[0] or high < original[1]
        ):
            raise ValueError("Siatka musi obejmować cały zakres pliku.")
        result[axis] = values[:]
        count = columns if axis == "X" else rows
        if (high - low) / (count - 1) < 0.01:
            raise ValueError(
                "Rozstaw sondowania musi wynosić co najmniej 0,01 mm."
            )
    points = []
    for row in range(rows):
        for column in range(columns):
            index = columns - 1 - column if row % 2 else column
            points.append({
                "number": len(points) + 1,
                "x": result["X"][0] + index * (
                    result["X"][1] - result["X"][0]
                ) / (columns - 1),
                "y": result["Y"][0] + row * (
                    result["Y"][1] - result["Y"][0]
                ) / (rows - 1),
            })
    if payload.get("perimeterOnly") is True:
        if columns != 3 or rows != 3:
            raise ValueError("Mapa obwodu wymaga rozkładu 3×3 bez środka.")
        points = [point for point in points if point["number"] != 5]
        for index, point in enumerate(points):
            point["number"] = index + 1
    return result, points


class SurfaceScan(ZProbe):
    """One probe operation covers the reference touch and all XY/Z operations."""

    def __init__(self):
        super().__init__()
        self.map_id = None
        self.job_id = None
        self.valid = False
        self.reason = None
        self.points = []
        self.samples = []
        self.area = None
        self.offset = None
        self.reference = None
        self.reference_xy = None
        self.perimeter = False
        self.mechanical = False
        self.inherited = None
        self.sampling = False
        self.clearance = 2
        self.adaptive = False

    def active(self):
        return super().active() or self.state in (
            "xy_ack", "xy_wait", "approach_ack", "approach_wait",
        )

    def invalidate(self, reason):
        """Keep diagnostic results but never reuse them as compensation."""
        if self.map_id is not None:
            self.valid = False
            self.reason = reason

    def status(self):
        result = super().status()
        result.update({
            "kind": "surface", "id": self.map_id, "job_id": self.job_id,
            "perimeterOnly": self.perimeter,
            "mechanical": self.mechanical,
            "sourceMapId": self.inherited["id"] if self.inherited else None,
            "valid": self.valid, "reason": self.reason, "area": self.area,
            "points": self.points, "samples": self.samples,
            "reference_xy": self.reference_xy,
            "completed": len(self.samples), "total": len(self.points),
            "columns": getattr(self, "columns", None),
            "rows": getattr(self, "rows", None),
        })
        return result

    def start(self, controller, payload, *, standalone_bounds=None, standalone_outline=False, recoverable_miss=False):
        program = controller.jobs.program
        if standalone_bounds is None and (program is None or payload.get("job_id") != controller.jobs.job_id):
            raise ValueError("Plik zmienił się; odśwież plan.")
        bounds = standalone_bounds if standalone_bounds is not None else program["bounds_mm"]
        area, points = plan_grid(bounds, payload)
        outline = standalone_outline if standalone_bounds is not None else program.get("pcb_flow", {}).get("kind") == "outline"
        perimeter = payload.get("perimeterOnly") is True
        mechanical = payload.get("mechanical") is True
        inherited = None
        if mechanical:
            flow = (program or {}).get("pcb_flow") or {}
            cycle = controller.project_cycle.record or {}
            if (not recoverable_miss or standalone_bounds is not None or perimeter
                    or not cycle.get("active") or cycle.get("measureOnly")
                    or flow.get("kind") not in ("drilling", "outline")
                    or cycle.get("stage") != flow["kind"]):
                raise ValueError("Etap wymaga jednego pomiaru narzędzia podczas startu.")
            inherited = require_grid(controller, flow["projectSetupId"], flow["packageId"],
                                     cycle["thicknessMm"], cycle["baseMapId"], bounds)
            if (not at_reference(controller.report["position"])
                    or not at_reference(controller.report["position"], inherited["reference"])):
                raise ValueError(WRONG_POINT)
            if (area != inherited["area"] or payload["rows"] != inherited["rows"]
                    or payload["columns"] != inherited["columns"]):
                raise ValueError("Zmieniono obszar mapy Z.")
        if not mechanical and outline != perimeter:
            raise ValueError("Dopasuj plan pomiaru do operacji obrysu.")
        if outline and not mechanical and any(area[axis] != bounds[axis]
                           for axis in ("X", "Y")):
            raise ValueError("Punkty obrysu muszą leżeć na granicach "
                             "przebiegu frezu, bez rozszerzania mapy.")
        below = float(payload.get("below", 0.4))
        distance = float(payload.get("distance", MAX_PROBE_TRAVEL))
        reference_limit = 10 if recoverable_miss else MAX_PROBE_TRAVEL
        if not math.isfinite(distance) or not .1 <= distance <= reference_limit:
            raise ValueError(f"Pierwszy zjazd Z: wymagane 0,1–{reference_limit:g} mm.")
        if not math.isfinite(below) or not 0.1 <= below <= 0.4:
            raise ValueError("Zakres pod zerem: 0,1–0,4 mm.")
        if controller.offset is None:
            raise ValueError("Brak odczytu WCO; zaczekaj na status CNC.")
        # Only the station's project cycle and validated pass markers can
        # request a move to the project origin. Diagnostic scans stay local.
        park_at_zero = recoverable_miss and standalone_bounds is None and (
            (controller.project_cycle.record or {}).get("delivery") == "sd"
            or any(mark["stop"] for mark in program.get("pass_starts", ()))
        )
        result = super().start(controller, {**payload, "distance": distance},
                               recoverable_miss=recoverable_miss)
        self.reference_xy = controller.report["position"][:2]
        if park_at_zero and needs_parking_touch(area, self.reference_xy):
            points.insert(0, {"x": 0, "y": 0, "parking": True})
            for number, point in enumerate(points, 1):
                point["number"] = number
        self.expected_xy_offset = controller.offset[:2]
        self.map_id = secrets.token_hex(12)
        self.job_id = controller.jobs.job_id if standalone_bounds is None else None
        self.columns = payload["columns"]
        self.rows = payload["rows"]
        self.perimeter = perimeter
        self.mechanical = mechanical
        self.inherited = inherited
        self.area, self.points = area, points
        self.samples = []
        self.valid = False
        self.reason = None
        self.offset = None
        self.reference = None
        self.sampling = False
        self.adaptive = recoverable_miss
        self.configure_grid(below)
        return result

    def configure_grid(self, below):
        # A PCB map starts at the reference. Only confirmed contacts may
        # change the absolute travel plane for the next pair of samples.
        self.gap = self.probe_limits["map_clearance_mm" if self.adaptive else "travel_clearance_mm"]
        self.travel_feed = self.probe_limits["map_travel_mm_min" if self.adaptive else "xy_feed_mm_min"]
        self.clearance = self.gap
        self.below = below
        self.feed = self.probe_limits["z_feed_mm_min"]

    def _lift(self):
        if self.adaptive:
            return f"G90G1Z{self.clearance:.4f}F{self.travel_feed:g}"
        return f"G0Z{self.clearance:g}"

    def _write(self, controller, command, state):
        if command == "G0Z1":
            command = self._lift()
        super()._write(controller, command, state)

    def _check_offset(self, controller):
        if self.offset is not None and controller.offset is not None:
            if any(abs(a - b) > 0.002 for a, b in zip(
                self.offset, controller.offset
            )):
                raise RuntimeError("Zero zmieniło się podczas pomiaru.")

    def _next(self, controller):
        if len(self.samples) == len(self.points):
            self.state = "completed"
            self.valid = True
            return
        point = self.points[len(self.samples)]
        position = controller.report["position"]
        length = math.hypot(point["x"] - position[0],
                            point["y"] - position[1])
        xy_feed = self.travel_feed
        self.deadline = time.monotonic() + length / xy_feed * 60 + 10
        self._write(controller,
                    f"G1X{point['x']:.4f}Y{point['y']:.4f}F{xy_feed:g}", "xy_ack")

    def _accept(self, controller, line):
        if line == "ok" and self.state == "xy_ack":
            self.state = "xy_wait"
            self.query_at = 0
            return
        if line == "ok" and self.state == "approach_ack":
            self.state = "approach_wait"
            self.query_at = 0
            return
        special = self.state in (
            "xy_ack", "xy_wait", "retract_wait", "approach_ack", "approach_wait",
        ) or (
            self.sampling and self.state == "contact_wait"
        )
        if not line.startswith("<") or not special:
            super()._accept(controller, line)
            return
        controller._accept_status(line)
        report = controller.report
        if report["state"] not in ("Idle", "Run"):
            raise RuntimeError("Pomiar przerwany: " + report["state"])
        self._check_offset(controller)
        if self.adaptive and self.state in ("xy_ack", "xy_wait") and report["probe_triggered"]:
            raise RuntimeError("Styk sondy podczas przejazdu XY. Sprawdź prześwit nad płytką.")
        if self.state in ("approach_ack", "approach_wait") and report["probe_triggered"]:
            raise RuntimeError("Sonda dotknęła materiału podczas podejścia nad punktem.")
        if report["state"] != "Idle":
            return
        position, machine = report["position"], report.get("MPos")
        if position is None or machine is None:
            return
        if self.state in ("xy_wait", "approach_wait"):
            point = self.points[len(self.samples)]
            expected_z = self.clearance if self.state == "xy_wait" else GRID_APPROACH_MM
            if abs(position[0] - point["x"]) > 0.01 or (
                abs(position[1] - point["y"]) > 0.01
                or abs(position[2] - expected_z) > 0.01
                or report["probe_triggered"]
            ):
                raise RuntimeError("Niepoprawna pozycja lub styk przed próbą.")
            if not self.adaptive and self.state == "xy_wait" and self.clearance > GRID_APPROACH_MM:
                self.deadline = (
                    time.monotonic() + (self.clearance - GRID_APPROACH_MM) / self.feed * 60 + 8
                )
                self._write(controller, f"G1Z{GRID_APPROACH_MM:g}F{self.feed:g}", "approach_ack")
                return
            self.start_machine = machine[:]
            self.contact = None
            self.missed = False
            self.miss_position = None
            self.sampling = True
            # Respect the travel cap even if reported Z differs slightly from
            # the commanded clearance because of step/position rounding.
            if self.adaptive:
                # The reference limit applies only to the initial touch.
                # Search at most 0.4 mm below the previous actual contact,
                # never more than 1.4 mm from the reported start or below -1.
                previous = self.samples[-1]["z"] if self.samples else 0.
                target = probe_target_z(max(-1., previous - self.below,
                                            position[2] - MAX_PROBE_TRAVEL))
            else:
                limit = min(MAX_PROBE_TRAVEL, self.probe_limits["max_descent_mm"])
                target = probe_target_z(max(-self.below, position[2] - limit))
            self.distance = position[2] - target
            self.record_attempt(position, target, self.feed,
                                phase="parking" if point.get("parking") else "grid",
                                point=point["number"], offset=controller.offset)
            self.deadline = (
                time.monotonic() + self.distance / self.feed * 60 + 8
            )
            self._write(controller,
                        f"G90{'G38.3' if self.recoverable_miss else 'G38.2'}Z{target:.4f}F{self.feed:g}", "probing")
        elif self.state == "contact_wait":
            if any(abs(machine[i] - self.start_machine[i]) > 0.01
                   for i in (0, 1)) or not (
                -0.2 <= machine[2] - self.contact[2] <= 0.01
            ):
                raise RuntimeError("Niespójna pozycja po kontakcie.")
            height = self.contact[2] - self.reference
            start = self.attempt["start"][2] if self.adaptive else min(GRID_APPROACH_MM, self.clearance)
            if abs(height) > 1 or height >= start - 0.2:
                raise RuntimeError("Za duża różnica wysokości laminatu.")
            point = self.points[len(self.samples)]
            self.samples.append({**point, "z": height})
            self.deadline = time.monotonic() + 12
            if self.adaptive:
                self.clearance = round(height + self.gap, 4)
            self._write(controller, self._lift(), "retract_ack")
        elif self.state == "retract_wait":
            if abs(position[2] - self.clearance) > 0.01:
                return
            if report["probe_triggered"]:
                raise RuntimeError("Styk pozostał aktywny po odsunięciu.")
            if self.reference is None:
                if controller.offset is None:
                    return
                if abs(controller.offset[2] - self.contact[2]) > 0.002 or any(
                    abs(a - b) > 0.002 for a, b in zip(
                        controller.offset[:2], self.expected_xy_offset
                    )
                ):
                    raise RuntimeError("Nie potwierdzono zera referencyjnego.")
                self.reference = self.contact[2]
                self.offset = controller.offset[:]
                if self.inherited:
                    if (valid_grid(controller) is not self.inherited
                            or not at_reference(position, self.inherited["reference"])):
                        raise RuntimeError("Zmieniła się mapa Z lub pozycja odniesienia.")
                    # The touch already set G54 Z. Samples are deltas from
                    # that same copper spot, so applying a second shift is wrong.
                    self.samples = [dict(p) for p in self.inherited["samples"]]
                    if len(self.samples) != len(self.points):
                        raise RuntimeError("Niepełna mapa Z ze Ścieżek.")
            else:
                if any(abs(machine[i] - self.start_machine[i]) > 0.01
                       for i in (0, 1)):
                    raise RuntimeError("Zmiana X/Y podczas odsuwania.")
            self._next(controller)

# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
