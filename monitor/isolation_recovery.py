"""Build restart boundaries for validated, surface-compensated PCB isolation."""

from monitor.jobs import WORD, parse_program


def track_checkpoints(source, execution):
    """Associate each authored retract with its compensated execution line."""
    tracks = []
    start = None
    spindle = None
    for line in source["lines"]:
        code = line["code"]
        if code == "M5":
            spindle = None
        elif code.startswith("M3S"):
            spindle = code
        elif code.startswith("G0X"):
            start = line
        elif code.startswith("G0Z") and start is not None:
            if spindle is None:
                return []
            words = dict(WORD.findall(start["code"]))
            tracks.append({"first": start["source_line"], "last": line["source_line"],
                           "spindle": spindle, "start": [float(words[a]) for a in "XY"]})
            start = None
    by_source = {line["source_line"]: i for i, line in enumerate(execution["lines"])}
    first_by_source = {}
    for i, line in enumerate(execution["lines"]):
        first_by_source.setdefault(line["source_line"], i)
    previous_end = -1
    for track in tracks:
        track["from"] = first_by_source[track["first"]]
        track["to"] = by_source[track["last"]]
        track["park"] = next((i for i in range(previous_end+1, track["from"]+1)
                              if execution["lines"][i].get("park_entry")), None)
        previous_end = track["to"]
        safe = execution["lines"][track["to"]]["code"]
        rates = execution.get("isolation_rapid_z")
        rate = next((v for v in (rates if isinstance(rates, list) else [rates])
                     if v and safe.endswith(f"F{v}")), None)
        if rate and safe.startswith("G1Z") and safe.endswith(f"F{rate}"):
            # A restart must begin with a positive G0 clearance. Keep the
            # actual controlled retract in the preceding track's stream.
            height = float(safe[3:].removesuffix(f"F{rate}"))
            if height <= 0:
                return []
            safe = f"G0Z{height:.4f}"
        if not safe.startswith("G0Z"):
            return []
        track["clearance"] = safe
    return tracks


def checkpoint_execution(execution, tracks, first=0):
    """Wait for the controller's motion queue at retracts before the next tor."""
    lines = execution["lines"]
    prefix = []
    begin = 0
    if first == len(tracks):
        # All retracts were confirmed. Only spindle-off, return and end remain.
        tail = lines[tracks[-1]["to"]+1:]
        if any(not line.get("tool_return_step") and line["code"] not in ("M5", "M2", "M30") for line in tail):
            raise ValueError("Nie można wydzielić zakończenia programu.")
        return {**execution, "lines": [dict(code=code, source_line=tracks[-1]["last"])
                                       for code in ("G21G90G94G54", "M5")] + tail}
    if first:
        track = tracks[first]
        begin = track["from"] if track["park"] is None else track["park"]
        # Absolute modes, vertical clearance and spindle speed of this exact cut.
        codes = ["G21G90G94G54", "M5", track["clearance"]]
        if track["park"] is None and not any(line["code"].startswith("M3S") for line in lines[begin:track["to"]]):
            codes += [track["spindle"], "G4P2"]
        prefix = [{"code": code, "source_line": track["first"]} for code in codes]
        if "pass_motion" not in lines[begin]:
            motion = next((line["pass_motion"] for line in reversed(lines[:begin])
                           if "pass_motion" in line), None)
            if motion:
                prefix.insert(0, {"code": "G4P0.001", "source_line": track["first"],
                                  "pass_motion": motion})
        parse_program(
            execution["name"],
            "\n".join([*codes, *(line["code"] for line in lines[begin:])]),
            generated_z_feed=execution.get("isolation_rapid_z"),
        )
    stream = prefix
    checkpoints = {track["to"]: index+1 for index, track in enumerate(tracks)}
    for index in range(begin, len(lines)):
        stream.append(lines[index])
        if index in checkpoints:
            stream.append({"code": "G4P0.001", "source_line": lines[index]["source_line"],
                           "checkpoint": checkpoints[index]})
    return {**execution, "lines": stream}
