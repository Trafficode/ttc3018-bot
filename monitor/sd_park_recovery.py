"""Recover a witnessed SD tool stop after a hardware reset. Never move an axis."""

import json
import logging
import math
import secrets
import time
from pathlib import Path

from monitor.compensation import live_offset
from monitor.pass_motion import IDENTITY_SETTINGS, controller_identity


ZERO = [0., 0., 0.]
TOLERANCE = .002


def xyz(value):
    return (isinstance(value, (tuple, list)) and len(value) == 3
            and all(type(v) in (int, float) and math.isfinite(v) for v in value))


def same(a, b):
    return xyz(a) and xyz(b) and all(abs(x-y) <= TOLERANCE for x, y in zip(a, b))


def known(identity):
    return (isinstance(identity, list) and len(identity) == len(IDENTITY_SETTINGS) + 2
            and all(isinstance(s, str) and s for s in identity)
            and identity[0].startswith("[VER:") and identity[1].startswith("[OPT:"))


class ParkRecovery:
    """An offline witness, a separate G54 confirmation, then the ordinary SD start."""

    def __init__(self, sd):
        self.sd = sd
        self.cnc = sd.cnc
        self.legacy_identity = None
        # Older SD journals have a separate, pre-cut record of the same controller.
        if sd.data and sd.active() and "controllerIdentity" not in sd.data:
            path = getattr(self.cnc.pass_motion, "path", None)
            if isinstance(path, Path):
                try:
                    record = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(record, dict) and known(record.get("controller")):
                        self.legacy_identity = record["controller"]
                except (ValueError, OSError):
                    pass

    def identity(self):
        value = controller_identity(self.cnc.info)
        return value if known(value) else None

    def _boundary(self):
        sd, data = self.sd, self.sd.data
        cycle = data["cycle"]
        if (cycle.get("stage") != "isolation" or cycle.get("delivery") != "sd"
                or cycle.get("measureOnly") or sd.reset or sd.fault or data.get("fileFault")
                or not data.get("retry") or not xyz(data.get("offset"))
                or not (data.get("receipt") or {}).get("mapId")
                or not known(data.get("controllerIdentity", self.legacy_identity))):
            return None
        witness = data.get("parkWitness")
        finished = data["finished"]
        if witness:
            index = witness["index"]
        elif sd.phase == "running":
            index = finished
        elif sd.phase == "waiting" or (sd.phase == "reconnecting" and data.get("reconnectFrom") == "waiting"):
            index = finished - 1
        else:
            return None
        if not 0 <= index < len(data["passes"]) - 1 or finished not in (index, index + 1):
            return None
        piece, following = data["passes"][index:index + 2]
        end = piece["end"]
        if (not following["stop"] or piece.get("toolChange") or not xyz(end)
                or end[:2] != [0, 0] or not 1 <= end[2] <= 3 or not same(end, data.get("park"))
                or following["number"] != piece.get("lastNumber", piece["number"]) + 1
                or (finished == index and data.get("seenFile") != piece["name"])
                or (finished == index + 1 and not data.get("lastConfirmedAt"))):
            return None
        return {"index": index, "file": piece["name"], "nextFile": following["name"],
                "first": piece["number"], "last": piece.get("lastNumber", piece["number"]),
                "next": following["number"], "position": end, "mapId": data["receipt"]["mapId"]}

    def status(self):
        sd, cnc = self.sd, self.cnc
        boundary = self._boundary()
        if not boundary:
            return None
        witness = sd.data.get("parkWitness")
        if not witness:
            return {**boundary, "mode": "mark"} if cnc.port is None else None
        if any(witness.get(k) != v for k, v in boundary.items()):
            return None
        if cnc.port is None:
            return {**boundary, "mode": "pending" if witness.get("write") else "marked"}
        if sd.phase not in ("review", "waiting") or sd.can_confirm_pass():
            return None
        report = cnc.report or {}
        if (cnc.transport != "wifi" or cnc.report_time is None or time.monotonic() - cnc.report_time >= 2
                or report.get("state") != "Idle" or report.get("sdFile") or report.get("probe_triggered") is not False
                or report.get("MPos") != ZERO or not xyz(report.get("position"))):
            return None
        mode = "verify" if witness.get("write") else "restore"
        if mode == "restore" and not (same(cnc.offset, sd.data["offset"]) or same(cnc.offset, ZERO)):
            return None
        return {**boundary, "mode": mode, "witnessId": witness["id"]}

    def command(self, action, payload):
        sd, cnc = self.sd, self.cnc
        sd.check_request(payload)
        plan = self.status()
        if (not plan or any(payload.get(k) != plan[k] for k in ("file", "nextFile", "mode", "mapId"))
                or any(payload.get(k) is not True for k in ("fileComplete", "xyVerified", "gapVerified"))
                or sd.data != cnc.journal.restore_sd() or cnc.journal_error
                or cnc.jobs.active() or cnc.last_probe.active() or cnc.calibration.runner.active()
                or cnc.isolation_recovery or (cnc.project_cycle.record or {}).get("id") != sd.data["cycle"]["id"]):
            raise ValueError("Stan postoju zmienił się lub brakuje potwierdzeń. Sprawdź etap SD.")
        if action == "project_sd_mark_park" and plan["mode"] == "mark":
            witness = {**plan, "id": secrets.token_hex(16), "at": time.time()}
            sd.save(parkWitness=witness, controllerIdentity=sd.data.get("controllerIdentity", self.legacy_identity))
            logging.info("CNC SD operator witnessed offline park: file=%s next=%s", plan["file"], plan["nextFile"])
            return sd.status()
        if (action != "project_sd_restore_park" or plan["mode"] not in ("restore", "verify")
                or payload.get("witnessId") != plan["witnessId"]):
            raise ValueError("Brak bieżącego potwierdzenia postoju.")
        self._restore(plan)
        return sd.status()

    def _idle(self):
        cnc = self.cnc
        cnc._status()
        report = cnc.report
        if (self.sd.reset or self.sd.fault or report["state"] != "Idle" or report.get("sdFile")
                or report["probe_triggered"] is not False or report.get("MPos") != ZERO):
            raise ValueError("Wymagany postój po resecie bez ruchu osi, aktywnego pliku i styku sondy.")

    def _coordinates(self):
        cnc = self.cnc
        modal = cnc._line("$G")
        if not any(line.startswith("[GC:") and line.endswith("]") and
                   {"G54", "G21", "G90", "G94", "M5"}.issubset(line[4:-1].split()) for line in modal):
            raise ValueError("Wymagane G54, G21, G90, G94 i wyłączone wrzeciono.")
        lines = cnc._line("$#")
        offset = live_offset(lines)
        g54 = [float(v) for v in next(line[5:-1] for line in lines if line.startswith("[G54:")).split(",")]
        g92 = [float(v) for v in next(line[5:-1] for line in lines if line.startswith("[G92:")).split(",")]
        if not same(g92, ZERO) or not same(offset, g54):
            raise ValueError("Aktywna korekta G92 lub długości narzędzia. Nie odtworzono pozycji.")
        return offset

    def _restore(self, plan):
        sd, cnc = self.sd, self.cnc
        data = sd.data
        self._idle()
        info = cnc._line("$I") + cnc._line("$$")
        if (controller_identity(info) != data["controllerIdentity"]
                or not {"$6=1", "$13=0", "$32=0"}.issubset(info)
                or not any(line.startswith("$30=") and float(line[4:]) == 1000 for line in info)):
            raise ValueError("Sterownik lub ustawienia osi nie odpowiadają zapisowi SD.")
        pos = plan["position"]
        expected = [0., 0., -pos[2]]
        witness = data["parkWitness"]
        if not witness.get("write"):
            before = self._coordinates()
            self._idle()
            if (not same(before, cnc.offset) or not same(cnc.report["position"], [-v for v in before])
                    or not (same(before, data["offset"]) or same(before, ZERO))):
                raise ValueError("Nieoczekiwane współrzędne po resecie. Sprawdź położenie maszyny.")
            # Record intent before the only write. After any lost acknowledgement,
            # even a new operator request can only verify, never repeat the write.
            witness = {**witness, "write": {"at": time.time(), "before": before}}
            sd.change("review", "Sprawdź odczyt G54 po odtworzeniu pozycji.", parkWitness=witness,
                      retryFile=None, reviewFile=None)
            logging.info("CNC SD operator restoring G54 at park: file=%s position=%s", plan["file"], pos)
            cnc.offset = None
            cnc._line(f"G10L20P1X0Y0Z{pos[2]:.4f}")
        actual = self._coordinates()
        self._idle()
        if not (same(actual, expected) and same(cnc.offset, actual) and same(cnc.report["position"], pos)):
            raise ValueError("Brak zgodnego odczytu G54 i pozycji postoju. Sprawdź ponownie, bez ruchu osi.")
        event = {**witness, "oldOffset": data["offset"], "newOffset": actual, "verifiedAt": time.time()}
        receipt = {**data["receipt"], "xyOffset": actual[:2]}
        sd.change("waiting", finished=plan["index"] + 1, lastConfirmedAt=event["verifiedAt"],
                  receipt=receipt, offset=actual, parkWitness=None, reconnectFrom=None,
                  reviewFile=None, retryFile=None, finishSignal=None, seenFile=None,
                  parkRecoveries=[*data.get("parkRecoveries", []), event])
        # Only the already compensated, persisted files may be used. The live
        # surface from the old coordinate frame cannot authorize another job.
        sd.restored = True
        sd.continuing = False
        sd.percent = None
        cnc.info = info
        cnc.surface.invalidate("Odtworzono pozycję postoju po resecie sterownika.")
        cnc.project_datum = {"id": data["cycle"]["datumId"], "setupId": data["cycle"]["setupId"],
                             "offset": actual[:2]}
        logging.info("CNC SD verified park: file=%s waiting for operator start of %s",
                     plan["file"], plan["nextFile"])
