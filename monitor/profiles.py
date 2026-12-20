# ---------------------------------------------------------------------------
# profiles.py
# 2026-10-24
# - Persistent measured tool profiles, explicit selection and CAM contracts.
# ---------------------------------------------------------------------------
"""Tool-width calibration affects generated paths, never machine axis scales."""

import copy
import hashlib
import json
import math
import secrets
from datetime import datetime, timezone

from monitor.corner_feed import DEFAULT_CORNER_DISTANCE
from monitor.jobs import WORD, parse_program


CONDITIONS = ("tip", "angle", "feed", "plunge", "power")
OPTIONAL_FEEDS = ("corner_feed", "outline_feed")
OUTLINE_SETTINGS = ("outline_power", "outline_depth")
MOTION_KEYS = ("acceleration", "junction_deviation")
CONDITION_LIMITS = {"tip": (.01, .5), "angle": (10, 90), "feed": (1, 300),
                    "plunge": (1, 100), "power": (1, 1000)}
GROOVE_AGREEMENT_MM = .02
PROFILE_STRIP_WIDTHS = (.3, .5)
PROFILE_TEST_OVERLAPS = (25, 50, 75)
DEFAULT = {"id": "default", "name": "Domyślny", "model": None,
           "fingerprint": "default", "depth": .05,
           "conditions": {"tip": .1, "angle": 30, "feed": 100,
                          "plunge": 20, "power": 300}}


def finite(value):
    """Accept real JSON numbers only."""
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def strip_diameter(row):
    measured = row.get("measured_width")
    used = row.get("geometry", {}).get("diameter_mm")
    width = row.get("width")
    if not all(finite(value) for value in (measured, used, width)):
        raise ValueError("Brak poprawnego pomiaru lub geometrii próby.")
    diameter = used + width - measured
    if not .01 <= measured <= 3 or not 0 < diameter < 2:
        raise ValueError(
            f"Wyliczony rowek {diameter:.4f} mm jest niepoprawny. "
            "Sprawdź nominalny i zmierzony pasek oraz rowek użyty w programie."
        )
    return diameter


def measured_groove_diameter(measurement, geometry):
    if not isinstance(measurement, dict):
        raise ValueError("Brak pomiaru rowka.")
    total, step = measurement.get("total_mm"), measurement.get("step_mm")
    if not finite(total) or not .01 <= total <= 3 or not finite(step) or (
        step < 0 or step != geometry.get("step_mm")
    ):
        raise ValueError("Pomiar rowka nie odpowiada geometrii próby.")
    diameter = total - step
    if not step + 1e-9 < diameter < 2:
        raise ValueError("Rowek jest poza zakresem lub przejazdy nie zachodzą na siebie.")
    return diameter


def fit_profile(rows):
    """Fit the effective diameter using the selected measurement for each trial.

    Using the diameter actually used to generate each trial avoids applying
    an existing correction twice. One observation offsets the nominal V model;
    multiple observations fit D(h) = a + b*h with least squares.
    """
    if not 1 <= len(rows) <= 8:
        raise ValueError("Podaj od 1 do 8 pomiarów.")
    conditions = {key: rows[0][key] for key in CONDITIONS}
    points = []
    for row in rows:
        if any(row[key] != conditions[key] for key in CONDITIONS):
            raise ValueError("Próby muszą mieć ten sam frez, posuwy i S.")
        depth = row.get("depth")
        method = row.get("calibration_method")
        if method == "groove":
            diameter = measured_groove_diameter(row.get("groove_measurement"), row["geometry"])
        elif method in (None, "strip"):
            diameter = strip_diameter(row)
        else:
            raise ValueError("Nieznana metoda kalibracji.")
        if not finite(depth) or not 0.01 <= depth <= 0.3:
            raise ValueError("Niepoprawne zagłębienie próby.")
        points.append((depth, diameter))
    depths = [point[0] for point in points]
    if len(points) == 1:
        angle = conditions["angle"]
        tip = conditions["tip"]
        if not finite(angle) or not 10 <= angle <= 90 or (
            not finite(tip) or not .01 <= tip <= .5
        ):
            raise ValueError("Niepoprawna geometria frezu.")
        slope = 2 * math.tan(math.radians(angle / 2))
        depth, diameter = points[0]
        intercept = diameter - slope * depth
        return {"conditions": conditions, "model": {
            "kind": "single_offset", "intercept_mm": intercept,
            "slope": slope, "offset_mm": intercept - tip,
            "reference_depth": depth, "min_depth": .01,
            "max_depth": .3, "rmse_mm": None,
        }}
    if max(depths) - min(depths) < 0.01 - 1e-9:
        raise ValueError("Potrzebne dwa zagłębienia różniące się ≥0,01 mm.")
    mean_x = sum(depths) / len(points)
    mean_y = sum(point[1] for point in points) / len(points)
    slope = sum((x - mean_x) * (y - mean_y) for x, y in points)
    slope /= sum((x - mean_x) ** 2 for x, y in points)
    intercept = mean_y - slope * mean_x
    if slope <= 0:
        raise ValueError("Rowek nie rośnie z głębokością; powtórz pomiary.")
    residual = math.sqrt(sum((y - intercept - slope * x) ** 2
                             for x, y in points) / len(points))
    return {"conditions": conditions,
            "model": {"intercept_mm": intercept, "slope": slope,
                      "min_depth": min(depths), "max_depth": max(depths),
                      "rmse_mm": residual}}


