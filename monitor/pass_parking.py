"""Insert operator stops over the verified work origin after Z compensation."""

from monitor.compensation import height_at


def park_passes(source, execution, surface, travel, origin):
    stops = [mark for mark in source.get("pass_starts", []) if mark["stop"]]
    if not stops:
        return execution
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
    stops_by_source = {source["lines"][mark["index"]]["source_line"]: mark for mark in stops}
    lines = []
    for line in execution["lines"]:
        source_line = line["source_line"]
        mark = stops_by_source.pop(source_line, None)
        if mark:
            commands = [f"G0Z{safe_z:.4f}", "M5",
                        f"G1X{x:.4f}Y{y:.4f}F{travel['xy_feed_mm_min']:g}",
                        f"G0Z{parked_z:.4f}", "G4P0.001", f"G0Z{travel_z:.4f}"]
            added = [{"code": command, "source_line": source_line} for command in commands]
            added[0]["park_entry"] = True
            added[4]["park_pass"] = {"kind": mark["kind"], "number": mark["number"],
                                     "position": [x, y, parked_z], "offset": surface.offset[:]}
            lines.extend(added)
        lines.append(line)
    if stops_by_source or len(lines) > 20000 or safe_z > 20 or parked_z <= 0:
        raise ValueError("Nie można bezpiecznie przygotować zatrzymań w planie.")
    return {**execution, "lines": lines}
