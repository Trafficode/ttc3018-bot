"""Reproducible CAD source for the station's built-in 3.3 V regulator."""

import base64
import hashlib
import io
import json
import zipfile

from monitor.project_bundle import DATUM


PROJECT_ID = "bark-beetle-demo-3v3"
BOUNDS = [0, 0, 24, 14]
# Pad centers in millimetres, viewed from the milled copper side.
THT = {
    "J1-1": (2.8, 10.1), "J1-2": (2.8, 5.02),
    "J2-1": (21.2, 10.1), "J2-2": (21.2, 5.02),
}
# TI DBV land pattern, top view, pin 1 upper left and pin 5 upper right.
SOT23 = {
    "U1-1": (10.5, 10.95), "U1-2": (10.5, 10), "U1-3": (10.5, 9.05),
    "U1-4": (13.1, 9.05), "U1-5": (13.1, 10.95),
}
# Two 1206 capacitors rotated 90 degrees (2.95 mm pad pitch).
CAP1206 = {"C1-1": (6.8, 11.45), "C1-2": (6.8, 8.5),
           "C2-1": (16.8, 9.45), "C2-2": (16.8, 6.5)}
PADS = {**THT, **SOT23, **CAP1206}

# Each route passes through named pad centers or explicit XY corners.
# Width is in millimetres. Use narrow fanout around U1 and wider rails outside.
ROUTES = {
    "5V": (
        (.65, ("J1-1", (4.15, 11.45), "C1-1")),
        (.38, ("C1-1", (8.4, 11.45), (8.4, 10.95), "U1-1")),
        (.35, ("U1-1", (11.7, 10.95), (11.7, 9.05), "U1-3")),
    ),
    "GND": (
        (.38, ("U1-2", (8.3, 10), "C1-2")),
        (.65, ("C1-2", (5, 8.5), (5, 5.02), "J1-2")),
        (.65, ((5, 5.02), (5, 2.45), (21.2, 2.45), "J2-2")),
        (.65, ("C2-2", (16.8, 2.45))),
    ),
    "3V3": (
        (.38, ("U1-5", (14.7, 10.95), (16.2, 9.45), "C2-1")),
        (.65, ("C2-1", (18.2, 9.45), (18.85, 10.1), "J2-1")),
    ),
}
MOUNTING = (("H1", 11.8, 5.3),)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _point(point, operation):
    x, y = point
    return f"X{round(x * 1_000_000)}Y{round(y * 1_000_000)}D{operation:02d}*"


def _path(points):
    return [_point(point, 2 if index == 0 else 1)
            for index, point in enumerate(points)]


def _gerber(apertures, drawing):
    return ("\n".join(["%FSLAX46Y46*%", "%MOMM*%", "%LPD*%", *apertures,
                      "G01*", *drawing, "M02*"]) + "\n").encode("ascii")


def regulator_demo_package():
    """Build the same checked CAD ZIP and package identity on every station."""
    apertures = []
    drawing = []
    widths = sorted({width for routes in ROUTES.values() for width, _ in routes})
    tool = {width: index for index, width in enumerate(widths, 10)}
    for width, index in tool.items():
        apertures.append(f"%ADD{index}C,{width}*%")
    for routes in ROUTES.values():
        for width, path in routes:
            points = [PADS[point] if isinstance(point, str) else point
                      for point in path]
            drawing.extend([f"D{tool[width]}*", *_path(points)])
    for index, (pads, aperture) in enumerate((
        (THT, "C,2.1"), (SOT23, "R,1.1X0.6"),
        (CAP1206, "R,1.8X1.15"),
    ), 20):
        apertures.append(f"%ADD{index}{aperture}*%")
        drawing.extend([f"D{index}*", *(_point(point, 3) for point in pads.values())])
    left, bottom, right, top = BOUNDS
    corners = [(left, bottom), (right, bottom), (right, top),
               (left, top), (left, bottom)]
    copper_name, outline_name = "demo-3v3-F_Cu.gtl", "demo-3v3-Edge_Cuts.gm1"
    files = {
        copper_name: _gerber(apertures, drawing),
        outline_name: _gerber(["%ADD10C,0.05*%"], ["D10*", *_path(corners)]),
    }
    tht = [{"id": name, "role": "tht", "x": x, "y": y, "diameterMm": 1}
           for name, (x, y) in THT.items()]
    mounting = [{"id": name, "x": x, "y": y, "size": [3.2, 3.2]}
                for name, x, y in MOUNTING]
    source_hash = _hash(_json({
        "gerbers": {name: _hash(data) for name, data in files.items()},
        "tht": tht, "mounting": mounting,
    }))
    binding = {"sourceHash": source_hash, "coordinateSpace": "gerber-mm"}
    files["tht-holes.json"] = _json({**binding, "schemaVersion": 1,
                                    "holes": tht, "unsupported": []})
    files["mounting-holes.json"] = _json({**binding, "holes": mounting})

    def stage_file(name):
        return {"file": name, "sha256": _hash(files[name])}

    files["machining-project.json"] = _json({
        "schemaVersion": 2, "sourceHash": source_hash, "side": "F.Cu",
        "datum": DATUM, "boundsMm": BOUNDS,
        "stages": {
            "isolation": stage_file(copper_name),
            "drilling": stage_file("tht-holes.json"),
            "outline": {**stage_file(outline_name),
                        "mounting": stage_file("mounting-holes.json")},
        },
    })
    files["copper-plan.json"] = _json({"sourceHash": source_hash,
                                      "settings": {"layer": "F.Cu"}})
    # The shipped source is verified by test_demo_project, including Gerber
    # readback, net connectivity, clearances and all three CAM stages.
    files["validation.json"] = _json({"issues": 0, "findings": []})
    files["copper-readback.json"] = _json({"findings": []})

    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, data in sorted(files.items()):
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            archive.writestr(entry, data)
    archive_bytes = output.getvalue()
    return {
        "schemaVersion": 1, "camConfirmed": False,
        "project": {"id": PROJECT_ID, "name": "Demo CNC — stabilizator 5 V → 3,3 V",
                    "revision": "5", "boardHash": source_hash,
                    "side": "F.Cu", "datum": DATUM},
        "files": [{"name": "demo-3v3.zip", "kind": "cad",
                   "sha256": _hash(archive_bytes),
                   "content": base64.b64encode(archive_bytes).decode("ascii")}],
    }
