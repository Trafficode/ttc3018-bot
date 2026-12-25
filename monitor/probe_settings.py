"""Persistent workstation limits for Z probing and compensation."""

import hashlib
import json
import os
import tempfile
from pathlib import Path


COMPENSATION_DEFAULTS = {
    "z_comp_min_segment_mm": 0.0, "z_comp_tolerance_percent": 10.0,
    "z_comp_min_tolerance_mm": 0.0, "z_comp_max_tolerance_mm": .005,
}
ISOLATION_Z_RATES = (*range(25, 301, 25), *range(350, 1001, 50))
APPROACH_HEIGHTS = (0, .05, .1, .15, .2, .25, .3, .4, .5, .75, 1)
# Zero keeps the existing controller retract and full-height plunge.
ISOLATION_DEFAULTS = {"isolation_rapid_z": 0, "isolation_approach_mm": 0}
MAP_DEFAULTS = {"map_clearance_mm": 1.0, "map_travel_mm_min": 100}
PROBE_MOTION_FIELDS = (*MAP_DEFAULTS, "max_descent_mm", "xy_feed_mm_min",
                       "travel_clearance_mm", "z_feed_mm_min",
                       *ISOLATION_DEFAULTS)
DEFAULTS = {"max_descent_mm": 10.0, "xy_feed_mm_min": 100,
            "travel_clearance_mm": 3.0, "z_feed_mm_min": 20,
            "tcp_auto_reconnect": True, "tcp_auto_resume": False,
            **MAP_DEFAULTS, **COMPENSATION_DEFAULTS, **ISOLATION_DEFAULTS}
ADDED_FIELDS = ("travel_clearance_mm", "z_feed_mm_min", "tcp_auto_reconnect", "tcp_auto_resume",
                *COMPENSATION_DEFAULTS, *ISOLATION_DEFAULTS)


def isolation_travel(data, clearance):
    """Validate the station snapshot, including a restored project."""
    rapid = data.get("isolation_rapid_z", 0)
    height = data.get("isolation_approach_mm", 0)
    if type(rapid) is not int or rapid not in (0, *ISOLATION_Z_RATES):
        raise ValueError("Nieprawidłowy posuw szybkiego ruchu Z.")
    if type(height) not in (float, int) or height not in APPROACH_HEIGHTS:
        raise ValueError("Nieprawidłowa wysokość zwolnienia Z.")
    if height and (not rapid or height >= clearance):
        raise ValueError("Ustaw szybki ruch Z i próg poniżej prześwitu.")
    return {"isolation_rapid_z": rapid, "isolation_approach_mm": height}


def controlled_travel(data):
    """Validate mapped XY and Z rates independently of station probing."""
    for key, low, high in (("travel_clearance_mm", .5, 10), ("plunge", 1, 100)):
        if type(data[key]) not in (int, float) or not low <= data[key] <= high:
            raise ValueError("Niepoprawne parametry przejazdu.")
    feed = data["xy_feed_mm_min"]
    if type(feed) is not int or not 25 <= feed <= 300:
        raise ValueError("Posuw XY musi wynosić 25–300 mm/min.")
    z = isolation_travel(data, data["travel_clearance_mm"])
    if not z["isolation_rapid_z"] or (z["isolation_approach_mm"]
                                     and z["isolation_rapid_z"] <= data["plunge"]):
        raise ValueError("Sprawdź posuw i wysokość zwolnienia Z.")
    return dict(data)


def pass_travel(data):
    """Only explicit, validated V passes can override mapped isolation travel."""
    if not isinstance(data, dict) or set(data) != {
            "travel_clearance_mm", "xy_feed_mm_min", "isolation_rapid_z",
            "isolation_approach_mm", "plunge", "spin_up"}:
        raise ValueError("Niepełne ustawienia przejazdu.")
    if type(data["spin_up"]) not in (int, float) or not 0 <= data["spin_up"] <= 15:
        raise ValueError("Niepoprawny czas rozruchu.")
    return controlled_travel(data)


MECHANICAL_TRAVEL_KEYS = ("travel", "rapidZ", "approach")


def mechanical_travel(values, kind):
    """Legacy tools use station travel. Explicit overrides require a full set."""
    if not any(k in values for k in MECHANICAL_TRAVEL_KEYS):
        return None
    plunge = {"drilling": "drillFeed", "outline": "millPlunge"}[kind]
    if not all(k in values for k in (*MECHANICAL_TRAVEL_KEYS, "clearanceMm", plunge)):
        raise ValueError("Niepełne ustawienia przejazdów.")
    return controlled_travel({
        "travel_clearance_mm": values["clearanceMm"], "xy_feed_mm_min": values["travel"],
        "isolation_rapid_z": values["rapidZ"], "isolation_approach_mm": values["approach"],
        "plunge": values[plunge],
    })


