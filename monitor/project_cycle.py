"""The station runs one operator-approved PCB tool cycle."""
import copy
import secrets
import time

from monitor.pass_parking import remember_tool_change
from monitor.project_grid import require_grid, save_grid, at_reference, WRONG_POINT


class ProjectCycle:
    def __init__(self):
        self.record = None
        self.probe = None
        self.lowering = None

    def active(self):
        return bool(self.record and self.record["active"])

    def status(self):
        return copy.deepcopy(self.record)

    def reserve(self, setup_id, stage, datum_id, position, measure_only=False, *, auto_resume=False, delivery="stream"):
        if self.active():
            raise ValueError("Etap PCB jest już aktywny.")
        self.record = {"id": secrets.token_hex(16), "setupId": setup_id,
            "stage": stage, "datumId": datum_id, "position": list(position),
            "phase": "preparing", "active": True, "error": None,
                       "measureOnly": measure_only, "autoResume": auto_resume}
        if delivery == "sd":
            self.record["delivery"] = delivery
        self.probe = None
        self.lowering = None
        return {"cycle": self.status()}

    def fail(self, error, phase="failed"):
        if self.record:
            self.record.update(active=False, phase=phase, error=str(error))

    def stop(self, cnc):
        if not self.active():
            return
        phase = self.record["phase"]
        if phase == "tool_lowering":
            return self.cancel_tool_lowering(cnc, "Zjazd narzędzia przerwany.", "stopped")
        self.fail("Etap przerwany przez operatora.", "stopped")
        if self.probe and self.probe.active():
            self.probe.cancel()
        elif phase == "cutting" and cnc.jobs.active():
            cnc.jobs.control("stop", cnc.jobs.job_id)

    def require_active(self):
        if not self.active():
            raise ValueError("Etap PCB jest już zakończony lub przerwany.")

    def start_tool_lowering(self, position, offset, probe_options, bounds):
        sent = time.monotonic()
        self.lowering = {"sent": sent, "deadline": sent + 30, "offset": offset[:],
                         "position": position, "probe": probe_options, "bounds": bounds}
        self.record["phase"] = "tool_lowering"

    def cancel_tool_lowering(self, cnc, error, phase="failed"):
        self.fail(error, phase)
        if cnc.port is not None:
            try:
                cnc.port.write(b"\x85")
            except OSError as cause:
                cnc._close(str(cause), link_failure=True)

    def tick_tool_lowering(self, cnc):
        report = cnc.report or {}
        task = self.lowering
        if time.monotonic() >= task["deadline"]:
            self.cancel_tool_lowering(cnc, "Nie potwierdzono położenia po zjeździe Z.")
        elif cnc.report_time is not None and cnc.report_time > task["sent"]:
            datum = cnc.project_datum or {}
            if (datum.get("id") != self.record["datumId"] or report.get("probe_triggered")
                    or report.get("sdFile") or not cnc.sd.near(cnc.offset, task["offset"], .002)
                    or report.get("state") not in ("Idle", "Jog")):
                self.cancel_tool_lowering(cnc, "Stan CNC zmienił się podczas zjazdu Z.")
            elif report["state"] == "Idle" and cnc.sd.near(report.get("position"), task["position"]):
                position = report["position"][:]
                self.record["position"] = position
                try:
                    self.start_probe(cnc, {**task["probe"], "position": position}, task["bounds"])
                except Exception as error:
                    self.fail(error)
                    if isinstance(error, (RuntimeError, OSError)):
                        cnc._close(str(error), link_failure=isinstance(error, OSError))

    def begin_probe(self, cnc, payload, bounds=None):
        self.require_active()
        cnc.calibration.invalidate_repeat("Rozpoczęto pomiar Z projektu.")
        stage = self.record["stage"]
        current = cnc.status()
        revision = {key: payload[key] for key in ("probe_settings_revision",) if key in payload}
        mechanical = stage in ("drilling", "outline")
        standalone = bounds is not None
        if not standalone:
            program = cnc.jobs.program
            bounds = program["bounds_mm"]
            flow = program.get("pcb_flow", {})
        area = {axis: bounds[axis][:] for axis in ("X", "Y")}
        if stage == "cleanup" and not standalone:
            area = flow["probeArea"]
        if mechanical:
            if standalone or self.record["measureOnly"]:
                raise ValueError("Mapę Z można mierzyć wyłącznie w etapie Ścieżki.")
            grid = require_grid(cnc, self.record["setupId"], self.record["packageId"],
                                self.record["thicknessMm"], self.record["baseMapId"], bounds)
            area, columns, rows = grid["area"], grid["columns"], grid["rows"]
        else:
            if self.record.get("buildGrid"):
                area = self.record["gridArea"]
            columns = payload.get("columns", 5)
            rows = payload.get("rows", 5)
            if not all(type(n) is int and 3 <= n <= 11 for n in (columns, rows)):
                raise ValueError("Mapa PCB wymaga 3–11 punktów na każdej osi.")
        options = {**revision, "confirmed": True, "position": current["position"],
                   "job_id": cnc.jobs.job_id, "columns": columns, "rows": rows,
                   "area": area, "below": .4,
                   "distance": payload.get("distance", 10),
                   "perimeterOnly": False, "mechanical": mechanical}
        probe_bounds = bounds if standalone else None
        if stage == "cleanup" and not standalone and payload.get("reuseMapId"):
            options["reuseMapId"] = payload["reuseMapId"]
        if "tool_change_id" in payload:
            cnc.lower_project_tool(payload["tool_change_id"], options, probe_bounds)
        else:
            self.start_probe(cnc, options, probe_bounds)

    def start_probe(self, cnc, options, bounds):
        if self.record.get("buildGrid") or options.get("mechanical"):
            if not at_reference(cnc.report["position"]):
                raise ValueError(WRONG_POINT)
        if self.record.get("buildGrid"):
            cnc.project_grid = None
        if options.get("reuseMapId"):
            if (self.record["stage"] != "cleanup" or self.record["measureOnly"]
                    or not cnc.surface.valid or cnc.surface.map_id != options["reuseMapId"]
                    or cnc.surface.job_id != cnc.jobs.job_id or cnc.surface.state != "completed"):
                raise ValueError("Mapa Z zmieniła się przed startem czyszczenia.")
            self.record["reusedMapId"] = cnc.surface.map_id
        elif bounds is not None:
            cnc.surface.start(cnc, options, standalone_bounds=bounds,
                              standalone_outline=self.record["stage"] == "outline",
                              recoverable_miss=True)
            cnc.last_probe = cnc.surface
        else:
            cnc.action("surface_start", options, project_cycle=True)
        self.probe = cnc.surface
        self.lowering = None
        if cnc.project_datum:
            cnc.project_datum.pop("toolChange", None)
        self.record.update(phase="probing", jobId=cnc.jobs.job_id)

    def tick(self, cnc):
        if not self.active():
            return
        phase = self.record["phase"]
        if phase == "tool_lowering":
            self.tick_tool_lowering(cnc)
        elif phase == "probing" and self.probe and not self.probe.active():
            try:
                self.require_active()
                if self.probe.state != "completed":
                    raise ValueError(self.probe.error or "Pomiar Z nie został ukończony.")
                if self.record.get("buildGrid"):
                    save_grid(cnc, self.record)
                if self.record["measureOnly"]:
                    if self.record.get("recoveryMeasure"):
                        cnc.finish_recovery_measure()
                    self.fail("", "measured")
                    return
                if cnc.jobs.job_id != self.record["jobId"]:
                    raise ValueError("Program zmienił się po rozpoczęciu etapu.")
                options = {"confirmed": True, "job_id": cnc.jobs.job_id}
                if not cnc.surface.valid:
                    raise ValueError("Mapa Z jest nieaktualna.")
                datum = cnc.project_datum
                if not datum or datum["id"] != self.record["datumId"]:
                    raise ValueError("Zero X/Y projektu zmieniło się podczas pomiaru.")
                options["surface_map_id"] = cnc.surface.map_id
                cnc.action("job_start", options, project_cycle=True)
                datum.setdefault("referenceXY", cnc.surface.reference_xy[:])
                if self.record.get("delivery") != "sd":
                    self.record["phase"] = "cutting"
            except Exception as error:
                if self.record.get("delivery") == "sd" and cnc.sd.active():
                    cnc.sd.change("failed", str(error))
                else:
                    self.fail(error)
                if isinstance(error, RuntimeError):
                    cnc._close(str(error))
        elif phase == "cutting" and not cnc.jobs.active():
            target = (cnc.jobs.execution or {}).get("tool_return")
            if cnc.jobs.state == "completed" and cnc.jobs.tool_returning and target and "travelZ" in target:
                remember_tool_change(cnc.project_datum, self.record["id"], target)
            self.fail(cnc.jobs.error or "", cnc.jobs.state)
