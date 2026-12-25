"""Live isolation grid, independent of the currently loaded tool and G54 Z."""
from copy import deepcopy
from math import isfinite

REFERENCE = (-1., -1.)
NO_GRID = "Brak aktualnej mapy Z. Wykonaj pomiar w etapie Ścieżki."
WRONG_POINT = "Ustaw narzędzie nad punktem odniesienia X −1 mm, Y −1 mm."


def project_area(board):
    # Include the largest supported outline cutter (Ø3) and .25 mm margin.
    margin = 1.75
    return {"X": [board[0] - margin, board[2] + margin],
            "Y": [board[1] - margin, board[3] + margin]}


def at_reference(xy, expected=REFERENCE):
    return (xy is not None and len(xy) >= 2 and
            all(abs(a - b) <= .01 for a, b in zip(xy, expected)))


def valid_grid(cnc):
    grid = getattr(cnc, "project_grid", None)
    datum = cnc.project_datum
    if (grid and datum and grid["datumId"] == datum["id"]
            and grid["setupId"] == datum["setupId"] and at_reference(datum.get("referenceXY"), grid["reference"])
            and cnc.offset and all(abs(x-y) <= .002 for x, y in zip(grid["xyOffset"], cnc.offset[:2]))):
        return grid


def grid_status(cnc):
    grid = valid_grid(cnc)
    if grid:
        return {key: grid[key] for key in ("id", "setupId", "datumId", "packageId",
                                           "thicknessMm", "columns", "rows", "area")}


def require_grid(cnc, setup, package, thickness, identity, bounds=None):
    grid = valid_grid(cnc)
    if (not grid or not identity or grid["id"] != identity or grid["setupId"] != setup
            or grid["packageId"] != package or grid["thicknessMm"] != thickness):
        raise ValueError(NO_GRID)
    if bounds:
        for axis in ("X", "Y"):
            low, high = bounds[axis]
            if (low is None or high is None or not isfinite(low) or not isfinite(high)
                    or low < grid["area"][axis][0] or high > grid["area"][axis][1]):
                raise ValueError("Przejazdy wykraczają poza mapę Z ze Ścieżek.")
    return grid


def save_grid(cnc, cycle):
    scan, datum = cnc.surface, cnc.project_datum
    if (not scan.valid or scan.state != "completed" or not datum
            or cycle["stage"] != "isolation" or cycle["datumId"] != datum["id"]
            or cycle["setupId"] != datum["setupId"] or scan.mechanical or scan.perimeter
            or not at_reference(scan.reference_xy) or not scan.map_id or not scan.offset
            or scan.columns < 3 or scan.rows < 3 or scan.area != cycle["gridArea"]
            or len(scan.samples) != scan.columns * scan.rows
            or any(not isfinite(p["z"]) for p in scan.samples)
            or any(abs(x-y) > .002 for x, y in zip(scan.offset[:2], datum["offset"]))):
        raise ValueError(NO_GRID)
    datum["referenceXY"] = scan.reference_xy[:]
    cnc.project_grid = dict(id=scan.map_id, setupId=cycle["setupId"], datumId=datum["id"],
                            packageId=cycle["packageId"], thicknessMm=cycle["thicknessMm"],
                            xyOffset=scan.offset[:2], reference=scan.reference_xy[:],
                            area=deepcopy(scan.area), columns=scan.columns, rows=scan.rows,
                            samples=deepcopy(scan.samples))
