# ---------------------------------------------------------------------------
# profile_test.py
# 2026-10-24
# - Fixed-profile isolation test geometry with explicit material and map bounds.
# ---------------------------------------------------------------------------
"""The preview and G-code share the exact same paths; no machine access."""

import math

from monitor.calibration import settings, tool_diameter
from monitor.corner_feed import DEFAULT_CORNER_DISTANCE, corner_distances, corner_moves
from monitor.jobs import parse_program
from monitor.milling_time import milling_motion
from monitor.profiles import (
    OPTIONAL_FEEDS, OUTLINE_SETTINGS, PROFILE_STRIP_WIDTHS, PROFILE_TEST_OVERLAPS,
    cut_schedule, spindle_start, v_outline_schedule,
)


OVERLAPS = PROFILE_TEST_OVERLAPS
STRIP_WIDTHS = PROFILE_STRIP_WIDTHS
FIELD_WIDTH = FIELD_HEIGHT = 5
STRIP_LENGTH = 1.45
MIN_STRIP_LENGTH = .8
EDGE_MARGIN = .4
MIN_SWEEP_GAP = .15
OUTLINE_GAP = .02


def configuration(store, payload=None):
    """Read every cutting parameter from the immutable selected profile."""
    profile = store.active
    if "depth" not in profile or "conditions" not in profile:
        raise ValueError("Ten profil nie ma stałej głębokości. "
                         "Ustaw ją w Ustawieniach i zapisz zmiany.")
    config = settings({**profile["conditions"], "depth": profile["depth"],
                       "width": STRIP_WIDTHS[-1]})
    config.update({key: profile.get(key) for key in (*OPTIONAL_FEEDS, *OUTLINE_SETTINGS)})
    config["corner_distance_mm"] = profile.get("corner_distance_mm", DEFAULT_CORNER_DISTANCE)
    config["depth_passes"] = profile.get("depth_passes", 1)
    expected = {"profile_id": profile["id"],
                "profile_fingerprint": profile["fingerprint"]}
    if payload is not None:
        if any(payload.get(key) != value for key, value in expected.items()):
            raise ValueError("Profil testu zmienił się; odśwież podgląd.")
        if any(key in payload and payload[key] != value
               for key, value in config.items()):
            raise ValueError("Test używa wyłącznie parametrów profilu.")
    passes = (payload or {}).get("passes", 1)
    overlap = (payload or {}).get("overlap_percent", 50 if passes == 2 else 0)
    outline_enabled = (payload or {}).get("outline_enabled", True)
    if type(outline_enabled) is not bool:
        raise ValueError("Wybierz, czy frezować obrys testowy.")
    if type(passes) is not int or passes not in (1, 2) or (
        type(overlap) is not int or overlap not in (OVERLAPS if passes == 2 else (0,))
    ):
        raise ValueError("Wybierz obsługiwaną liczbę przejazdów i zakładkę.")
    return {**store.resolve(config, expected, allow_draft=True),
            **{key: profile[key] for key in ("cut_passes", "outline_passes", "motion") if key in profile},
            "_profile_id": profile["id"], "passes": passes,
            "overlap_percent": overlap, "outline_enabled": outline_enabled}


