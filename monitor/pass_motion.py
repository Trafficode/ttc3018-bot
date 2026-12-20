"""Temporarily apply validated per-pass motion settings on an idle controller."""

from decimal import Decimal
import json
import os
import re


AXES = ("$120", "$121", "$122")
JUNCTION = "$11"
PARAMETERS = (*AXES, JUNCTION)
IDENTITY_SETTINGS = tuple(f"${group + axis}" for group in (100, 110, 130) for axis in range(3))
SETTING = re.compile(r"(\$[0-9]+)=([0-9]+(?:\.[0-9]+)?)")


def controller_identity(info, values=None):
    if values is None:
        values = {match[1]: match[2] for line in info if (match := SETTING.fullmatch(line))}
    build = [line for line in info if line.startswith(("[VER:", "[OPT:"))]
    return [*build, *(values.get(key) for key in IDENTITY_SETTINGS)]


class PassMotion:
    def __init__(self, path):
        self.path = path

    def restore(self, controller):
        if self.path.is_file():
            self.apply(controller, {})

    def apply(self, controller, overrides):
        if controller.report["state"] != "Idle":
            raise RuntimeError("Zmiana dynamiki ruchu wymaga stanu Idle.")
        current, identity = self._readback(controller)
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                raise ValueError("Niepoprawny zapis przywracania dynamiki ruchu.")
        except FileNotFoundError:
            saved = None
        if saved is not None and (
            saved.get("controller") != identity or not isinstance(saved.get("values"), dict)
            or set(saved["values"]) != set(PARAMETERS) or any(
                not isinstance(value, str) or not SETTING.fullmatch(f"{key}={value}")
                for key, value in saved["values"].items()
            )
        ):
            raise RuntimeError("Nie można dopasować zapisanych nastaw ruchu do sterownika.")
        original = saved["values"] if saved is not None else current
        expected = dict(original)
        if "acceleration" in overrides:
            expected.update(dict.fromkeys(AXES, str(overrides["acceleration"])))
        if "junction_deviation" in overrides:
            expected[JUNCTION] = f"{overrides['junction_deviation']:.3f}"
        changes = {key: value for key, value in expected.items()
                   if Decimal(value) != Decimal(current[key])}
        if changes:
            if saved is None:
                self._save({"controller": identity, "values": original})
            for key, value in changes.items():
                controller._line(f"{key}={value}")
            actual, _ = self._readback(controller)
            if any(Decimal(actual[key]) != Decimal(value) for key, value in expected.items()):
                raise RuntimeError("Sterownik nie potwierdził nastaw dynamiki ruchu.")
            controller._status()
            if controller.report["state"] != "Idle":
                raise RuntimeError("Stan CNC zmienił się podczas ustawiania dynamiki ruchu.")
        if expected == original:
            self.path.unlink(missing_ok=True)

    def _readback(self, controller):
        lines = controller._line("$$")
        values = {match[1]: match[2] for line in lines if (match := SETTING.fullmatch(line))}
        if any(key not in values for key in PARAMETERS):
            raise RuntimeError("Sterownik nie zwrócił wszystkich nastaw dynamiki ruchu.")
        identity = controller_identity(controller.info, values)
        controller.info = [line for line in controller.info if not line.startswith("$")] + lines
        return {key: values[key] for key in PARAMETERS}, identity

    def _save(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as file:
            json.dump(data, file)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(self.path)
