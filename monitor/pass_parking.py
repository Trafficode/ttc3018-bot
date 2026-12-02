"""Prepare pass boundaries on the compensated stream."""

from monitor.compensation import height_at


def parking(surface, travel, origin):
    if surface is None or not surface.valid or surface.offset is None:
        raise ValueError("Zatrzymania między przejazdami wymagają aktualnej mapy Z.")
    x, y = origin
    try:
        height = height_at(surface, x, y)
    except ValueError as error:
        reference = surface.reference_xy
        if reference is None or any(abs(a-b) > .002 for a, b in zip(origin, reference)):
            raise ValueError("Brak wysokości Z w punkcie X/Y=0. Rozpocznij pomiar na miedzi w zerze projektu.") from error
        height = 0
    parked_z = round(height+2, 4)
    travel_z = travel["travel_clearance_mm"] + max(0, max(row["z"] for row in surface.samples))
    safe_z = max(travel_z, parked_z)
    if safe_z > 20 or parked_z <= 0:
        raise ValueError("Nie można bezpiecznie przygotować zatrzymań w planie.")
    return parked_z, travel_z, safe_z


def prepare_passes(source, execution, surface, travel, origin, profile=None):
    """Use validated profile values at pass boundaries, never NC setting writes."""
    marks = list(source.get("pass_starts", []))
    stops = {mark["index"]: mark for mark in marks if mark["stop"]}
    motion = {}
    previous = {}
    if profile:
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
    if boundaries or len(lines) > 20000:
        raise ValueError("Nie można bezpiecznie przygotować granic przejazdów.")
    return {**execution, "lines": lines}