def layout(config):
    """Place four strips and a separate perimeter groove inside 5 × 5 mm."""
    diameter = tool_diameter(config, config["depth"])
    tool = {**config, "conditions": config}
    schedule = cut_schedule(tool)
    edge_schedule = v_outline_schedule(tool, test=True)
    levels = [row["depth"] for row in schedule]
    radius = diameter / 2
    outline_depth = edge_schedule[-1]["depth"]
    outline_tool = config
    model = config.get("_calibration", {}).get("model")
    if model and (not model["min_depth"] <= outline_depth <= model["max_depth"]
                  or model["intercept_mm"] + model["slope"] * outline_depth <= 0):
        outline_tool = {key: value for key, value in config.items() if key != "_calibration"}
    outline_diameter = tool_diameter(outline_tool, outline_depth)
    passes = config.get("passes", 1)
    overlap = config.get("overlap_percent", 0)
    step = diameter * (1 - overlap / 100) if passes == 2 else 0
    total = diameter + step
    # Round the inset inward at NC resolution so the cutter stays in the field.
    outline_inset = math.ceil(outline_diameter / 2 * 10000) / 10000
    margin = max(EDGE_MARGIN, outline_inset + outline_diameter / 2 + OUTLINE_GAP)
    cell = (FIELD_WIDTH - 2 * margin - MIN_SWEEP_GAP) / 2
    length = min(STRIP_LENGTH, cell - 2 * total)
    if length < MIN_STRIP_LENGTH:
        raise ValueError("Paski i obrys nie mieszczą się w polu 5 × 5 mm z wymaganym odstępem. "
                         "Wybierz jeden przejazd, większą zakładkę lub węższy rowek.")
    offsets = [radius + lane * step for lane in range(passes)]
    shapes = []
    near = margin + cell / 2
    for orientation, cy in (("horizontal", FIELD_HEIGHT - near), ("vertical", near)):
        for width, cx in zip(STRIP_WIDTHS, (near, FIELD_WIDTH - near)):
            dx, dy = (length, width) if orientation == "horizontal" else (width, length)
            x, y = cx - dx / 2, cy - dy / 2
            copper = [[x, y], [x + dx, y], [x + dx, y + dy], [x, y + dy]]
            paths = [[[x - offset, y - offset],
                      [x + dx + offset, y - offset],
                      [x + dx + offset, y + dy + offset],
                      [x - offset, y + dy + offset]]
                     for offset in offsets]
            shapes.append({"kind": "strip", "orientation": orientation,
                           "width": width, "length": length, "copper": copper,
                           "paths": paths, "path": paths[0]})
    outline = [[outline_inset, outline_inset], [FIELD_WIDTH - outline_inset, outline_inset],
               [FIELD_WIDTH - outline_inset, FIELD_HEIGHT - outline_inset],
               [outline_inset, FIELD_HEIGHT - outline_inset]]
    return {"width": FIELD_WIDTH, "height": FIELD_HEIGHT, "diameter": diameter,
            "margin_mm": margin, "passes": passes, "overlap_percent": overlap,
            "step_mm": step, "total_mm": total, "strip_gap_mm": cell + MIN_SWEEP_GAP - length,
            "diameter_source": "calibrated" if config.get("_calibration") else "nominal",
            "shapes": shapes, "outline": outline if config.get("outline_enabled", True) else None,
            "settings": {**settings(config), **{key: config.get(key) for key in (*OPTIONAL_FEEDS, *OUTLINE_SETTINGS)},
                         "corner_distance_mm": config.get("corner_distance_mm", DEFAULT_CORNER_DISTANCE),
                         "depth_passes": len(levels)},
            "depth_levels_mm": levels,
            "cut_passes": schedule,
            "outline_passes": edge_schedule,
            "outline_feed_mm_min": edge_schedule[-1]["feed"],
            "outline_depth_mm": outline_depth,
            "outline_power": edge_schedule[-1]["power"],
            "outline_diameter_mm": outline_diameter,
            "corner_zone_mm": config.get("corner_distance_mm", DEFAULT_CORNER_DISTANCE)}


def preview(store):
    """Expose exact selectable geometry even while CNC is disconnected."""
    try:
        base = configuration(store)

        def estimate(config):
            plan = layout(config)
            plan["milling_motion"] = {
                "with_outline": milling_motion(program([0, 0], config, plan=plan)),
                "without_outline": milling_motion(program([0, 0], config, plan={**plan, "outline": None})),
            }
            return plan

        result = estimate(base)
        result["profile_fingerprint"] = store.active["fingerprint"]
        result["variants"] = {}
        for overlap in OVERLAPS:
            try:
                result["variants"][str(overlap)] = estimate(
                    {**base, "passes": 2, "overlap_percent": overlap})
            except ValueError as error:
                result["variants"][str(overlap)] = {"error": str(error)}
        return result
    except ValueError as error:
        return {"error": str(error)}


