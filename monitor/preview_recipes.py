"""Validate example recipes for offline previews and regression fixtures. No I/O."""
from monitor.pcb_flow import number, validate_tool_values
from monitor.probe_settings import MECHANICAL_TRAVEL_KEYS
from monitor.profiles import profile_settings


def require_keys(obj, keys):
    if not isinstance(obj, dict) or set(obj) != set(keys.split()):
        raise ValueError("Niepoprawne pola profilu podglądu.")


def preview_profile(data):
    """Version 1 has no IDs, commands, calibration, selection or pause flags."""
    require_keys(data, "schemaVersion kind name values")
    name, kind, v = data["name"], data["kind"], data["values"]
    if (type(data["schemaVersion"]) is not int or data["schemaVersion"] != 1
            or not isinstance(name, str) or not 1 <= len(name.strip()) <= 40
            or not name.isprintable() or not isinstance(v, dict)):
        raise ValueError("Sprawdź nazwę i wersję profilu.")
    extra = " ".join(MECHANICAL_TRAVEL_KEYS) if any(k in v for k in MECHANICAL_TRAVEL_KEYS) else ""
    if kind == "drilling":
        require_keys(v, "drillDiameterMm drillOverrunMm drillFeed clearanceMm " + extra)
    elif kind == "outline" and v.get("outlineDepthMode") == "remaining":
        mode = v.get("retention")
        require_keys(v, "millDiameterMm millFeed millPlunge stepDownMm clearanceMm "
                     "outlineDepthMode retention" + (" remainingMm" if mode != "through" else "")
                     + (" millOverrunMm" if mode != "skin" else "") + " " + extra)
    elif kind == "isolation":
        require_keys(v, "tip angle spinUp acceleration junction passes")
        if not isinstance(v["passes"], list) or not 1 <= len(v["passes"]) <= 4:
            raise ValueError("Wymagane 1–4 przejazdy frezu V.")
        accel = v["acceleration"]
        if type(accel) is not int or not 0 <= accel <= 10:
            raise ValueError("Niepoprawne przyspieszenie.")
        if number(v, "spinUp", 0, 15) not in (0, .5, 1, 1.5, 2, 2.5, 3, 4, 5, 7, 10, 15):
            raise ValueError("Niepoprawny czas rozruchu.")
        junction = number(v, "junction", .001, .01)
        if junction not in [i/1000 for i in range(1, 11)]:
            raise ValueError("Niepoprawne odchylenie.")
        rows = []
        for row in v["passes"]:
            require_keys(row, "depth feed power cornerFeed distance travel clearance rapidZ approach plunge")
            cap = number(row, "cornerFeed", 0, 300)
            feed = number(row, "feed", 1, 300)
            if (0 < cap < 1 or type(row["approach"]) not in (int, float)
                    or round(number(row, "depth", .001, .3), 5) != row["depth"]):
                raise ValueError("Niepoprawne ustawienia przejazdu.")
            rows.append({"depth": row["depth"], "feed": feed, "power": row["power"],
                         "corner_feed": min(cap, feed) if cap else None,
                         "corner_distance_mm": row["distance"],
                         "travel": {"travel_clearance_mm": row["clearance"],
                                    "xy_feed_mm_min": row["travel"],
                                    "isolation_rapid_z": row["rapidZ"],
                                    "isolation_approach_mm": row["approach"],
                                    "plunge": row["plunge"], "spin_up": v["spinUp"]}})
        payload = {"name": name, "source": "settings", "tip": v["tip"], "angle": v["angle"],
                   "plunge": rows[-1]["travel"]["plunge"], "cut_passes": rows,
                   "motion": {"acceleration": accel, "junction_deviation": junction} if accel else {}}
        profile_settings(payload)
        return payload
    else:
        raise ValueError("Nieobsługiwany rodzaj narzędzia.")
    return {"name": name, "kind": kind, "values": validate_tool_values(v, kind)}
