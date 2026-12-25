# ---------------------------------------------------------------------------
# compensation.py
# 2026-10-24
# - Grid and five-point height compensation of validated linear programs.
# ---------------------------------------------------------------------------
"""Build a separate validated execution stream; never mutate an upload."""

import copy
from functools import lru_cache
import math

from monitor.jobs import MAX_PROGRAM_COMMANDS, WORD, parse_program
from monitor.probe_settings import COMPENSATION_DEFAULTS, controlled_travel, isolation_travel, pass_travel


def grid_contains(area, x, y):
    """Include the same rounding allowance for planning and interpolation."""
    return (area["X"][0] - .0001 <= x <= area["X"][1] + .0001
            and area["Y"][0] - .0001 <= y <= area["Y"][1] + .0001)


def height_at(surface, x, y):
    """Interpolate inside the complete rectangle; never extrapolate."""
    if getattr(surface, "kind", None) == "calibration":
        from monitor.calibration import five_height

        return five_height(surface, x, y)
    area = surface.area
    if not grid_contains(area, x, y):
        raise ValueError("Ruch poza zmierzoną mapą; kompensacja zablokowana.")
    u = (x - area["X"][0]) / (area["X"][1] - area["X"][0])
    v = (y - area["Y"][0]) / (area["Y"][1] - area["Y"][0])
    u = min(max(u, 0), 1) * (surface.columns - 1)
    v = min(max(v, 0), 1) * (surface.rows - 1)
    column = min(int(u), surface.columns - 2)
    row = min(int(v), surface.rows - 2)
    a, b = u - column, v - row
    # A separate parking touch precedes the serpentine grid. It contributes
    # to travel clearance, but never changes the lattice or its heights.
    first = 1 if surface.samples[0].get("parking") else 0

    def cell(r, c):
        index = c if r % 2 == 0 else surface.columns - 1 - c
        index = r * surface.columns + index
        if getattr(surface, "perimeter", False):
            if index == 4:
                # Outline cutting stays on the measured boundary. This virtual
                # centre only completes the interpolation lattice, not a probe.
                return sum(surface.samples[first + i]["z"] for i in (1, 3, 4, 6))/4
            if index > 4:
                index -= 1
        return surface.samples[first + index]["z"]
    return ((1 - a) * (1 - b) * cell(row, column)
            + a * (1 - b) * cell(row, column + 1)
            + (1 - a) * b * cell(row + 1, column)
            + a * b * cell(row + 1, column + 1))


def live_offset(replies):
    """Read G54 + G92 + tool offset from a fresh GRBL $# response."""
    coordinates = {}
    tool = None
    for line in replies:
        if line.startswith("[TLO:") and line.endswith("]"):
            tool = float(line[5:-1])
        for name in ("G54", "G92"):
            if line.startswith(f"[{name}:") and line.endswith("]"):
                coordinates[name] = [float(v) for v in line[5:-1].split(",")]
    if tool is None or set(coordinates) != {"G54", "G92"} or any(
        len(values) != 3 for values in coordinates.values()
    ):
        raise ValueError("Nie można potwierdzić aktualnego zera mapy.")
    result = [coordinates["G54"][i] + coordinates["G92"][i]
              + (tool if i == 2 else 0) for i in range(3)]
    if not all(math.isfinite(v) for v in result):
        raise ValueError("Niepoprawne zero mapy.")
    return result


def straight_cut_runs(program):
    """Keep the geometry, feed changes and CAM boundaries of straight XY cuts."""
    boundaries = {mark["index"] for mark in program.get("pass_starts", ())}
    boundaries.add(program.get("v_outline_start"))
    position = {}
    feed = None
    pending = None
    for index, line in enumerate(program["lines"]):
        tokens = WORD.findall(line["code"])
        words = dict(tokens)
        start = position
        position = {**start, **{axis: float(words[axis]) for axis in "XYZ" if axis in words}}
        if "F" in words:
            feed = words["F"]
        if (words.get("G") == "1" and len(words) == len(tokens)
                and not words.keys() - {"G", "F", "X", "Y"}
                and {"X", "Y", "Z"} <= start.keys() and start["Z"] < 0 and feed is not None):
            dx = position["X"] - start["X"]
            dy = position["Y"] - start["Y"]
            if dx or dy:
                if pending and index not in boundaries:
                    old_line, old_feed, vx, vy = pending
                    if (float(feed) == float(old_feed) and vx * dx + vy * dy > 0
                            and abs(vx * dy - vy * dx) < 1e-12):
                        pending = ({**old_line, "code": f"G1X{position['X']:.5f}Y{position['Y']:.5f}F{old_feed}"},
                                   old_feed, vx, vy)
                        continue
                if pending:
                    yield pending[0]
                pending = (line, feed, dx, dy)
                continue
        if pending:
            yield pending[0]
            pending = None
        yield line
    if pending:
        yield pending[0]


