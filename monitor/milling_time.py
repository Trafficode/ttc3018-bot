"""Summarize the timing inputs of a generated, absolute linear milling program."""

import math

from monitor.jobs import WORD


def milling_motion(program):
    """Keep the parts that depend on global travel settings separate from cut time."""
    fixed_seconds = 0
    xy_travel = 0
    fixed_rapid_z = 0
    entries = 0
    entry_seconds_per_mm = 0
    first_xy = None
    stops = {mark["index"] for mark in program.get("pass_starts", ()) if mark["stop"]}
    position = {"X": None, "Y": None, "Z": None}
    motion = None
    feed = None
    for index, line in enumerate(program["lines"]):
        if index in stops:
            if first_xy is None:
                first_xy = [0, 0]
            else:
                xy_travel += math.hypot(position["X"], position["Y"])
            position.update(X=0, Y=0)
        words = {letter: float(value) for letter, value in WORD.findall(line["code"])}
        if words.get("G") == 4:
            fixed_seconds += words["P"]
            continue
        if words.get("G") in (0, 1):
            motion = words["G"]
        feed = words.get("F", feed)
        target = {axis: words.get(axis, value) for axis, value in position.items()}
        if first_xy is None and target["X"] is not None and target["Y"] is not None:
            first_xy = [target["X"], target["Y"]]
        delta = {axis: target[axis]-value if value is not None and target[axis] is not None else 0
                 for axis, value in position.items()}
        old_z, new_z = position["Z"], target["Z"]
        if motion == 0:
            xy_travel += math.hypot(delta["X"], delta["Y"])
            if old_z is not None and new_z is not None and old_z < 0 < new_z:
                fixed_rapid_z -= old_z
        elif motion == 1 and any(delta.values()):
            if old_z is not None and new_z is not None and old_z > 0 > new_z:
                # Measured from the nominal PCB surface. Add the station's
                # starting height when presenting the estimate.
                entries += 1
                entry_seconds_per_mm += 60 / feed
                delta["Z"] = -new_z
            fixed_seconds += math.hypot(*delta.values()) * 60 / feed
        position = target
    return {"fixedSeconds": fixed_seconds, "xyTravelMm": xy_travel,
            "fixedRapidZMm": fixed_rapid_z, "entries": entries,
            "entrySecondsPerMm": entry_seconds_per_mm, "firstXY": first_xy,
            "stops": len(stops)}