def bounded_settings(data):
    distance, feed = data.get("max_descent_mm"), data.get("xy_feed_mm_min")
    if type(distance) not in (float, int) or not .1 <= distance <= 10:
        raise ValueError("Maksymalny zjazd Z: zakres 0,1–10 mm.")
    if type(feed) is not int or not 25 <= feed <= 300:
        raise ValueError("Posuw XY sondy: 25–300 mm/min.")
    clearance = data.get("travel_clearance_mm")
    if type(clearance) not in (float, int) or not .5 <= clearance <= 10:
        raise ValueError("Wysokość przejazdu: zakres 0,5–10 mm.")
    isolation = isolation_travel(data, round(clearance, 4))
    # Map travel has its own limits. It must never lower the parking plane
    # or change the feed of a profile without explicit travel settings.
    gap = data.get("map_clearance_mm", MAP_DEFAULTS["map_clearance_mm"])
    speed = data.get("map_travel_mm_min", feed)
    if type(gap) not in (int, float) or not .5 <= gap <= 1.2:
        raise ValueError("Prześwit nad ostatnim punktem mapy musi wynosić 0,5–1,2 mm.")
    if type(speed) is not int or not 25 <= speed <= 300:
        raise ValueError("Podnoszenie Z i przejazdy XY wymagają 25–300 mm/min.")
    z_feed = data.get("z_feed_mm_min")
    if type(z_feed) is not int or not 10 <= z_feed <= 60:
        raise ValueError("Posuw sondowania Z: 10–60 mm/min.")
    reconnect = data.get("tcp_auto_reconnect", True)
    resume = data.get("tcp_auto_resume", False)
    if type(reconnect) is not bool or type(resume) is not bool:
        raise ValueError("Niepoprawne ustawienia automatycznego połączenia lub wznowienia.")
    compensation = {}
    for key, low, high, error in (
        ("z_comp_min_segment_mm", 0, 10, "Minimalna długość odcinka: zakres 0–10 mm."),
        ("z_comp_tolerance_percent", .1, 100, "Tolerancja względem głębokości: zakres 0,1–100%."),
        ("z_comp_min_tolerance_mm", 0, .020, "Minimalna tolerancja Z: zakres 0–0,020 mm."),
        ("z_comp_max_tolerance_mm", .0001, .020, "Maksymalna tolerancja Z: zakres 0,0001–0,020 mm."),
    ):
        value = data.get(key, COMPENSATION_DEFAULTS[key])
        if type(value) not in (int, float) or not low <= value <= high:
            raise ValueError(error)
        compensation[key] = float(value)
    if compensation["z_comp_min_tolerance_mm"] > compensation["z_comp_max_tolerance_mm"]:
        raise ValueError("Minimalna tolerancja Z nie może przekraczać maksymalnej.")
    return {"map_clearance_mm": round(gap, 4), "map_travel_mm_min": speed,
            "max_descent_mm": float(distance), "xy_feed_mm_min": feed,
            "travel_clearance_mm": round(float(clearance), 4), "z_feed_mm_min": z_feed,
            "tcp_auto_reconnect": reconnect, "tcp_auto_resume": reconnect and resume,
            **compensation, **isolation}


class ProbeSettings:
    def __init__(self, path):
        self.path = path
        self.values = DEFAULTS.copy()
        self.error = None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("version") != 1:
                raise ValueError("Nieobsługiwany format ustawień.")
            self.values = bounded_settings({
                **{key: DEFAULTS[key] for key in ADDED_FIELDS}, **data,
            })
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:
            self.error = "Nie można odczytać ustawień sondowania: " + str(error)

    def status(self):
        revision = hashlib.sha256(json.dumps(
            [self.values, self.error], sort_keys=True).encode()).hexdigest()
        return {**self.values, "revision": revision, "error": self.error}

    def snapshot(self, request):
        current = self.status()
        if current["error"]:
            raise ValueError("Zapisz poprawne ustawienia stanowiska przed uruchomieniem.")
        if request.get("probe_settings_revision", current["revision"]) != current["revision"]:
            raise ValueError("Ustawienia stanowiska zmieniły się. Sprawdź je i potwierdź ponownie.")
        return current

    def save(self, request):
        if request.get("revision") != self.status()["revision"]:
            raise ValueError("Ustawienia sondowania zmieniły się w innym oknie.")
        settings = bounded_settings({
            **self.values, **request,
        })
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             delete=False) as output:
                temporary = Path(output.name)
                json.dump({"version": 1, **settings}, output, allow_nan=False)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self.path)
        except OSError as error:
            raise RuntimeError("Nie udało się zapisać ustawień sondowania.") from error
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        self.values, self.error = settings, None
        return self.status()