def straight_cut_points(surface, start, target, settings=COMPENSATION_DEFAULTS):
    """Limit error against the bilinear Z map, including between grid crossings."""
    depth = target["Z"]
    tolerance = min(settings["z_comp_max_tolerance_mm"], max(
        settings["z_comp_min_tolerance_mm"], abs(depth) * settings["z_comp_tolerance_percent"] / 100))
    minimum = settings["z_comp_min_segment_mm"]
    if minimum:
        minimum = max(minimum, .0001)  # Smallest nonzero XY move at NC precision.

    def point(fraction):
        return tuple(round(start[axis] + (target[axis] - start[axis]) * fraction, 4)
                     for axis in "XY")

    def chord(left, right):
        # Check the chord at the actual NC coordinate precision.
        xy0, xy1 = point(left), point(right)
        z0, z1 = (round(depth + height_at(surface, *xy), 4) for xy in (xy0, xy1))
        breaks = [0.0, 1.0]
        for axis, count, a, b in zip("XY", (surface.columns, surface.rows), xy0, xy1):
            if a == b:
                continue
            low, high = surface.area[axis]
            for index in range(count):
                crossing = (low + (high - low) * index / (count - 1) - a) / (b - a)
                if 0 < crossing < 1:
                    breaks.append(crossing)
        breaks.sort()

        def error(t):
            x, y = (a + (b - a) * t for a, b in zip(xy0, xy1))
            return depth + height_at(surface, x, y) - (z0 + (z1 - z0) * t)

        worst_error, worst_at = 0, .5
        for a, b in zip(breaks, breaks[1:]):
            e0, e1, middle = error(a), error(b), error((a + b) / 2)
            # The map restricted to a line in one cell is quadratic.
            quadratic = 2 * (e0 + e1 - 2 * middle)
            linear = e1 - e0 - quadratic
            peak = -linear / (2 * quadratic) if quadratic else 0
            samples = [(abs(e0), a), (abs(e1), b)]
            if 0 < peak < 1:
                samples.append((abs(e0 + peak * (linear + peak * quadratic)), a + (b - a) * peak))
            worst_error, worst_at = max((worst_error, worst_at), *samples)
        end = {"X": xy1[0], "Y": xy1[1], "Z": z1}
        return end, worst_error, left + (right - left) * worst_at

    @lru_cache(maxsize=512)
    def split(left, right, level=0):
        end, error, peak = chord(left, right)
        if error <= tolerance + 1e-9:
            return (end,)
        if peak == left or peak == right:
            return None  # Splitting cannot change the rounded Z of a fixed endpoint.
        xy0, xy1 = point(left), point(right)
        if level == 20 or xy0 == xy1:
            return None
        midpoint = (left + right) / 2
        candidates = [midpoint]
        if minimum:
            length = math.dist(xy0, xy1)
            parts = math.floor((length + 1e-9) / minimum)
            if parts < 2:
                return None
            margin = (right - left) * minimum / length
            # Try the largest-error location and an even distribution across
            # the number of segments that can still fit.
            candidates.extend((min(right - margin, max(left + margin, peak)),
                               left + (right - left) * (parts // 2) / parts))
        for at in dict.fromkeys(candidates):
            if minimum and min(math.dist(xy0, point(at)), math.dist(point(at), xy1)) + 1e-9 < minimum:
                continue
            first = split(left, at, level + 1)
            if first is not None:
                second = split(at, right, level + 1)
                if second is not None:
                    return first + second
        return None

    points = split(0, 1)
    if points is None:
        if minimum:
            raise ValueError("Nie udało się podzielić ruchu. Zmniejsz minimalną długość odcinka lub zwiększ tolerancję Z w Ustawieniach.")
        raise ValueError("Dokładność współrzędnych NC nie pozwala zachować tolerancji Z.")
    yield from points


def compensate_program(program, surface, approach_mm=None, travel=None, *, preserve_clearance=False):
    """Prepare an execution copy using the measured surface and travel limits."""
    if surface is not None and (
        not surface.valid or len(surface.samples) != len(surface.points)
    ):
        raise ValueError("Brak kompletnej, aktualnej mapy powierzchni.")
    if approach_mm is not None and approach_mm != 0.5:
        raise ValueError("Podejście testu musi wynosić 0,5 mm.")
    lines = []
    sources = []
    position = {"X": None, "Y": None, "Z": None}
    motion = None
    source_feed = None
    restore_feed = False
    rapid_z = None
    clearance = travel["travel_clearance_mm"] if travel is not None else None
    merge_cuts = (surface is not None and getattr(surface, "kind", None) != "calibration"
                  and (program.get("pcb_flow") or {}).get("kind") == "isolation")
    compensation = {**COMPENSATION_DEFAULTS, **(travel or {})}
    # Keep probe, calibration, point-zero drilling and ordinary files independent.
    rapid_feed = changeover = 0
    pass_settings = {}
    generated_rates = set()
    kind = (program.get("pcb_flow") or {}).get("kind")
    mapped_tool = (getattr(surface, "mechanical", False)
                   and kind in ("drilling", "outline")
                   and (travel or {}).get(kind + "_travel"))
    if (merge_cuts or mapped_tool) and travel and not preserve_clearance and approach_mm is None:
        if mapped_tool:
            travel = controlled_travel(mapped_tool)
            if program.get("z_feeds") != [travel["plunge"]]:
                raise ValueError("Posuw Z pliku NC nie odpowiada profilowi narzędzia.")
            clearance = travel["travel_clearance_mm"]
        overrides = travel.get("isolation_passes", []) if merge_cuts else []
        if overrides:
            marks = [m for m in program.get("pass_starts", []) if m["kind"] == "isolation"]
            if [m["number"] for m in marks] != list(range(1, len(overrides) + 1)):
                raise ValueError("Przejazdy nie odpowiadają ustawieniom profilu.")
            station = travel
            for mark, row in zip(marks, overrides):
                source = program["lines"][mark["index"]]["source_line"]
                pass_settings[source] = pass_travel(row) if row is not None else station
            if "v_outline_start" in program:
                pass_settings[program["lines"][program["v_outline_start"]]["source_line"]] = station
            travel = next(iter(pass_settings.values()))
            clearance = travel["travel_clearance_mm"]
        settings = isolation_travel(travel, clearance)
        rapid_feed = settings["isolation_rapid_z"]
        changeover = settings["isolation_approach_mm"]
        if rapid_feed:
            generated_rates.add(rapid_feed)
    raised = 0
    if surface is not None:
        raised = max(0, max(sample["z"] for sample in surface.samples))
        spacing = min(0.5, *(
            (surface.area[axis][1] - surface.area[axis][0]) / (count - 1) / 2
            for axis, count in (("X", surface.columns), ("Y", surface.rows))
        ))
    elif travel is not None:
        # Point-probed drilling uses the recipe's upper surface budget.
        raised = program.get("pcb_flow", {}).get("surfaceSpreadMm", 0)

    def append(code, source):
        lines.append(code)
        sources.append(source)
        if len(lines) > MAX_PROGRAM_COMMANDS:
            raise ValueError(f"Kompensacja przekracza limit {MAX_PROGRAM_COMMANDS} poleceń.")

    input_lines = straight_cut_runs(program) if merge_cuts else program["lines"]
    for original in input_lines:
        if original["source_line"] in pass_settings:
            travel = pass_settings[original["source_line"]]
            clearance = travel["travel_clearance_mm"]
            settings = isolation_travel(travel, clearance)
            rapid_feed = settings["isolation_rapid_z"]
            changeover = settings["isolation_approach_mm"]
            if rapid_feed:
                generated_rates.add(rapid_feed)
        words = WORD.findall(original["code"])
        axes = {letter: float(value) for letter, value in words
                if letter in "XYZ"}
        for letter, value in words:
            if letter == "F":
                source_feed = value
            if letter == "G" and float(value) in (0, 1):
                motion = int(float(value))
            if letter == "G" and float(value) == 80:
                motion = None
        if not axes:
            append(original["code"], original["source_line"])
            continue
        target = {**position, **axes}
        horizontal = "X" in axes or "Y" in axes
        level_above_surface = position["Z"] == target["Z"] and (target["Z"] or 0) > 0
        prefix = "".join(letter + value for letter, value in words
                         if letter not in "XYZF" and not (
                             letter == "G" and float(value) in (0, 1)
                         ))
        explicit_feed = any(letter == "F" for letter, _ in words)
        source = original["source_line"]
        if travel is not None and horizontal and (motion == 0 or (motion == 1 and level_above_surface)):
            if (target["Z"] or 0) <= 0:
                raise ValueError(f"Linia {source}: przed przejazdem XY podnieś Z nad materiał.")
            travel_height = max(clearance, position["Z"], target["Z"]) if preserve_clearance else clearance
            safe_z = travel_height + raised
            if rapid_z != safe_z:
                if pass_settings and rapid_feed and rapid_z is not None:
                    append(f"G1Z{safe_z:.4f}F{rapid_feed}", source)
                else:
                    append(f"G0Z{safe_z:.4f}", source)
            coords = "".join(letter + value for letter, value in words if letter in "XY")
            append(f"{prefix}G1{coords}F{travel['xy_feed_mm_min']:g}", source)
            rapid_z = safe_z
            restore_feed = True
            position = target
            continue
        if motion == 0:
            if target["Z"] is None or (surface is not None and target["Z"] <= 0):
                raise ValueError("G0 pod powierzchnią: brak kompensacji.")
            nominal_z = target["Z"]
            if travel is not None and nominal_z > 0:
                if not preserve_clearance:
                    nominal_z = clearance
                elif position["Z"] is None or nominal_z >= position["Z"]:
                    nominal_z = max(nominal_z, clearance)
            rapid_z = nominal_z + raised
            output = {**axes, "Z": rapid_z}
            code = prefix + "G0" + "".join(
                f"{axis}{value:.4f}" for axis, value in output.items()
            )
            if explicit_feed:
                code += f"F{source_feed}"
            # Keep initial positioning at G0 and use controlled feed only
            # for a vertical retract after a cut, never for a lateral move.
            if (rapid_feed and set(axes) == {"Z"}
                    and position["Z"] is not None and position["Z"] < 0):
                code = f"G1Z{rapid_z:.4f}F{rapid_feed}"
                restore_feed = True
            append(code, source)
        elif motion == 1:
            if any(value is None for value in position.values()):
                raise ValueError("Brak pozycji przed ruchem kompensowanym.")
            if travel is not None and horizontal and rapid_z is not None and position["Z"] > 0:
                # Begin an authored ramp at its original surface-relative height.
                ramp_z = position["Z"]
                if surface is not None:
                    ramp_z += height_at(surface, position["X"], position["Y"])
                if abs(rapid_z - ramp_z) > .00005:
                    append(f"G0Z{ramp_z:.4f}", source)
            at_clearance = rapid_z is not None
            rapid_z = None
            if explicit_feed or restore_feed:
                prefix += f"F{source_feed}"
                restore_feed = False
            if surface is None:
                append(prefix + "G1" + "".join(
                    letter + value for letter, value in words if letter in "XYZ"
                ), source)
                position = target
                continue
            if (changeover and at_clearance and set(axes) == {"Z"}
                    and position["Z"] > 0 > target["Z"]
                    and source_feed and rapid_feed > float(source_feed)):
                # The two consecutive G1 moves let the planner brake to
                # the original plunge feed before reaching the local offset.
                local = height_at(surface, position["X"], position["Y"])
                stop_z = local + changeover
                append(f"G1Z{stop_z:.4f}F{rapid_feed}", source)
                if "F" not in prefix:
                    prefix += f"F{source_feed}"
            if approach_mm is not None and set(axes) == {"Z"} and (
                target["Z"] < 0 and position["Z"] > approach_mm
            ):
                # XY has already reached the contour at the full safe height.
                # Only this vertical rapid uses the LOCAL surface height.
                local = height_at(surface, position["X"], position["Y"])
                append(f"G0Z{local + approach_mm:.4f}",
                       source)
            length = math.hypot(target["X"] - position["X"],
                                target["Y"] - position["Y"])
            if merge_cuts and length and position["Z"] == target["Z"] < 0 and prefix in ("", f"F{source_feed}"):
                for step, point in enumerate(straight_cut_points(surface, position, target, compensation)):
                    append((prefix if step == 0 else "") + "G1" + "".join(
                        f"{axis}{value:.4f}" for axis, value in point.items()), source)
                position = target
                continue
            count = max(1, math.ceil(length / spacing))
            if len(lines) + count > MAX_PROGRAM_COMMANDS:
                raise ValueError(f"Kompensacja przekracza limit {MAX_PROGRAM_COMMANDS} poleceń.")
            for step in range(1, count + 1):
                point = {axis: position[axis] + (target[axis] - position[axis])
                         * step / count for axis in "XYZ"}
                xy = (point["X"], point["Y"])
                point["Z"] += height_at(surface, *(tuple(round(value, 4) for value in xy) if merge_cuts else xy))
                code = (prefix if step == 1 else "") + "G1" + "".join(
                    f"{axis}{value:.4f}" for axis, value in point.items()
                )
                append(code, source)
        else:
            raise ValueError("Nieobsługiwany ruch kompensacji.")
        position = target
    rates = sorted(generated_rates)
    allowed = rates[0] if len(rates) == 1 else rates or None
    result = parse_program(program["name"], "\n".join(lines), generated_z_feed=allowed)
    if allowed:
        result["isolation_rapid_z"] = allowed
    if surface is not None:
        result["compensated"] = True
    # Execution keeps the identity/approval of the validated source job.
    if program.get("pcb_flow") is not None:
        result["pcb_flow"] = copy.deepcopy(program["pcb_flow"])
    if approach_mm is not None:
        result["approach_mm"] = approach_mm
    if "tool_geometry" in program:
        result["tool_geometry"] = program["tool_geometry"].copy()
    result["xy_feed"] = program.get("xy_feed")
    result["cam_profile"] = program.get("cam_profile")
    for line in result["lines"]:
        line["source_line"] = sources[line["source_line"] - 1]
    return result

# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
