"""Summarize the timing inputs of a generated, absolute linear milling program."""

import math

from monitor.jobs import WORD


def sd_timing(program, start_z, motion, info):
    """Estimate motion on a compiled SD file. Read progress is only a hint."""
    rapid = 300
    z_limit = math.inf
    for row in info or ():
        if row.startswith("$112="):
            try:
                configured = float(row[5:])
            except ValueError:
                continue
            if math.isfinite(configured) and configured > 0:
                rapid = z_limit = configured
    acceleration = motion.get("acceleration")
    position = (0, 0, start_z)
    feed = mode = None
    total = sum(len(line["code"]) + 1 for line in program["lines"])
    # Native SD reports the read offset. A long cut and a short arc segment
    # can occupy the same number of bytes, so weight them by motion time.
    elapsed = offset = 0
    samples = [0]
    for line in program["lines"]:
        code = line["code"]
        words = {letter: float(value) for letter, value in WORD.findall(code)}
        if words.get("G") == 4:
            elapsed += words["P"]
        else:
            if words.get("G") in (0, 1):
                mode = words["G"]
            feed = words.get("F", feed)
            target = tuple(words.get(axis, current) for axis, current in zip("XYZ", position))
            distance = math.dist(position, target)
            if distance:
                speed = (rapid if mode == 0 else feed) / 60
                if "Z" in words and "X" not in words and "Y" not in words:
                    speed = min(speed, z_limit / 60)
                seconds = distance / speed
                # Retracts and level transfers start and end at a change of
                # axis. Do not model each short compensated cut as a stop.
                if acceleration and (mode == 0 or "Z" not in words):
                    ramp = speed / acceleration
                    seconds = (seconds + ramp if seconds >= ramp
                               else 2 * math.sqrt(distance / acceleration))
                elapsed += seconds
            position = target
        offset += len(code) + 1
        while len(samples) * total <= offset * 1000:
            samples.append(round(elapsed, 2))
    return samples


def profile_motion(program, profile):
    """Keep the original aggregate and separate mapped travel for each V pass."""
    result = milling_motion(program)
    rows = profile.get("cut_passes") or []
    if not any(row.get("travel") for row in rows):
        return result
    marks = [m for m in program.get("pass_starts", []) if m["kind"] == "isolation"]
    if len(marks) != len(rows):
        raise ValueError("Brak granic przejazdów profilu.")
    starts = [0] + [m["index"] for m in marks[1:]]
    overrides = [row.get("travel") for row in rows]
    if "v_outline_start" in program:
        starts.append(program["v_outline_start"])
        overrides.append(None)
    lines = program["lines"]
    sections = []
    for i, (start, end) in enumerate(zip(starts, starts[1:] + [len(lines)])):
        # A detached pass needs the preceding retract to identify its first plunge.
        segment = lines[max(0, start - 1):end]
        stops = [m for m in program["pass_starts"] if start <= m["index"] < end and m["stop"]]
        part = milling_motion({"lines": segment, "pass_starts": [
            {**mark, "index": mark["index"] - max(0, start - 1)} for mark in stops
        ]})
        xy = {}
        for line in reversed(segment):
            for axis, value in WORD.findall(line["code"]):
                if axis in "XY":
                    xy.setdefault(axis, float(value))
            if len(xy) == 2:
                break
        sections.append({"motion": part, "travel": overrides[i], "lastXY": [xy["X"], xy["Y"]]})
    return {**result, "sections": sections}


def milling_motion(program, *, cut_by_feed=None):
    """Keep the parts that depend on global travel settings separate from cut time."""
    fixed_seconds = 0
    cutting_xy = 0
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
            if old_z is not None and old_z < 0:
                length = math.hypot(delta["X"], delta["Y"])
                cutting_xy += length
                if cut_by_feed is not None and length:
                    cut_by_feed[feed] = cut_by_feed.get(feed, 0) + length
            if old_z is not None and new_z is not None and old_z > 0 > new_z:
                # Measured from the nominal PCB surface. Add the station's
                # starting height when presenting the estimate.
                entries += 1
                entry_seconds_per_mm += 60 / feed
                delta["Z"] = -new_z
            fixed_seconds += math.hypot(*delta.values()) * 60 / feed
        position = target
    return {"fixedSeconds": fixed_seconds, "xyTravelMm": xy_travel,
            "cuttingMm": round(cutting_xy, 4),
            "fixedRapidZMm": fixed_rapid_z, "entries": entries,
            "entrySecondsPerMm": entry_seconds_per_mm, "firstXY": first_xy,
            "stops": len(stops)}