def program(origin, config, *, plan=None):
    """Cut closed isolation contours; do not remove unused copper areas."""
    plan = layout(config) if plan is None else plan
    ox, oy = origin
    commands = ["G21 G90 G94 G54", "M5", "G0 Z2"]
    paths = [shape["paths"][lane] for lane in range(plan["passes"]) for shape in plan["shapes"]]
    schedule = plan["cut_passes"]
    levels = [row["depth"] for row in schedule]
    sections = [("isolation", schedule, paths)]
    include_outline = plan["outline"] is not None
    if include_outline:
        sections.append(("outline", plan["outline_passes"], [plan["outline"]]))
    spindle = None
    for kind, rows, paths in sections:
        distances = corner_distances(rows) if kind == "isolation" else ()
        explicit = "cut_passes" in config if kind == "isolation" else (
            config.get("outline_passes") or any(
                "acceleration" in row or "junction_deviation" in row for row in schedule))
        for number, row in enumerate(rows, 1):
            stop = row.get("stop_before", False)
            if explicit:
                commands.append(f"; BARK_BEETLE_PASS {kind} {number} {int(stop)}")
            for points in paths:
                x, y = points[0]
                commands.append(f"G0 X{ox+x:.4f} Y{oy+y:.4f}")
                if spindle != row["power"] or stop:
                    commands.extend(spindle_start(row, spindle is None or stop))
                    spindle = row["power"]
                    stop = False
                plunge = row.get("travel", {}).get("plunge", config["plunge"])
                commands.append(f"G1 Z{-row['depth']:.5f} F{plunge:g}")
                for x, y, feed in corner_moves(
                    [*points, points[0]], row["feed"],
                    row.get("corner_feed") if kind == "isolation" else None,
                    row.get("corner_distance_mm", DEFAULT_CORNER_DISTANCE),
                    shared_distances=distances,
                ):
                    commands.append(f"G1 X{ox+x:.4f} Y{oy+y:.4f} F{str(float(feed)).removesuffix('.0')}")
                commands.append("G0 Z2")
    commands.extend(["M5", "M30"])
    result = parse_program("profile-test.nc", "\n".join(commands))
    result["tool_geometry"] = {
        "diameter_mm": plan["diameter"], "depth_mm": config["depth"],
        "strip_width_mm": STRIP_WIDTHS[-1],
        "centreline_spacing_mm": STRIP_WIDTHS[-1] + plan["diameter"],
        "strip_widths": list(STRIP_WIDTHS),
        "strips": [{key: shape[key] for key in ("orientation", "width", "length")}
                   for shape in plan["shapes"]],
        "strip_lengths_mm": [shape["length"] for shape in plan["shapes"]],
        "strip_gap_mm": plan["strip_gap_mm"],
        "passes": plan["passes"], "overlap_percent": plan["overlap_percent"],
        "depth_passes": len(levels),
        "depth_levels_mm": levels,
        **({"cut_passes": config["cut_passes"]} if "cut_passes" in config else {}),
        **({"motion": config["motion"]} if "motion" in config else {}),
        "step_mm": plan["step_mm"],
        "outline_enabled": include_outline,
        "outline_feed_mm_min": plan["outline_feed_mm_min"],
        "outline_depth_mm": plan["outline_depth_mm"],
        "outline_power": plan["outline_power"],
        "profile_id": config.get("_profile_id", config.get("_calibration", {}).get("id", "default")),
        "correction": config.get("_calibration", {}).get("model"),
    }
    if config.get("corner_feed") is not None:
        result["tool_geometry"]["corner_feed_mm_min"] = config["corner_feed"]
        result["tool_geometry"]["corner_zone_mm"] = plan["corner_zone_mm"]
        result["tool_geometry"]["corner_distance_mm"] = plan["corner_zone_mm"]
    return result

# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