def fingerprint(profile):
    """Stable identity of immutable exported calibration data."""
    data = {key: value for key, value in profile.items()
            if key != "fingerprint"}
    return hashlib.sha256(json.dumps(
        data, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()).hexdigest()


def groove_evidence(profile):
    """Bind the operator's measurement to all calibration inputs, not a name."""
    return {"depth": profile["depth"], "conditions": profile["conditions"],
            **({"cut_passes": profile["cut_passes"]} if "cut_passes" in profile else {}),
            **({"motion": profile["motion"]} if "motion" in profile else {}),
            "samples": [{**({"groove_measurement": row["groove_measurement"]}
                            if "groove_measurement" in row else {}),
                         **({"calibration_method": row["calibration_method"]}
                            if "calibration_method" in row else {}),
                         "depth": row["depth"],
                         **({"width": row["width"]} if "width" in row else {}),
                         **({"measured_width": row["measured_width"]}
                            if "measured_width" in row else {}),
                         **({"strip_orientation": row["strip_orientation"]}
                            if "strip_orientation" in row else {}),
                         **({"corner_feed_mm_min": row["geometry"]["corner_feed_mm_min"]}
                            if "corner_feed_mm_min" in row["geometry"] else {}),
                         **({"corner_distance_mm": row["geometry"]["corner_distance_mm"]}
                            if "corner_distance_mm" in row["geometry"] else {}),
                         **({"depth_passes": row["geometry"]["depth_passes"]}
                            if "depth_passes" in row["geometry"] else {}),
                         **({"manual_geometry": {
                             key: row["geometry"][key] for key in (
                                 "passes", "overlap_percent", "step_mm",
                                 "outline_feed_mm_min"
                             ) if key in row["geometry"]
                         }} if row.get("mode") == "manual_calibration" else {}),
                         "used_diameter": row["geometry"]["diameter_mm"]}
                        for row in profile["observations"]]}


def groove_width(profile):
    return profile["model"]["intercept_mm"] + (
        profile["model"]["slope"] * profile["depth"])


def validate_groove_confirmation(profile, confirmation):
    """A checkbox attests an exact width; it must never alter the tool model."""
    if any(row.get("calibration_method") == "strip" for row in profile["observations"]):
        raise ValueError("Pomiar paska nie potwierdza pomiaru rowka.")
    if not isinstance(confirmation, dict) or confirmation.get(
        "evidence") != groove_evidence(profile) or not finite(
            confirmation.get("diameter_mm")) or not math.isclose(
                confirmation["diameter_mm"], groove_width(profile),
                rel_tol=0, abs_tol=1e-8):
        raise ValueError("Dane kalibracji zmieniły się. Ponownie zmierz "
                         "rowek i potwierdź aktualny wynik.")


def validate_depth(depth, model):
    """A profile pins one cut depth; older exports remain immutable."""
    if not finite(depth) or not .01 <= depth <= .3 or not (
        model["min_depth"] - 1e-9 <= depth <= model["max_depth"] + 1e-9
    ) or model["intercept_mm"] + model["slope"] * depth <= 0:
        raise ValueError("Głębokość profilu poza zakresem modelu: "
                         "wpisz poprawną wartość 0,01–0,3 mm.")


def calibration_applies(profile, depth):
    model = profile.get("model")
    rows = profile.get("observations", [])
    if not model or (rows and any(profile["conditions"][key] != rows[0][key]
                                  for key in ("tip", "angle"))):
        return False
    try:
        validate_depth(depth, model)
    except ValueError:
        return False
    return True


def v_outline_parameters(profile):
    conditions = profile["conditions"]
    return (profile.get("outline_depth") or profile["depth"],
            profile.get("outline_feed") or conditions["feed"],
            profile.get("outline_power") or conditions["power"])


def validate_corner_feed(value, straight_feed):
    if value is not None and (not finite(value) or not 1 <= value <= straight_feed):
        raise ValueError("Posuw na zakrętach: od 1 mm/min do posuwu XY.")


def validate_outline_feed(value):
    if value is not None and (not finite(value) or not 1 <= value <= 300):
        raise ValueError("Posuw obrysu: od 1 do 300 mm/min.")


def validate_depth_passes(value):
    if type(value) is not int or value not in (1, 2, 3, 4):
        raise ValueError("Wybierz od 1 do 4 przejść w głąb.")
    return value


def depth_levels(depth, passes=1):
    """Divide the final depth into equal steps at NC coordinate precision."""
    count = validate_depth_passes(passes)
    return [round(depth * index / count, 5) for index in range(1, count + 1)]


def cut_schedule(profile):
    conditions = profile["conditions"]
    rows = profile.get("cut_passes")
    if rows is None:
        rows = [{"depth": depth, "feed": conditions["feed"], "power": conditions["power"]}
                for depth in depth_levels(profile["depth"], profile.get("depth_passes", 1))]
    schedule = []
    for row in rows:
        limit = row.get("corner_feed", profile.get("corner_feed"))
        schedule.append({
            **row,
            **({"corner_feed": min(limit, row["feed"]),
                "corner_distance_mm": row.get("corner_distance_mm", profile.get(
                    "corner_distance_mm", DEFAULT_CORNER_DISTANCE))}
               if limit is not None else {}),
        })
    return schedule


def v_outline_schedule(profile, *, test=False):
    if profile.get("outline_passes"):
        return profile["outline_passes"]
    if not test and profile.get("outline_feed") is None:
        return []
    depth, feed, power = v_outline_parameters(profile)
    return [{"depth": depth, "feed": feed, "power": power}]


def validate_motion(settings):
    acceleration = settings.get("acceleration")
    if acceleration is not None and (type(acceleration) is not int or not 1 <= acceleration <= 10):
        raise ValueError("Przyspieszanie i hamowanie: wybierz 1–10 mm/s².")
    junction = settings.get("junction_deviation")
    if junction is not None and (
        not finite(junction) or junction not in (step / 1000 for step in range(1, 11))
    ):
        raise ValueError("Przejazd przez narożniki: wybierz 0,001–0,010 mm co 0,001 mm.")
    return {key: settings[key] for key in MOTION_KEYS if settings.get(key) is not None}


def shared_motion(profile):
    if "motion" in profile:
        return profile["motion"]
    cuts = profile.get("cut_passes") or [{}]
    legacy = [*cuts, *v_outline_schedule(profile)]
    values = {tuple(row.get(key) for key in MOTION_KEYS) for row in legacy}
    if len(values) != 1:
        raise ValueError("Profil ma różne nastawy dynamiki. Ustaw wspólne wartości w Profilach przed startem SD.")
    return {key: value for key, value in zip(MOTION_KEYS, values.pop()) if value is not None}


def validate_schedule(rows, *, optional=False):
    if not isinstance(rows, list) or len(rows) not in (range(5) if optional else range(1, 5)):
        raise ValueError("Lista przejazdów wymaga od 1 do 4 pozycji.")
    result = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Niepoprawny przejazd frezowania.")
        stop = row.get("stop_before", False)
        if type(stop) is not bool:
            raise ValueError("Niepoprawne ustawienie zatrzymania przed przejazdem.")
        motion = validate_motion(row)
        feed = number_in_range(row.get("feed"), "Posuw XY", 1, 300)
        corners = {}
        if not optional:
            if "corner_feed" in row:
                limit = row["corner_feed"]
                validate_corner_feed(limit, feed)
                corners["corner_feed"] = None if limit is None else float(limit)
            if "corner_distance_mm" in row:
                corners["corner_distance_mm"] = number_in_range(
                    row["corner_distance_mm"], "Odległość przed zakrętem lub łukiem", .05, 5)
        result.append({
            "depth": round(number_in_range(row.get("depth"), "Głębokość przejazdu", .001, .3), 5),
            "feed": feed,
            "power": number_in_range(row.get("power"), "Obroty wrzeciona", 1, 1000),
            **({"stop_before": True} if stop else {}),
            **motion,
            **corners,
        })
    if result and (result[-1]["depth"] < .01 or any(
        a["depth"] > b["depth"] for a, b in zip(result, result[1:])
    )):
        raise ValueError("Głębokości nie mogą maleć. Końcowa głębokość to co najmniej 0,01 mm.")
    return result


def profile_settings(payload):
    name = payload.get("name")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 40:
        raise ValueError("Nazwa profilu: 1–40 znaków.")
    if any(ord(char) < 32 for char in name):
        raise ValueError("Niepoprawna nazwa profilu.")
    schedule = validate_schedule(payload["cut_passes"]) if payload.get("cut_passes") is not None else None
    outline = validate_schedule(payload["outline_passes"], optional=True) if "outline_passes" in payload else None
    motion = None
    if "motion" in payload:
        motion = payload["motion"]
        if not isinstance(motion, dict) or motion.keys() - set(MOTION_KEYS):
            raise ValueError("Niepoprawne wspólne ustawienia dynamiki.")
        motion = validate_motion(motion)
        for rows in (schedule, outline):
            for row in rows or ():
                for key in MOTION_KEYS:
                    row.pop(key, None)
    if schedule:
        payload = {**payload, **{key: schedule[-1][key] for key in ("depth", "feed", "power")},
                   "depth_passes": len(schedule)}
    if outline is not None:
        payload = {**payload, **{f"outline_{key}": outline[-1][key] if outline else None
                                  for key in ("depth", "feed", "power")}}
    depth = payload.get("depth")
    if not finite(depth) or not .01 <= depth <= .3:
        raise ValueError("Zagłębienie: zakres 0,01–0,3 mm.")
    conditions = cutting_conditions(payload)
    corner_feed = payload.get("corner_feed")
    validate_corner_feed(corner_feed, conditions["feed"])
    outline_feed = payload.get("outline_feed")
    validate_outline_feed(outline_feed)
    depth_passes = validate_depth_passes(payload.get("depth_passes", 1))
    result = {"name": name.strip(), "depth": float(depth), "conditions": conditions}
    if motion is not None:
        result["motion"] = motion
    if corner_feed is not None:
        result["corner_feed"] = float(corner_feed)
    if payload.get("corner_distance_mm") is not None:
        result["corner_distance_mm"] = number_in_range(
            payload["corner_distance_mm"], "Odległość przed zakrętem", .05, 5)
    if outline_feed is not None:
        result["outline_feed"] = float(outline_feed)
    for key, low, high in (("outline_depth", .01, .3), ("outline_power", 1, 1000),
                           ("cleanup_feed", 1, 300)):
        value = payload.get(key)
        if value is not None:
            result[key] = number_in_range(value, key, low, high)
    if depth_passes > 1:
        result["depth_passes"] = depth_passes
    if schedule:
        result["cut_passes"] = schedule
    if outline is not None:
        result["outline_passes"] = outline
    return result


def cutting_conditions(payload):
    conditions = {}
    for key, (low, high) in CONDITION_LIMITS.items():
        value = payload.get(key)
        conditions[key] = number_in_range(value, key, low, high)
    return conditions


def number_in_range(value, key, low, high):
    if not finite(value) or not low <= value <= high:
        raise ValueError(f"{key}: wpisz wartość {low}–{high}.")
    return float(value)


def manual_observations(payload, samples):
    """Accept explicit measurements without requiring recorded trial output.

    The supplied CAM diameter is evidence, not a hidden correction. If absent,
    use the nominal V-tool formula, suitable for trials made with Default.
    """
    conditions = cutting_conditions(payload)
    rows = []
    for index, sample in enumerate(samples, 1):
        if not isinstance(sample, dict):
            raise ValueError("Niepoprawny pomiar ręczny.")
        depth = sample.get("depth")
        width = sample.get("width")
        if not finite(depth) or not .01 <= depth <= .3 or (
            not finite(width) or not .2 <= width <= 2
        ):
            raise ValueError(f"Pomiar {index}: zagłębienie 0,01–0,3 mm; "
                             "nominalny pasek 0,2–2 mm.")
        used = sample.get("used_diameter")
        if used is None:
            used = conditions["tip"] + 2 * depth * math.tan(
                math.radians(conditions["angle"] / 2)
            )
        if not finite(used) or not .001 <= used < 2:
            raise ValueError(f"Pomiar {index}: niepoprawny rowek w programie.")
        rows.append({**conditions, "depth": float(depth), "width": float(width),
                     "measured_width": sample.get("measured_width"),
                     "geometry": {"diameter_mm": float(used)},
                     "source": "manual"})
    return rows


def check_cam_program(active, program, payload, *, kind="isolation"):
    """Check declared CAM provenance and observable cutting parameters.

    A marker is an operator declaration; geometry cannot prove which tool
    diameter CAM used. It never causes post-hoc XY transformations.
    """
    if active.get("draft"):
        raise ValueError("Szkic profilu służy tylko do testu; wybierz profil CAM.")
    marker = program.get("cam_profile")
    if active["id"] == "default" and marker is None:
        return
    if marker != {"id": active["id"],
                  "fingerprint": active["fingerprint"]}:
        raise ValueError("Profil pliku NC nie odpowiada aktywnemu "
                         "profilowi. Oblicz CAM ponownie w kolekcji RPi.")
    if payload.get("service_depth") is True or "xy_feed" in payload:
        raise ValueError("Profil kalibracji wymaga głębokości i "
                         "posuwów z CAM; wyłącz nadpisywanie.")
    if "depth" in active and not calibration_applies(active, active["depth"]):
        raise ValueError("Zapisana kalibracja nie obejmuje bieżącego frezu lub głębokości.")
    if "v_outline_start" in program:
        if active.get("outline_feed") is None:
            raise ValueError("Profil ma wyłączony obrys frezem V.")
        split = program["v_outline_start"]
        lines = program["lines"]
        header = f"; BARK_BEETLE_PROFILE {active['id']} {active['fingerprint']}\n"
        markers = {mark["index"]: mark for mark in program.get("pass_starts", [])}

        def section(start, end):
            commands = []
            for index in range(start, end):
                if index in markers:
                    mark = markers[index]
                    commands.append(f"; BARK_BEETLE_PASS {mark['kind']} {mark['number']} {int(mark['stop'])}")
                commands.append(lines[index]["code"])
            return parse_program(program["name"], header + "\n".join(commands))

        strips = section(0, split)
        edge = section(split, len(lines))
        outline = v_outline_schedule(active)
        final = outline[-1]
        if sum(row["code"].startswith("G1Z") for row in edge["lines"]) != len(outline):
            raise ValueError("Liczba zejść obrysu frezem V nie odpowiada profilowi.")
        strip_profile = {key: value for key, value in active.items() if key != "outline_feed"}
        edge_profile = {key: value for key, value in strip_profile.items() if key != "cut_passes"}
        edge_profile.update({"depth": final["depth"], "depth_passes": len(outline),
                        "conditions": {**active["conditions"], "feed": final["feed"], "power": final["power"]}}
        )
        if active.get("outline_passes"):
            edge_profile["cut_passes"] = outline
        check_cam_program(strip_profile, strips, {})
        check_cam_program(edge_profile, edge, {}, kind="outline")
        return
    depth = -program["bounds_mm"]["Z"][0]
    model = active["model"]
    conditions = active["conditions"]
    schedule = cut_schedule(active) if "depth" in active else []
    levels = [row["depth"] for row in schedule]
    explicit = "cut_passes" in active
    check_paths = explicit or len(schedule) > 1
    marks = program.get("pass_starts", [])
    if [(mark["kind"], mark["number"], mark["stop"]) for mark in marks] != (
        [(kind, index, row.get("stop_before", False)) for index, row in enumerate(schedule, 1)] if explicit else []
    ):
        raise ValueError("Kolejność i zatrzymania przejazdów NC muszą odpowiadać profilowi.")
    pass_at = {mark["index"]: mark["number"] for mark in marks}
    powers = {row["power"] for row in schedule} or {conditions["power"]}
    cut_feeds = {conditions["feed"]}
    if active.get("outline_feed") is not None:
        cut_feeds.add(active["outline_feed"])
    corner_feed = active.get("corner_feed") if kind == "isolation" else None
    if corner_feed is not None:
        cut_feeds.add(min(corner_feed, conditions["feed"]))
    if levels and abs(depth - levels[-1]) > 1e-6:
        raise ValueError("Zagłębienie NC nie odpowiada końcowej głębokości "
                         "profilu; wygeneruj CAM ponownie.")
    if not model["min_depth"] - 1e-6 <= depth <= (
        model["max_depth"] + 1e-6
    ) or program["max_power"] != max(powers) or any(
        feed != conditions["plunge"]
        for feed in program.get("z_feeds", [])
    ):
        raise ValueError("Parametry NC nie odpowiadają profilowi.")
    if model["intercept_mm"] + model["slope"] * depth <= 0:
        raise ValueError("Profil przewiduje niedodatnią szerokość rowka.")
    motion = None
    feed = None
    power = None
    position = {"X": None, "Y": None, "Z": None}
    level_paths = {}
    current_level = None
    pass_number = None
    for index, line in enumerate(program["lines"]):
        pass_number = pass_at.get(index, pass_number)
        words = WORD.findall(line["code"])
        for letter, value in words:
            if letter == "G" and float(value) in (0, 1):
                motion = int(float(value))
            if letter == "F":
                feed = float(value)
            if letter == "S":
                power = float(value)
                if power != 0 and power not in powers:
                    raise ValueError("Wartość S w NC nie odpowiada profilowi.")
        axes = {key: float(value) for key, value in words if key in "XYZ"}
        if levels and axes.get("Z", 0) < 0 and not any(
            abs(-axes["Z"] - level) <= 1e-6 for level in levels
        ):
            raise ValueError("Poziomy cięcia NC muszą odpowiadać ustawieniom profilu.")
        target = {**position, **axes}
        target_z = target["Z"]
        level = round(-target_z, 5) if target_z is not None else None
        row = schedule[pass_number-1] if pass_number else None
        if explicit and axes.get("Z", 0) < 0 and (not row or level != row["depth"] or power != row["power"]):
            raise ValueError("Obroty przy zagłębieniu muszą odpowiadać przejazdowi.")
        level_above_surface = position["Z"] == target_z and (target_z or 0) > 0
        if motion == 1 and ("X" in axes or "Y" in axes) and not level_above_surface:
            if explicit:
                valid_cut = row and level == row["depth"] and power == row["power"] and (
                    feed == row["feed"] or (kind == "isolation" and feed == row.get("corner_feed")))
            else:
                valid_cut = feed in cut_feeds
            if not valid_cut or "Z" in axes:
                raise ValueError("Profil wymaga zgodnego posuwu XY "
                                 "i pliku bez ramp XYZ.")
            if check_paths:
                if target_z is None or target_z >= 0:
                    raise ValueError("Przejście w głąb musi mieć ustaloną głębokość Z.")
                level = pass_number if explicit else round(-target_z, 5)
                if level != current_level:
                    if level in level_paths:
                        raise ValueError("Poziomy cięcia muszą następować od najpłytszego.")
                    current_level = level
                    level_paths[level] = []
                level_paths[level].append((position["X"], position["Y"],
                                           target["X"], target["Y"]))
        position = target
    keys = list(range(1, len(schedule)+1)) if explicit else levels
    if check_paths and (list(level_paths) != keys or any(
        path != level_paths[keys[0]] for path in level_paths.values()
    )):
        raise ValueError("Program musi powtarzać te same tory XY na każdym poziomie Z.")


class ProfileStore:
    """Persist profiles and completed trials without touching CNC hardware."""

    def __init__(self, path):
        self.path = path
        self.data = {"version": 1, "active": "default", "profiles": [],
                     "trials": []}
        self.error = None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("version") != 1 or not isinstance(
                data.get("profiles"), list
            ) or not isinstance(data.get("trials"), list):
                raise ValueError("Niepoprawny format profili.")
            for profile in data["profiles"]:
                if profile["fingerprint"] != fingerprint(profile):
                    raise ValueError("Niepoprawna suma kontrolna profilu.")
                validate_corner_feed(profile.get("corner_feed"), profile["conditions"]["feed"])
                validate_outline_feed(profile.get("outline_feed"))
                validate_depth_passes(profile.get("depth_passes", 1))
                if "depth" in profile:
                    profile_settings({**profile, **profile["conditions"]})
                if profile.get("draft") is True:
                    if profile["model"] is not None or profile["observations"]:
                        raise ValueError("Szkic nie może zawierać modelu.")
                    continue
                fitted = fit_profile(profile["observations"])
                if profile["model"] != fitted["model"]:
                    raise ValueError("Niespójne dane kalibracji.")
                if profile.get("groove_verification") is not None:
                    validate_groove_confirmation(
                        profile, profile["groove_verification"])
            if data.get("active") not in ["default"] + [
                profile["id"] for profile in data["profiles"]
            ]:
                raise ValueError("Brak aktywnego profilu.")
            self.data = data
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError) as error:
            self.error = "Nie można odczytać profili: " + str(error)

    @property
    def active(self):
        return next((item for item in self.data["profiles"]
                     if item["id"] == self.data["active"]), DEFAULT)

    def status(self):
        """Return a copy so request handlers cannot mutate stored evidence."""
        public = {key:value for key,value in self.data.items()
                  if key != "revisions"}
        return copy.deepcopy({**public, "error": self.error,
                              "selected": self.active,
                              "calibration_applicable": calibration_applies(self.active, self.active.get("depth")),
                              "profiles": [DEFAULT] + self.data["profiles"]})

    def _commit(self, data):
        if self.error:
            raise ValueError(self.error + "; przywróć plik z kopii.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, allow_nan=False) + "\n",
                             encoding="utf-8")
        temporary.replace(self.path)
        self.data = data

    def record(self, entry):
        """Only the runner's completed observation may become fit evidence."""
        data = copy.deepcopy(self.data)
        data["trials"] = (data["trials"] + [entry])[-100:]
        self._commit(data)

    def _build(self, payload):
        """Accept manual observations or resolve recorded trial IDs."""
        name = payload.get("name")
        samples = payload.get("samples")
        if not isinstance(name, str) or not (
            1 <= len(name.strip()) <= 40
        ):
            raise ValueError("Nazwa profilu: 1–40 znaków.")
        if any(ord(char) < 32 for char in name):
            raise ValueError("Niepoprawna nazwa profilu.")
        if not isinstance(samples, list) or not 1 <= len(samples) <= 8:
            raise ValueError("Podaj od 1 do 8 pomiarów.")
        rows = []
        if payload.get("source") == "manual":
            rows = manual_observations(payload, samples)
        ids = set()
        for sample in ([] if rows else samples):
            if not isinstance(sample, dict):
                raise ValueError("Niepoprawny pomiar.")
            trial_id = sample.get("trial_id")
            trial = next((item for item in self.data["trials"]
                          if item["trial_id"] == trial_id), None)
            if trial is None or trial_id in ids:
                raise ValueError("Wybierz różne zakończone próby.")
            ids.add(trial_id)
            rows.append({**trial,
                         "measured_width": sample.get("measured_width")})
        fitted = fit_profile(rows)
        depth = payload.get("depth", rows[0]["depth"])
        validate_depth(depth, fitted["model"])
        profile = {"id": secrets.token_hex(8), "name": name.strip(),
                   **fitted, "observations": rows, "depth": float(depth)}
        confirmation = payload.get("groove_confirmation")
        if confirmation is not None:
            validate_groove_confirmation(profile, confirmation)
            profile["groove_verification"] = {
                "evidence": groove_evidence(profile),
                "diameter_mm": groove_width(profile),
                "confirmed_at": datetime.now(timezone.utc).isoformat()}
        revision = payload.get("revision_of")
        if revision is not None:
            if not any(item["id"] == revision
                       for item in self.data["profiles"]):
                raise ValueError("Brak źródłowego profilu wersji.")
            profile["revision_of"] = revision
        profile["fingerprint"] = fingerprint(profile)
        return profile

    def create(self, payload):
        """Persist a new named profile without changing the selected one."""
        if len(self.data["profiles"]) >= 30:
            raise ValueError("Limit 30 profili; usuń nieużywany profil.")
        profile = ({"id": secrets.token_hex(8), **profile_settings(payload),
                    "draft": True, "model": None, "observations": []}
                   if payload.get("source") == "settings" else self._build(payload))
        profile["fingerprint"] = fingerprint(profile)
        data = copy.deepcopy(self.data)
        data["profiles"].append(profile)
        self._commit(data)
        return profile

    def update(self, payload):
        """Edit one profile atomically; retain previous data outside the UI."""
        previous = next((item for item in self.data["profiles"]
                         if item["id"] == payload.get("profile_id")), None)
        if previous is None:
            raise ValueError("Wybierz edytowalny profil.")
        if payload.get("profile_fingerprint") != previous["fingerprint"]:
            raise ValueError("Profil został zmieniony; odśwież ustawienia.")
        source = payload.get("source")
        if source == "settings":
            optional = (*OPTIONAL_FEEDS, *OUTLINE_SETTINGS, "depth_passes", "cleanup_feed",
                        "cut_passes", "corner_distance_mm")
            saved = profile_settings({**previous, **payload})
            profile = {**previous, **saved}
            for key in optional:
                if key in payload and (payload[key] is None or key == "depth_passes" and payload[key] == 1):
                    profile.pop(key, None)
            if "cut_passes" in saved and "depth_passes" not in saved:
                profile.pop("depth_passes", None)
            if saved.get("outline_passes") == []:
                for key in OUTLINE_SETTINGS + ("outline_feed",):
                    profile.pop(key, None)
            if profile == previous:
                return copy.deepcopy(previous)
            previous_cuts = previous.get("cut_passes")
            previous_motion = previous.get("motion")
            if "motion" in profile and "motion" not in previous:
                try:
                    previous_motion = shared_motion(previous)
                except ValueError:
                    pass  # The operator chose new values for conflicting legacy settings.
                if previous_cuts is not None:
                    previous_cuts = [{key: value for key, value in row.items() if key not in MOTION_KEYS}
                                     for row in previous_cuts]
            if any(previous.get(key) != profile.get(key)
                   for key in ("depth", "conditions", "depth_passes", "corner_feed")) or (
                previous_cuts != profile.get("cut_passes") or previous_motion != profile.get("motion")
            ) or (
                previous.get("corner_distance_mm", DEFAULT_CORNER_DISTANCE)
                != profile.get("corner_distance_mm", DEFAULT_CORNER_DISTANCE)
            ):
                profile.pop("groove_verification", None)
            elif profile.get("groove_verification"):
                profile["groove_verification"] = {
                    **profile["groove_verification"], "evidence": groove_evidence(profile)}
        elif source in ("profile_test", "profile_measurement"):
            profile = self._with_profile_measurement(previous, payload)
        elif source == "clear_calibration":
            if payload.get("confirmed") is not True:
                raise ValueError("Potwierdź wyczyszczenie kalibracji.")
            if previous["model"] is None:
                return copy.deepcopy(previous)
            if "depth" not in previous:
                raise ValueError("Najpierw zapisz stałą głębokość w ustawieniach profilu.")
            settings = profile_settings({**previous, **previous["conditions"]})
            profile = {**settings, "draft": True, "model": None, "observations": []}
        else:
            profile = self._build({**payload, "revision_of": previous["id"]})
        # Retain old signed revisions intact. Drop the obsolete field on edit.
        profile.pop("finishing_overlap_mm", None)
        profile["id"] = previous["id"]
        profile["revision"] = previous.get("revision", 1) + 1
        profile["fingerprint"] = fingerprint(profile)
        data = copy.deepcopy(self.data)
        data["revisions"] = (data.get("revisions", []) + [previous])[-100:]
        data["profiles"] = [profile if item["id"] == previous["id"] else item
                            for item in data["profiles"]]
        self._commit(data)
        return profile

    def _completed_trial(self, previous, payload):
        identity = {key: previous[key] for key in ("id", "fingerprint")}
        trial = next((row for row in reversed(self.data["trials"])
                      if row.get("mode") == "profile_test"
                      and row.get("state") == "completed"
                      and row.get("profile") == identity), None)
        if not trial or trial["trial_id"] != payload.get("trial_id"):
            raise ValueError("Wybierz ostatni zakończony test dla tych ustawień.")
        return trial

    def _manual_measurement(self, previous, payload):
        """Describe a measured sample using the saved profile's cutting setup."""
        depth = previous.get("depth")
        if not finite(depth) or not .01 <= depth <= .3:
            raise ValueError("Zapisz stałą głębokość profilu przed kalibracją.")
        conditions = previous["conditions"]
        used = payload.get("used_diameter")
        if used is None:
            used = groove_width(previous) if calibration_applies(previous, depth) else (
                conditions["tip"] + 2 * depth * math.tan(math.radians(conditions["angle"] / 2))
            )
        if not finite(used) or not .001 <= used < 2:
            raise ValueError("Niepoprawna szerokość rowka użyta do wyznaczenia torów.")
        passes = payload.get("passes")
        overlap = payload.get("overlap_percent")
        if type(passes) is not int or passes not in (1, 2) or (
            type(overlap) is not int
            or overlap not in (PROFILE_TEST_OVERLAPS if passes == 2 else (0,))
        ):
            raise ValueError("Podaj liczbę torów i zakładkę zmierzonego rowka.")
        geometry = {"diameter_mm": used, "step_mm": used * (1 - overlap / 100) if passes == 2 else 0,
                    "passes": passes, "overlap_percent": overlap,
                    "depth_passes": previous.get("depth_passes", 1),
                    "strip_widths": list(PROFILE_STRIP_WIDTHS),
                    "strips": [{"width": width, "orientation": orientation}
                               for orientation in ("horizontal", "vertical")
                               for width in PROFILE_STRIP_WIDTHS]}
        if "cut_passes" in previous:
            geometry["cut_passes"] = copy.deepcopy(previous["cut_passes"])
        if "motion" in previous:
            geometry["motion"] = copy.deepcopy(previous["motion"])
        for key in OPTIONAL_FEEDS:
            if key in previous:
                geometry[f"{key}_mm_min"] = previous[key]
        if "corner_feed" in previous:
            geometry["corner_distance_mm"] = previous.get(
                "corner_distance_mm", DEFAULT_CORNER_DISTANCE)
        return {**conditions, "depth": depth, "mode": "manual_calibration", "geometry": geometry}

    def _with_profile_measurement(self, previous, payload):
        """Fit from a completed test or an explicitly attested physical sample."""
        if payload.get("confirmed") is not True:
            raise ValueError("Potwierdź własny pomiar kalibracyjny.")
        manual = payload.get("source") == "profile_measurement"
        trial = (self._manual_measurement(previous, payload) if manual
                 else self._completed_trial(previous, payload))
        geometry = trial["geometry"]
        if geometry.get("depth_passes", 1) != previous.get("depth_passes", 1):
            raise ValueError("Test używa innej liczby przejść w głąb.")
        if geometry.get("cut_passes") != previous.get("cut_passes"):
            raise ValueError("Test używa innej listy przejazdów.")
        if geometry.get("motion") != previous.get("motion"):
            raise ValueError("Test używa innych wspólnych ustawień dynamiki.")
        method = payload.get("calibration_method")
        legacy = not manual and "calibration_method" not in payload
        if not legacy and method not in ("strip", "groove"):
            raise ValueError("Wybierz metodę: z paska albo z rowka.")
        strip = payload.get("measured_width")
        total = payload.get("measured_groove")
        if ((legacy or method == "strip") and strip is None) or (
            (legacy or method == "groove") and total is None
        ):
            raise ValueError("Wpisz pomiar dla wybranej metody.")
        for value in (strip, total):
            if value is None:
                continue
            if not finite(value) or not .01 <= value <= 3 or not math.isclose(
                value * 100, round(value * 100), rel_tol=0, abs_tol=1e-7
            ):
                raise ValueError("Wpisz pomiar z krokiem 0,01 mm.")
        width = payload.get("width")
        selection = {}
        if "strips" in geometry and (not manual or strip is not None):
            orientation = payload.get("strip_orientation")
            if not finite(width) or not any(
                item["width"] == width and item["orientation"] == orientation
                for item in geometry["strips"]
            ):
                raise ValueError("Wybierz szerokość i kierunek zmierzonego paska.")
            selection = {"width": width, "strip_orientation": orientation}
        strip_data, groove_data = {}, {}
        inferred = measured_single = None
        if strip is not None:
            if not finite(width) or width not in geometry["strip_widths"]:
                raise ValueError("Wybierz nominalną szerokość zmierzonego paska.")
            strip_data = {"width": width, "measured_width": strip}
            inferred = strip_diameter({**trial, **strip_data})
        if total is not None:
            step = geometry["step_mm"]
            measurement = {"total_mm": total, "step_mm": step}
            measured_single = measured_groove_diameter(measurement, geometry)
            if method == "groove" and step > 0 and payload.get("groove_continuous") is not True:
                raise ValueError("Potwierdź, że oba przejazdy tworzą jeden ciągły rowek.")
            groove_data = {"groove_measurement": measurement}
        if inferred is not None and measured_single is not None and not math.isclose(
            measured_single, inferred, rel_tol=0, abs_tol=GROOVE_AGREEMENT_MM + 1e-9
        ) and (legacy or payload.get("accept_disagreement") is not True):
            raise ValueError("Pomiary są rozbieżne. Potwierdź użycie wybranej metody.")
        if legacy:
            observation = {**trial, **selection, **strip_data, **groove_data}
        else:
            observation = {**trial, **selection, "calibration_method": method,
                           **(strip_data if method == "strip" else groove_data)}
        profile = {"name": previous["name"], **fit_profile([observation]),
                   "observations": [observation], "depth": trial["depth"]}
        profile.update({key: previous[key] for key in (*OPTIONAL_FEEDS, *OUTLINE_SETTINGS,
                       "cleanup_feed", "cut_passes", "outline_passes", "corner_distance_mm",
                       "motion",)
                        if key in previous})
        if "depth_passes" in previous:
            profile["depth_passes"] = previous["depth_passes"]
        validate_depth(profile["depth"], profile["model"])
        if legacy or method == "groove":
            profile["groove_verification"] = {
                "evidence": groove_evidence(profile), "diameter_mm": groove_width(profile),
                "confirmed_at": datetime.now(timezone.utc).isoformat()}
        return profile

    def select(self, profile_id):
        """Selection is explicit and retained after a service restart."""
        if profile_id not in ["default"] + [
            item["id"] for item in self.data["profiles"]
        ]:
            raise ValueError("Profil nie istnieje.")
        data = copy.deepcopy(self.data)
        data["active"] = profile_id
        self._commit(data)

    def delete(self, profile_id):
        """Deleting an active profile explicitly returns selection to Default."""
        if profile_id == "default":
            raise ValueError("Nie można usunąć profilu Domyślnego.")
        data = copy.deepcopy(self.data)
        if data["active"] == profile_id:
            data["active"] = "default"
        data["profiles"] = [item for item in data["profiles"]
                            if item["id"] != profile_id]
        self._commit(data)

    def resolve(self, config, payload, *, allow_draft=False):
        """Bind current UI parameters to the exact active calibration model."""
        if self.error:
            raise ValueError(self.error)
        active = self.active
        if payload.get("profile_id", "default") != active["id"] or (
            active["model"] and payload.get("profile_fingerprint")
            != active["fingerprint"]
        ):
            raise ValueError("Profil zmienił się; odśwież ustawienia.")
        if active.get("draft") and not allow_draft:
            raise ValueError("Ukończ kalibrację szkicu przed użyciem do frezowania.")
        if not active["model"]:
            return config
        if any(config[key] != value
               for key, value in active["conditions"].items()):
            raise ValueError("Frez, posuwy i S muszą odpowiadać profilowi.")
        model = active["model"]
        if "depth" in active and abs(config["depth"] - active["depth"]) > 1e-9:
            raise ValueError("Zagłębienie jest stałym parametrem profilu.")
        if not calibration_applies(active, config["depth"]) and allow_draft:
            return config
        if active.get("observations") and any(active["conditions"][key] != active["observations"][0][key]
                                             for key in ("tip", "angle")):
            raise ValueError("Zapisana kalibracja dotyczy innej geometrii frezu.")
        if not model["min_depth"] - 1e-9 <= config["depth"] <= (
            model["max_depth"] + 1e-9
        ):
            raise ValueError("Zagłębienie poza zmierzonym zakresem profilu.")
        if model["intercept_mm"] + model["slope"] * config["depth"] <= 0:
            raise ValueError("Profil przewiduje niepoprawną szerokość rowka "
                             "przy tym zagłębieniu.")
        return {**config, "_calibration": copy.deepcopy(active)}

    def check_program(self, program, payload):
        """A finished file must already contain XY generated by matching CAM."""
        if self.error:
            raise ValueError(self.error)
        check_cam_program(self.active, program, payload)

# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
