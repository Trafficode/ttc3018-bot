"""Bounded isolation-band settings; no machine or geometry dependencies."""

import math


CLEANUP_DEFAULTS = {"depthMm": .1, "feed": 60, "plunge": 20,
                    "maxWidthMm": 0, "maxAreaMm2": .25, "passes": 1}


def bounded(value, low, high):
    if (type(value) not in (int, float) or not math.isfinite(value)
            or not low <= value <= high or round(value, 4) != value):
        raise ValueError(f"Wpisz wartość od {low} do {high}.")
    return value


def cleanup_settings(values):
    if not isinstance(values, dict) or values.keys() != CLEANUP_DEFAULTS.keys():
        raise ValueError("Sprawdź wszystkie parametry czyszczenia.")
    for key, low, high in (("depthMm", .01, .3), ("feed", 1, 300),
                           ("plunge", 1, 100), ("maxWidthMm", 0, 1),
                           ("maxAreaMm2", 0, 10), ("passes", 1, 4)):
        bounded(values[key], low, high)
    if type(values["passes"]) is not int or not (values["maxWidthMm"] or values["maxAreaMm2"]):
        raise ValueError("Wybierz całkowitą liczbę przejazdów i co najmniej jeden limit.")
    return dict(values)


def cleanup_profile(profile, settings):
    """Keep the original tool identity and measured model. Override cutting recipe only."""
    from monitor.profiles import calibration_applies, cut_schedule
    settings = cleanup_settings(settings)
    depth = settings["depthMm"]
    if depth > profile["depth"] or not calibration_applies(profile, depth):
        raise ValueError("Głębokość czyszczenia musi mieścić się w kalibracji i nie przekraczać głębokości ścieżek.")
    row = {"depth": depth, "feed": settings["feed"], "power": cut_schedule(profile)[-1]["power"]}
    return {**profile, "conditions": {**profile["conditions"], "plunge": settings["plunge"],
                                      "feed": row["feed"], "power": row["power"]},
            "depth": depth, "depth_passes": settings["passes"],
            "cut_passes": [dict(row) for _ in range(settings["passes"])],
            "corner_feed": None, "outline_feed": None, "outline_passes": []}


def validate_isolation_passes(value=1):
    """Only the two supported, reviewed toolpath modes are accepted."""
    if type(value) is not int or value not in (1, 2):
        raise ValueError("Izolacja: wybierz 1 lub 2 przejazdy.")
    return value


def validate_isolation_overlap(passes, percent):
    allowed = (50, 75) if passes == 2 else (0,)
    if type(percent) is not int or percent not in allowed:
        raise ValueError("Izolacja: wybierz zakładkę 50% lub 75% dla dwóch przejazdów.")
    return percent


def isolation_settings(data):
    """Normalize requests and CAM records from before overlap was configurable."""
    passes = validate_isolation_passes(data.get("isolationPasses", 1))
    overlap = validate_isolation_overlap(
        passes, data.get("isolationOverlapPercent", 50 if passes == 2 else 0))
    settings = {"isolationPasses": passes, "isolationOverlapPercent": overlap}
    if "overcutMm" in data:
        settings["overcutMm"] = bounded(data["overcutMm"], 0, 1)
    return settings
