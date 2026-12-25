"""Export independent, compensated PCB passes and send them to the DLC32."""

import http.client
import json
import secrets

from monitor.jobs import WORD, parse_program
from monitor.milling_time import sd_timing
from monitor.pass_parking import parking, tool_change_height
from monitor.profiles import shared_motion


def build_passes(source, execution, surface, travel, profile, *, info=()):
    """Split at operator stops. Each file has its own modes, spindle and end."""
    if "v_outline_start" in source:
        raise ValueError("Tryb SD wymaga oddzielnego etapu Obrys. Wyłącz obrys frezem V w Ścieżkach.")
    parked, _, clearance = parking(surface, travel, (0, 0))
    lines = execution["lines"]
    first_by_source = {}
    for index, line in enumerate(lines):
        first_by_source.setdefault(line["source_line"], index)
    mechanical = (source.get("pcb_flow") or {}).get("kind") in ("drilling", "outline")
    starts = None if mechanical else source.get("pass_starts")
    starts = starts or [{"index": 0, "number": 1, "stop": False}]
    last_number = starts[-1]["number"]
    starts = [mark for index, mark in enumerate(starts) if index == 0 or mark["stop"]]
    boundaries = [0]
    for mark in starts[1:]:
        boundary = first_by_source.get(source["lines"][mark["index"]]["source_line"])
        if boundary is None or boundary <= boundaries[-1]:
            raise ValueError("Brak jednoznacznej granicy przejazdu SD.")
        boundaries.append(boundary)
    boundaries.append(len(lines))
    motion = shared_motion(profile) if not mechanical and source.get("cam_profile") else {}
    spindle = None
    result = []
    for index, mark in enumerate(starts):
        chunk = [line["code"] for line in lines[boundaries[index]:boundaries[index + 1]]]
        body = [code for code in chunk if code not in ("M2", "M30")]
        if not body:
            raise ValueError("Pusty przejazd SD.")
        prefix = ["G21G90G94G54", "M5", f"G0Z{clearance:.4f}"]
        if spindle and not body[0].startswith("M3"):
            prefix.extend([spindle, "G4P2"])
        for code in body:
            if code.startswith("M3S"):
                spindle = code
            elif code == "M5":
                spindle = None
        final_file = index + 1 == len(starts)
        destination = "X0Y0"
        final_park = parked
        if final_file and (source.get("pcb_flow") or {}).get("projectSetupId") and surface.reference_xy:
            # Only the last file returns to the fixed tool-change pad.
            # SD start and intermediate pause/recovery still use X0 Y0.
            x, y = surface.reference_xy
            destination = f"X{x:.4f}Y{y:.4f}"
            final_park, _, _ = parking(surface, travel, (x, y))
        end_z = tool_change_height(final_park) if final_file else parked
        tail = [f"G0Z{clearance:.4f}", "M5",
                f"G1{destination}F{travel['xy_feed_mm_min']:g}", f"G0Z{end_z:.4f}", "M30"]
        name = f"{secrets.token_hex(4).upper()}.NC"
        content = "\n".join([*prefix, *body, *tail]) + "\n"
        parsed = parse_program(
            name, content, generated_z_feed=execution.get("isolation_rapid_z")
        )
        end = {axis: float(value) for line in parsed["lines"]
               for axis, value in WORD.findall(line["code"]) if axis in "XYZ"}
        end_pass = starts[index + 1]["number"] - 1 if index + 1 < len(starts) else last_number
        result.append({"name": name, "number": mark["number"], "lastNumber": end_pass, "stop": bool(mark["stop"]),
                       "timeByReadOffset": sd_timing(parsed, parked, motion, info),
                       "end": [end[axis] for axis in "XYZ"],
                       "content": content, "commands": len(parsed["lines"]),
                       "motion": motion, "toolChange": final_file})
    return result, [0, 0, parked], clearance


def upload_pass(host, filename, content):
    """Use Makerbase's SD upload handler, with the exact-size field before the file."""
    data = content.encode("ascii")
    boundary = secrets.token_hex(16)
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="path"\r\n\r\n/\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="{filename}S"\r\n\r\n'
        f'{len(data)}\r\n--{boundary}\r\n'
        f'Content-Disposition: form-data; name="myfiles"; filename="{filename}"\r\n'
        'Content-Type: application/octet-stream\r\n\r\n'
    ).encode("ascii") + data + f"\r\n--{boundary}--\r\n".encode("ascii")
    connection = http.client.HTTPConnection(host, timeout=8)
    try:
        connection.request("POST", "/upload", body,
                           {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"Wgrywanie na kartę SD zwróciło HTTP {response.status}.")
        raw = response.read(256 * 1024 + 1)
        if len(raw) > 256 * 1024:
            raise ValueError("Odpowiedź karty SD przekracza limit.")
        result = json.loads(raw)
        if not isinstance(result, dict) or result.get("status") != "Ok":
            raise ValueError("Sterownik zgłosił błąd zapisu na karcie SD.")
        if not any(isinstance(item.get("name"), str)
                   and item["name"].lstrip("/").casefold() == filename.casefold()
                   and item.get("size") != "-1" for item in result.get("files", [])
                   if isinstance(item, dict)):
            raise ValueError("Sterownik nie potwierdził obecności pliku na karcie SD.")
    finally:
        connection.close()
