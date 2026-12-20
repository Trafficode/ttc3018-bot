"""Prepare pass boundaries on the compensated stream."""

import math

from monitor.compensation import grid_contains, height_at
from monitor.jobs import MAX_PROGRAM_COMMANDS

TOOL_CHANGE_LIFT_MM = 15
TOOL_CHANGE_DROP_MM = 10


def tool_change_height(parked_z):
    height = round(parked_z + TOOL_CHANGE_LIFT_MM, 4)
    if not 0 < height <= 20:
        raise ValueError("Pozycja wymiany narzędzia przekracza zakres Z programu.")
    return height


def remember_tool_change(datum, cycle_id, target):
    if datum and datum["id"] == target["datumId"]:
        datum["toolChange"] = {
            "id": cycle_id, "position": target["position"][:],
            "offset": target["offset"][:], "dropMm": TOOL_CHANGE_DROP_MM,
        }


def at_reference(reference, origin):
    return (reference is not None and len(reference) == 2
            and all(abs(a - b) <= .002 for a, b in zip(origin, reference)))


def needs_parking_touch(area, reference):
    return not grid_contains(area, 0, 0) and not at_reference(reference, (0, 0))


def parking(surface, travel, origin):
    if surface is None or not surface.valid or surface.offset is None:
        raise ValueError("Zatrzymania między przejazdami wymagają aktualnej mapy Z.")
    x, y = origin
    try:
        height = height_at(surface, x, y)
    except ValueError as error:
        touch = surface.samples[0] if surface.samples else {}
        if at_reference(surface.reference_xy, origin):
            height = 0
        elif (x == y == 0 and touch.get("parking") is True
              and touch.get("x") == touch.get("y") == 0 and math.isfinite(touch.get("z", math.nan))):
            height = touch["z"]
        else:
            raise ValueError("Brak pomiaru Z w punkcie parkowania. Sprawdź miedź i powtórz pomiar etapu.") from error
    parked_z = round(height+2, 4)
    travel_z = travel["travel_clearance_mm"] + max(0, max(row["z"] for row in surface.samples))
    safe_z = max(travel_z, parked_z)
    if safe_z > 20 or parked_z <= 0:
        raise ValueError("Nie można bezpiecznie przygotować zatrzymań w planie.")
    return parked_z, travel_z, safe_z


def append_tool_return(execution, surface, travel, datum):
    """Keep the lift and return under the stage's existing sender."""
    origin = datum.get("referenceXY") or surface.reference_xy
    if not origin or len(origin) != 2 or any(
        not math.isfinite(value) or abs(value) > limit
        for value, limit in zip(origin, (300, 180))
    ):
        raise ValueError("Punkt wymiany narzędzia jest poza zakresem X/Y.")
    parked_z, _, z = parking(surface, travel, origin)
    exchange_z = tool_change_height(parked_z)
    lines = execution["lines"][:]
    if lines[-1]["code"] not in ("M2", "M30") or lines[-2]["code"] != "M5":
        raise ValueError("Powrót wymaga potwierdzonego końca programu PCB.")
    if len(lines) + 3 > MAX_PROGRAM_COMMANDS:
        raise ValueError(f"Program z powrotem przekracza limit {MAX_PROGRAM_COMMANDS} poleceń.")
    x, y = (round(value, 4) for value in origin)
    z = round(z, 4)
    end = lines.pop()
    lines.extend([
        {"code": f"G0Z{z:.4f}", "source_line": end["source_line"],
         "tool_return_step": "lift"},
        {"code": f"G1X{x:.4f}Y{y:.4f}F{travel['xy_feed_mm_min']:g}",
         "source_line": end["source_line"], "tool_return_step": "travel"},
        {"code": f"G0Z{exchange_z:.4f}", "source_line": end["source_line"],
         "tool_return_step": "raise"},
        end,
    ])
    return {**execution, "lines": lines, "tool_return": {
        "position": [x, y, exchange_z], "travelZ": z, "datumId": datum["id"],
        "offset": surface.offset[:],
    }}


def prepare_passes(source, execution, surface, travel, origin, profile=None):
    """Use validated profile values at pass boundaries, never NC setting writes."""
    marks = list(source.get("pass_starts", []))
    stops = {mark["index"]: mark for mark in marks if mark["stop"]}
    motion = {}
    previous = {}
    if profile and "motion" in profile:
        if profile["motion"]:
            motion[0] = profile["motion"]
    elif profile:
        schedules = {"isolation": profile.get("cut_passes") or [],
                     "outline": profile.get("outline_passes") or []}
        if "v_outline_start" in source and not schedules["outline"]:
            marks.append({"index": source["v_outline_start"], "kind": "outline", "number": 1})
        for mark in sorted(marks, key=lambda mark: mark["index"]):
            rows = schedules[mark["kind"]]
            ordinal = mark["number"] - 1
            row = rows[ordinal] if ordinal < len(rows) else {}
            settings = {key: row[key] for key in ("acceleration", "junction_deviation") if key in row}
            if settings != previous:
                motion[mark["index"]] = settings
                previous = settings
    if not stops and not motion:
        return execution
    boundaries = {source["lines"][index]["source_line"]: index for index in stops.keys() | motion.keys()}
    if stops:
        x, y = origin
        parked_z, travel_z, safe_z = parking(surface, travel, origin)
    lines = []
    for line in execution["lines"]:
        source_line = line["source_line"]
        boundary = boundaries.pop(source_line, None)
        mark = stops.get(boundary)
        if mark:
            commands = [f"G0Z{safe_z:.4f}", "M5",
                        f"G1X{x:.4f}Y{y:.4f}F{travel['xy_feed_mm_min']:g}",
                        f"G0Z{parked_z:.4f}", "G4P0.001"]
            added = [{"code": command, "source_line": source_line} for command in commands]
            added[0]["park_entry"] = True
            added[4]["park_pass"] = {"kind": mark["kind"], "number": mark["number"],
                                     "position": [x, y, parked_z], "offset": surface.offset[:]}
            lines.extend(added)
        if boundary in motion:
            lines.append({"code": "G4P0.001", "source_line": source_line, "pass_motion": motion[boundary]})
        if mark:
            lines.append({"code": f"G0Z{travel_z:.4f}", "source_line": source_line})
        lines.append(line)
    if boundaries:
        raise ValueError("Nie można bezpiecznie przygotować granic przejazdów.")
    if len(lines) > MAX_PROGRAM_COMMANDS:
        raise ValueError(f"Program z postojami przekracza limit {MAX_PROGRAM_COMMANDS} poleceń.")
    return {**execution, "lines": lines}
