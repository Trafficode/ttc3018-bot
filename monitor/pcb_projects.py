# ---------------------------------------------------------------------------
# pcb_projects.py
# 2026-11-13
# - Independent stage attempts linked by one source, stock and X/Y setup.
# ---------------------------------------------------------------------------
"""Project preparation never connects USB, probes or starts machining."""

import copy
from datetime import datetime, timezone
import json
import logging
import math
from pathlib import Path
import secrets
import threading
import tempfile
import time

from monitor.cam import implementation_hashes, write_json
from monitor.compensation import live_offset
from monitor.library import HASH
from monitor.pcb_flow import number
from monitor.isolation import bounded, isolation_settings
from monitor.pcb_progress import require_pad_trim_acceptance
from monitor.project_bundle import bundle_summary
from monitor.project_estimate import ProjectEstimates
from monitor.project_grid import at_reference, require_grid, project_area, WRONG_POINT
from monitor.profiles import shared_motion

KINDS = ("isolation", "drilling", "outline")
V_STAGES = ("isolation", "cleanup")  # Includes archived CAM for readback only.
JOG_STEPS_MM = (.1, 1, 10, 20)
ACTIVE = ("running", "paused", "pausing", "draining", "resuming")


def check_cleanup_map(status, item, source, map_id):
    """Only the live map of the just-finished isolation job, never a saved grid."""
    job = status.get("job") or {}
    flow = job.get("pcb_flow") or {}
    datum = status.get("project_datum") or {}
    surface = status.get("surface_map") or {}
    area = surface.get("area") or {}
    bounds = item["report"]["boundsMm"]
    if (not map_id or surface.get("id") != map_id or not surface.get("valid")
            or surface.get("mechanical") or surface.get("perimeterOnly")
            or not job.get("id") or job.get("id") != surface.get("job_id")
            or job.get("state") != "completed" or flow.get("id") != source
            or flow.get("kind") != "isolation" or not datum.get("id")
            or flow.get("datumId") != datum["id"] or flow.get("projectSetupId") != datum.get("setupId")
            or surface.get("completed") != surface.get("total") or (surface.get("completed") or 0) < 9
            or any(not area.get(axis) or area[axis][0] > bounds[axis][0]
                   or area[axis][1] < bounds[axis][1] for axis in ("X", "Y"))):
        raise ValueError("Mapa Ścieżek jest niedostępna lub nie obejmuje czyszczenia. Zmierz Z ponownie.")


class PcbProjects:
    """Separate CAM attempts share a datum without a forced stage sequence."""

    def __init__(self, root, library, cam, profiles, progress, cnc):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.library, self.cam = library, cam
        self.profiles, self.progress, self.cnc = profiles, progress, cnc
        if self.progress is not None:
            self.progress.journal = getattr(cnc, "journal", None)
        self.lock = threading.RLock()
        self.preview_lock = threading.Lock()
        self.previews = {}
        self.estimates = ProjectEstimates()
        self.workspace_path = self.root / "panel" / "workspace.json"
        self.workspace = self.empty_workspace()
        try:
            self.workspace.update(json.loads(self.workspace_path.read_text("utf-8")))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            logging.exception("Cannot read the panel selection. Machine recovery is kept separately.")
            self.workspace = self.empty_workspace()
        self.workspace.pop("edgeMidpoints", None)
        self.workspace["delivery"] = "sd"
        # Never round a legacy distance up to a different manual move.
        manual = self.workspace["manual"]
        custom = manual.pop("customStep", None)
        if manual.get("step") == "custom":
            manual["step"] = custom if custom in JOG_STEPS_MM else None
        # A checkpoint from an older release can predate the shared workspace.
        saved = getattr(cnc, "isolation_recovery", None)
        restored_stage = saved["stage"] if saved and saved["stage"] in KINDS else "isolation"
        if saved and (self.workspace["setupId"] != saved["datum"]["setupId"] or self.workspace["stage"] != restored_stage):
            setup = saved["datum"]["setupId"]
            flow = saved["program"]["pcb_flow"]
            previous = self.workspace if self.workspace["setupId"] == setup else self.empty_workspace()
            self.workspace = {**previous, "setupId":setup, "packageId":flow["packageId"],
                              "stage":restored_stage, "revision":secrets.token_hex(16)}
            try:
                self.workspace["thicknessMm"] = self.read(setup)["thicknessMm"]
            except (ValueError, KeyError, OSError):
                pass
            self.save_workspace(self.workspace)
        # Keep archived stages and the recovery record intact. Only the
        # selectable preparation stage changes when opening an old workspace.
        if self.workspace["stage"] == "cleanup":
            self.save_workspace({**self.workspace, "stage": "isolation", "revision": secrets.token_hex(16)})

    @staticmethod
    def empty_workspace():
        return {"revision": secrets.token_hex(16), "setupId": None, "packageId": None,
                "stage": "isolation", "thicknessMm": None, "profiles": {},
                "overcutMm": 0,
                "columns": 5, "rows": 5, "overlap": 0, "delivery": "sd",
                "manual": {"step": .1, "feed": 300, "power": 300, "probeDistance": 1}}

    def save_workspace(self, workspace):
        self.workspace_path.parent.mkdir(mode=0o700, exist_ok=True)
        write_json(self.workspace_path, workspace)
        self.workspace = workspace

    def workspace_status(self):
        with self.lock:
            return copy.deepcopy(self.workspace)

    def select_package(self, current, package_id):
        if not isinstance(package_id, str) or not HASH.fullmatch(package_id):
            raise ValueError("Niepoprawny identyfikator projektu.")
        self.library.get(package_id)
        directory = self.workspace_path.parent
        if current["packageId"]:
            write_json(directory / (current["packageId"]+".json"), current)
        try:
            previous = json.loads((directory / (package_id+".json")).read_text("utf-8"))
            if previous["packageId"] != package_id or (
                    previous["setupId"] is not None and
                    self.read(previous["setupId"])["packageId"] != package_id):
                raise ValueError("Niespójne ustawienie projektu.")
        except FileNotFoundError:
            previous = {**self.empty_workspace(), "packageId":package_id}
        previous.pop("edgeMidpoints", None)
        previous["delivery"] = "sd"
        if previous["setupId"] is None:
            previous["setupId"] = self.create_setup({"packageId":package_id})["id"]
        if previous.get("stage") == "cleanup":
            previous["stage"] = "isolation"
        return {**self.empty_workspace(), **previous, "manual":current["manual"]}

    def update_workspace(self, payload):
        """One compare-and-swap per explicit edit. Opening a page only reads."""
        with self.lock, self.cam.lock, self.cnc.lock:
            current = self.workspace
            if payload.get("revision") != current["revision"]:
                raise ValueError("Inny panel zmienił przygotowanie. Sprawdź aktualne wartości.")
            status = self.cnc.status()
            if ((status.get("project_cycle") or {}).get("active") or status["job"]["state"] in ACTIVE
                    or status["z_probe"]["active"] or ((status.get("calibration") or {}).get("job") or {}).get("state") in ACTIVE
                    or self.cam.current):
                raise ValueError("Poczekaj na zakończenie aktywnego etapu.")
            patch = payload.get("changes")
            fields = {"packageId", "newStock", "closeProject", "stage", "thicknessMm", "overcutMm",
                      "profileId", "profileStage", "columns", "rows", "delivery", "manual"}
            if not isinstance(patch, dict) or not patch or patch.keys() - fields:
                raise ValueError("Niepoprawne ustawienia panelu.")
            if "profileStage" in patch and (set(patch) != {"profileStage", "profileId"}
                                             or patch["profileStage"] not in KINDS):
                raise ValueError("Wybierz etap i profil.")
            updated = copy.deepcopy(current)
            if status.get("project_recovery") and "manual" not in patch:
                raise ValueError("Dokończ zapisany etap lub zamknij zapis wznowienia.")
            if "manual" in patch:
                manual = patch["manual"]
                if len(patch) != 1 or not isinstance(manual, dict) or not manual or manual.keys() - current["manual"].keys():
                    raise ValueError("Niepoprawne nastawy ręczne.")
                if "step" in manual and (isinstance(manual["step"], bool)
                                         or manual["step"] not in JOG_STEPS_MM):
                    raise ValueError("Niepoprawny krok.")
                for key, low, high in (("feed", 1, 300), ("power", 1, 1000),
                                       ("probeDistance", .1, 10)):
                    if key in manual:
                        number(manual, key, low, high)
                if "power" in manual and not float(manual["power"]).is_integer():
                    raise ValueError("Moc wrzeciona musi być całkowita.")
                updated["manual"].update(manual)
            elif "packageId" in patch:
                if len(patch) != 1:
                    raise ValueError("Wybierz najpierw projekt.")
                if patch["packageId"] != current["packageId"]:
                    updated = self.select_package(current, patch["packageId"])
            elif not current["setupId"]:
                raise ValueError("Wybierz projekt.")
            elif "closeProject" in patch or "newStock" in patch:
                action = "closeProject" if "closeProject" in patch else "newStock"
                if len(patch) != 1 or patch[action] is not True:
                    raise ValueError("Niepoprawna akcja projektu.")
                if ((status.get("project_sd") or {}).get("active")
                        or ((status.get("calibration") or {}).get("cycle") or {}).get("active")):
                    raise ValueError("Poczekaj na zakończenie aktywnego etapu.")
                if status.get("connected") and (not status.get("fresh") or status.get("state") != "Idle"):
                    raise ValueError("Poczekaj, aż frezarka będzie bezczynna.")
                if action == "closeProject":
                    # Preserve the board history. On reopening, reuse only the
                    # per-project presets and create a fresh board setup.
                    saved = {**current, "setupId": None, "stage": "isolation"}
                    write_json(self.workspace_path.parent / (current["packageId"] + ".json"), saved)
                    updated = {**self.empty_workspace(), "manual": current["manual"]}
                else:
                    run = self.create_setup({"packageId": current["packageId"]})
                    updated.update(setupId=run["id"], stage="isolation")
            else:
                stage = patch.get("stage", current["stage"])
                if stage not in KINDS:
                    raise ValueError("Nieznany etap.")
                if "profileId" in patch:
                    # The dashboard can change a tool without navigating away
                    # from the operator's current preparation or recovery step.
                    stage = patch.get("profileStage", stage)
                    identity = patch["profileId"]
                    choices = (self.cnc.calibration.profiles.status()["profiles"] if stage == "isolation"
                               else self.profiles.status()["profiles"])
                    if not any(row["id"] == identity and row.get("kind", stage) in (stage, "legacy") for row in choices):
                        raise ValueError("Nieznany profil narzędzia.")
                    updated["profiles"][stage] = identity
                if "overcutMm" in patch:
                    bounded(patch["overcutMm"], 0, 1)
                for key in ("columns", "rows"):
                    if key in patch and (type(patch[key]) is not int or not 3 <= patch[key] <= 11):
                        raise ValueError("Siatka PCB wymaga 3–11 punktów.")
                if "delivery" in patch and patch["delivery"] != "sd":
                    raise ValueError("Nieobsługiwany sposób wykonania etapu.")
                if patch.get("thicknessMm") is not None:
                    number(patch, "thicknessMm", .3, 3)
                if "thicknessMm" in patch and patch["thicknessMm"] != current["thicknessMm"]:
                    if self.read(current["setupId"])["thicknessMm"] is not None:
                        updated["setupId"] = self.create_setup({"packageId": current["packageId"]})["id"]
                updated.update({k:v for k,v in patch.items() if k not in ("profileId", "profileStage")})
            if updated != current:
                if any(updated.get(k) != current.get(k) for k in (
                        "packageId", "setupId", "thicknessMm", "columns", "rows")):
                    self.cnc.project_grid = None
                updated["revision"] = secrets.token_hex(16)
                self.save_workspace(updated)
                self.cnc.command_revision = secrets.token_hex(16)
            return self.workspace_status()

    def panel_request(self, operation, payload):
        """Check the same selection and command version under the sender lock."""
        with self.lock, self.cam.lock, self.cnc.lock:
            if operation == "session":
                return self.update_workspace(payload)
            if payload.get("stage") == "cleanup" or "cleanup" in payload or "reuseMapId" in payload:
                raise ValueError("Nieobsługiwany etap projektu PCB.")
            if (operation in ("measure", "execute") and self.workspace.get("setupId")
                    and self.workspace["setupId"] == payload.get("setupId")
                    and payload.get("stage") != self.workspace["stage"]):
                raise ValueError("Projekt lub etap zmienił się na innym panelu.")
            if "workspace_revision" in payload or getattr(self.cnc, "transport", None) == "wifi":
                selected = self.workspace
                if (payload.get("workspace_revision") != selected["revision"]
                    or payload.get("setupId") != selected["setupId"]
                    or payload.get("stage", selected["stage"]) != selected["stage"]):
                    raise ValueError("Projekt lub etap zmienił się na innym panelu.")
                self.cnc.claim_command(payload.get("command_revision"))
            if operation in ("execute", "measure"):
                return self.execute(payload, operation == "measure")
            return {"xy": self.set_xy, "setup": self.create_setup, "prepare": self.prepare,
                    "load": self.load}[operation](payload)

    def preview(self, package_id):
        """Source layout has no tool, thickness, CAM-job or CNC dependency."""
        from monitor.cam_geometry import mechanical_preview
        with self.preview_lock:
            if package_id in self.previews:
                return copy.deepcopy(self.previews[package_id])
            package = self.library.get(package_id)
            cad = [file for file in package["files"] if file["kind"] == "cad"]
            if len(cad) != 1:
                raise ValueError("Projekt musi zawierać jedną paczkę PCB.")
            _, data = self.library.file(package_id, cad[0]["name"])
            summary = bundle_summary(data, package["project"])
            with tempfile.TemporaryDirectory() as directory:
                report, geometry = mechanical_preview(data, package["project"], 3, Path(directory))
            matrix = report["transform"]["matrix"]
            geometry["holes"] = [{"point": [matrix[0]*h["x"]+matrix[4], matrix[3]*h["y"]+matrix[5]], "diameterMm": h["diameterMm"]} for h in summary.get("holes", [])]
            geometry["mountingHoles"] = [
                {"point": [matrix[0]*hole["x"]+matrix[4],
                           matrix[3]*hole["y"]+matrix[5]],
                 "diameterMm": hole["size"][0]}
                for hole in summary.get("mounting", ())
                if hole["size"][0] == hole["size"][1]
            ]
            if len(self.previews) >= 20:
                self.previews.clear()
            self.previews[package_id] = geometry
            return copy.deepcopy(geometry)

    def execute(self, payload, measure_only=False):
        """PCB production always requires the separate SD start approval."""
        if measure_only:
            if "delivery" in payload:
                raise ValueError("Sam pomiar nie uruchamia obróbki.")
        elif payload.get("delivery", "sd") != "sd":
            raise ValueError("Obróbka PCB jest dostępna wyłącznie z karty SD.")
        return self._reserve_cycle(payload, measure_only, None if measure_only else "sd")

    def _reserve_cycle(self, payload, measure_only, delivery):
        """Capture one explicit approval before asynchronous CAM preparation."""
        with self.lock, self.cam.lock, self.cnc.lock:
            run = self.read(payload.get("setupId"))
            stage = payload.get("stage")
            if stage not in KINDS or payload.get("confirmed") is not True or payload.get("fixed_probe") is not True:
                raise ValueError("Potwierdź etap, narzędzie i stałe podłączenie sondy.")
            mechanical = stage in ("drilling", "outline")
            if mechanical and (measure_only or payload.get("edgeMidpoints") or payload.get("forProject")):
                raise ValueError("Mapę Z można mierzyć wyłącznie w etapie Ścieżki.")
            shared = stage == "isolation" and (not measure_only or payload.get("forProject") is True)
            status = self.cnc.status()
            if delivery == "sd" and status.get("transport") != "wifi":
                raise ValueError("Tryb SD wymaga połączenia Wi-Fi ze sterownikiem.")
            if status.get("project_history_error"):
                raise ValueError(status["project_history_error"])
            if status.get("project_recovery"):
                raise ValueError("Otwórz zapisany etap, aby wznowić obróbkę.")
            if not status.get("connected") or not status.get("fresh") or status.get("state") != "Idle" or status.get("job", {}).get("state") in ACTIVE or status.get("z_probe", {}).get("active") or status.get("calibration", {}).get("job", {}).get("state") in ACTIVE:
                raise ValueError("Wykonanie etapu wymaga bezczynnej frezarki.")
            datum = status.get("project_datum") or {}
            if datum.get("setupId") != run["id"]:
                raise ValueError("Ustaw zero X/Y projektu.")
            position = payload.get("position")
            if not isinstance(position, list) or len(position) != 3 or not status.get("position") or any(type(v) not in (int, float) or not math.isfinite(v) or abs(v-p) > .002 for v, p in zip(position, status["position"])):
                raise ValueError("Pozycja zmieniła się. Potwierdź etap ponownie.")
            park = datum.get("toolChange")
            if park and position[2] > park["position"][2] - park["dropMm"] + .01:
                if not self.cnc.sd.near(position, park["position"]):
                    raise ValueError("Wróć do pozycji wymiany narzędzia przed pomiarem Z.")
                if payload.get("tool_change_id") != park["id"]:
                    raise ValueError("Rozpocznij pomiar z aktualnego panelu i potwierdź prześwit po wymianie narzędzia.")
            elif "tool_change_id" in payload:
                raise ValueError("Pozycja wymiany zmieniła się. Potwierdź start etapu ponownie.")
            if mechanical:
                require_grid(self.cnc, run["id"], run["packageId"], payload.get("thicknessMm"),
                             payload.get("baseMapId"))
            if (mechanical or shared) and not at_reference(position):
                raise ValueError(WRONG_POINT)
            reference = datum.get("referenceXY")
            if not measure_only and reference and any(
                abs(a-b) > .01 for a, b in zip(status["position"][:2], reference)
            ):
                raise ValueError("Wróć nad zapamiętany punkt wymiany narzędzia przed pomiarem Z.")
            if status.get("probe_triggered") is not False:
                raise ValueError("Przed pomiarem wejście sondy musi być rozwarte.")
            probe_settings = status.get("probe_settings") or {}
            if probe_settings.get("error") or ("probe_settings_revision" in payload and
                payload["probe_settings_revision"] != probe_settings.get("revision")):
                raise ValueError("Sprawdź ustawienia sondowania i potwierdź etap ponownie.")
            if shared and measure_only:
                number(payload, "thicknessMm", .3, 3)
                if run["thicknessMm"] is not None and payload["thicknessMm"] != run["thicknessMm"]:
                    raise ValueError("Grubość laminatu zmieniła się.")
            if not measure_only:
                number(payload, "thicknessMm", .3, 3)
                if stage == "isolation":
                    self.isolation_request(payload)
            result = self.cnc.project_cycle.reserve(run["id"], stage, datum["id"], position, measure_only,
                delivery=delivery)
            self.cnc.project_cycle.record.update(packageId=run["packageId"],
                thicknessMm=payload.get("thicknessMm"), baseMapId=payload.get("baseMapId") if mechanical else None,
                buildGrid=shared)
            request = {**copy.deepcopy(payload), "packageId": run["packageId"]}
            thread = threading.Thread(target=self._execute, args=(request, result["cycle"]["id"]), daemon=True)
            thread.start()
            return result

    def _execute(self, payload, cycle_id):
        """Acquire store→CAM→CNC locks; the serial worker never acquires stores."""
        deadline = time.monotonic()+200
        cycle = self.cnc.project_cycle
        attempted = False
        try:
            while time.monotonic() < deadline:
                with self.lock, self.cam.lock, self.cnc.lock:
                    if not cycle.active() or cycle.record["id"] != cycle_id:
                        return
                    status = self.cnc.status()
                    datum = status.get("project_datum") or {}
                    if datum.get("id") != cycle.record["datumId"] or not status.get("fresh") or status.get("state") != "Idle" or not status.get("position") or any(abs(a-b) > .002 for a, b in zip(status["position"], cycle.record["position"])):
                        raise ValueError("Pozycja, połączenie lub zero X/Y zmieniły się przed wykonaniem.")
                    run = self.read(payload["setupId"])
                    stage = payload["stage"]
                    if stage == "isolation" and "gridArea" not in cycle.record:
                        package = self.library.get(run["packageId"])
                        cad = next(file for file in package["files"] if file["kind"] == "cad")
                        _, data = self.library.file(package["id"], cad["name"])
                        box = bundle_summary(data, package["project"]).get("boundsMm")
                        if not box:
                            raise ValueError("Brak obszaru pomiaru PCB.")
                        board = [0, 0, box[2]-box[0], box[3]-box[1]]
                        cycle.record["gridArea"] = project_area(board)
                        if cycle.record["measureOnly"]:
                            bounds = {"X": [0, board[2]], "Y": [0, board[3]]}
                            cycle.record["phase"] = "loading"
                            cycle.begin_probe(self.cnc, payload, bounds)
                            return
                    current = self.state(run).get("stageStates", {}).get(stage, {})
                    isolation_changed = (stage == "isolation" and
                                         isolation_settings(current) != isolation_settings(payload))
                    if current.get("done") and not isolation_changed:
                        raise ValueError("Etap jest już wykonany. Wybierz następny etap.")
                    if not current or isolation_changed or current.get("stale") or current.get("state") in ("failed", "blocked", "interrupted") or current.get("profile", {}).get("fingerprint") != payload.get("fingerprint"):
                        if attempted:
                            findings = current.get("report", {}).get("checks", {}).get("findings", [])
                            raise ValueError(current.get("error") or (findings[0]["message"] if findings else "Etap nie przeszedł sprawdzenia geometrii."))
                        if not self.cam.current:
                            self.prepare(payload, cycle=True)
                            attempted = True
                    elif current.get("state") == "ready" and not self.cam.current:
                        try:
                            require_pad_trim_acceptance(self.cam.get(current["camId"]), payload)
                        except ValueError as error:
                            cycle.fail(error, "review")
                            return
                        cycle.record["phase"] = "loading"
                        self.load({**payload, "confirmedTool": True}, cycle=True)
                        if cycle.record.get("delivery") == "sd" and stage == "isolation":
                            if "v_outline_start" in self.cnc.jobs.program:
                                raise ValueError("Tryb SD wymaga oddzielnego etapu Obrys. Wyłącz obrys frezem V w Ścieżkach.")
                            shared_motion(self.cnc.calibration.profiles.active)
                        cycle.begin_probe(self.cnc, payload)
                        return
                    elif current.get("state") not in ("running", "ready"):
                        raise ValueError(current.get("error") or "Nie udało się przygotować etapu.")
                time.sleep(.2)
            raise ValueError("Przekroczono czas przygotowania etapu.")
        except Exception as error:
            with self.cnc.lock:
                if cycle.record and cycle.record["id"] == cycle_id and cycle.active():
                    cycle.fail(error)
                    if isinstance(error, RuntimeError):
                        self.cnc._close(str(error))

    def filename(self, identity):
        """Never accept client paths or symlink records."""
        if not isinstance(identity, str) or not HASH.fullmatch(identity):
            raise ValueError("Niepoprawny identyfikator przygotowania PCB.")
        filename = self.root / (identity + ".json")
        if filename.is_symlink():
            raise ValueError("Niedozwolony zapis przygotowania PCB.")
        return filename

    def read(self, identity):
        """Source packages remain immutable and independently hash-checked."""
        run = json.loads(self.filename(identity).read_text("utf-8"))
        if run.get("id") != identity:
            raise ValueError("Uszkodzony zapis przygotowania PCB.")
        self.library.get(run["packageId"])
        return run

    def state(self, run):
        """Derive completion and fresh-Z state from the real sender evidence."""
        with self.cam.lock:
            return self._state(run)

    def _state(self, run):
        """Progress readback shares the lock used by the legacy flow routes."""
        result = copy.deepcopy(run)
        status = self.cnc.status()
        datum = status.get("project_datum") or {}
        result["xyReady"] = bool(status.get("connected") and status.get("fresh")
                                 and datum.get("setupId") == run["id"])
        stages = {}
        for kind, identity in run["stages"].items():
            try:
                item = self.cam.get(identity)
                stage = {"camId": identity, "state": item["state"],
                         "error": item.get("error"),
                         "report": item.get("report", {})}
                if kind in V_STAGES:
                    stage.update(isolation_settings(item))
                stage["profile"] = item.get("profile") if kind in V_STAGES else item.get("processProfile", {}).get(
                        "profiles", {}).get(kind)
                stale = item.get("implementationHashes") != (
                    implementation_hashes())
                if item.get("processProfile"):
                    self.profiles.assert_snapshot(item["processProfile"])
                if kind == "cleanup":
                    stage.update(cleanup=item["cleanup"], baseCamId=item["baseCamId"])
                    stale = stale or item["baseCamId"] != run["stages"].get("isolation")
                if kind in V_STAGES:
                    available = self.cnc.calibration.profiles.status()[
                        "profiles"]
                    stale = stale or not any(p["fingerprint"] == item[
                        "profile"].get("fingerprint") for p in available)
                stage["stale"] = stale
                if item["state"] == "ready":
                    progress = self.progress.read(identity, status)
                    index = len(progress["completed"])
                    sequence = item["report"].get("sequence", [])
                    stage.update(index=index, total=len(sequence),
                                 done=index == len(sequence),
                                 operation=sequence[index] if index < len(
                                     sequence) else None,
                                 requiresReload=progress.get("requiresReload"))
                    loaded = progress.get("loaded") or {}
                    stage["loaded"] = bool(loaded.get("jobId")) and (
                        loaded.get("jobId") == status.get("job", {}).get("id")
                        and loaded.get("index") == index
                        and not progress.get("requiresReload"))
                    stage["loaded"] = stage["loaded"] and result["xyReady"] and (
                        (status.get("job", {}).get("pcb_flow") or {}).get("datumId") == datum.get("id"))
                    stage["zReady"] = bool(stage["loaded"] and status.get(
                        "connected") and status.get("fresh") and self.cnc.surface.valid and
                        self.cnc.surface.job_id == self.cnc.jobs.job_id and
                        (kind in V_STAGES or (status.get("project_grid") and
                         self.cnc.surface.inherited is self.cnc.project_grid)))
                stages[kind] = stage
            except (OSError, ValueError, KeyError) as error:
                stages[kind] = {"camId": identity, "state": "stale",
                                "stale": True, "error": str(error)}
        result["stageStates"] = stages
        return result

    def list(self, package_id):
        """Return bounded recent setups, without restoring machine evidence."""
        with self.lock:
            result = []
            for filename in self.root.glob("*.json"):
                try:
                    run = self.read(filename.stem)
                    if run["packageId"] == package_id:
                        result.append(self.state(run))
                except (OSError, ValueError, KeyError):
                    continue
            return sorted(result, key=lambda item: item["createdAt"],
                          reverse=True)[:20]

    def create_setup(self, payload):
        """Material metadata exists before thickness, CAM or any CNC action."""
        with self.lock:
            package = self.library.get(payload.get("packageId"))
            if len([file for file in package["files"] if file["kind"] == "cad"]) != 1:
                raise ValueError("Projekt musi zawierać jedną paczkę PCB.")
            if len(list(self.root.glob("*.json"))) >= 200:
                raise ValueError("Historia przygotowania PCB jest pełna.")
            run = {"id": secrets.token_hex(32), "packageId": package["id"],
                   "thicknessMm": None, "xyOffset": None,
                   "createdAt": datetime.now(timezone.utc).isoformat(), "stages": {}}
            write_json(self.filename(run["id"]), run)
            return self.state(run)

    def isolation_request(self, payload, profile=None):
        settings = isolation_settings(payload)
        if profile is None:
            profile = next((p for p in self.cnc.calibration.profiles.status()["profiles"]
                            if p["id"] == payload.get("profileId")), {})
        overlap = profile.get("isolation_overlap_percent")
        if overlap is not None and settings["isolationOverlapPercent"] != overlap:
            raise ValueError("Szerokość izolacji jest niezgodna z profilem frezu V.")
        return settings

    def prepare(self, payload, *, cycle=False):
        """Compute stages without disconnecting an idle controller."""
        with self.lock, self.cam.lock, self.cnc.lock:
            status = self.cnc.status()
            if getattr(self.cnc, "project_cycle", None) and self.cnc.project_cycle.active() and not cycle:
                raise ValueError("Poczekaj na zakończenie aktywnego etapu.")
            if (status.get("connected") and (not status.get("fresh") or status.get("state") != "Idle")) or status.get("job", {}).get(
                "state") in ACTIVE or status.get("z_probe", {}).get("active") or status.get("calibration", {}).get("job", {}).get("state") in ACTIVE:
                raise ValueError("Przygotowanie projektu wymaga bezczynnej frezarki.")
            kind = payload.get("stage")
            if kind not in KINDS:
                raise ValueError("Wybierz etap projektu PCB.")
            recovery = status.get("project_recovery") or {}
            if recovery.get("setupId") == payload.get("setupId") and recovery.get("stage") == kind:
                raise ValueError("Ten etap ma zapis wznowienia. Zamknij zapis przed zmianą CAM.")
            thickness = number(payload, "thicknessMm", .3, 3)
            package = self.library.get(payload.get("packageId"))
            cad = [file for file in package["files"] if file["kind"] == "cad"]
            if len(cad) != 1:
                raise ValueError("Projekt musi zawierać jedną paczkę PCB.")
            record, data = self.library.file(package["id"], cad[0]["name"])
            capability = bundle_summary(data, package["project"])["stages"][kind]
            if not capability["available"]:
                raise ValueError(capability.get("reason") or
                                 "Brak danych etapu.")
            if payload.get("setupId"):
                run = self.read(payload["setupId"])
                if run["packageId"] != package["id"] or run[
                    "thicknessMm"] not in (None, thickness):
                    raise ValueError("Ustawienie dotyczy innego projektu/PCB.")
                run["thicknessMm"] = thickness
            else:
                if len(list(self.root.glob("*.json"))) >= 200:
                    raise ValueError("Historia przygotowania PCB jest pełna.")
                run = {"id": secrets.token_hex(32), "packageId": package["id"],
                       "thicknessMm": thickness, "xyOffset": None,
                       "createdAt": datetime.now(timezone.utc).isoformat(),
                       "stages": {}}
            profile = next((p for p in self.cnc.calibration.profiles.status()[
                "profiles"] if p["id"] == payload.get("profileId")), {})
            request = {"packageId": package["id"], "name": record["name"],
                       "confirmedDatum": True, "profileFingerprint":
                           payload.get("fingerprint")}
            if kind == "isolation":
                request["allowPadTrim"] = True
                request.update(self.isolation_request(payload, profile))
            selection = {} if kind == "isolation" else {kind: {
                "id": payload.get("profileId"),
                "fingerprint": payload.get("fingerprint")}}
            snapshot, workflow, clearance = self.profiles.resolve({
                "operations": [kind], "processProfiles": selection,
                "material": {"thicknessMm": thickness,
                    "confirmedThroughCut": payload.get(
                        "confirmedThroughCut") is True},
                "clearanceMm": 3, "confirmedSetup": True}, profile)
            request.update(workflow=workflow, clearanceMm=clearance)
            item = self.cam.start(request, profile, snapshot)
            run["stages"][kind] = item["id"]
            write_json(self.filename(run["id"]), run)
            return self.state(run)

    def set_xy(self, payload):
        """Only an explicit operator confirmation may bind or change XY."""
        with self.lock, self.cam.lock, self.cnc.lock:
            run = self.read(payload.get("setupId"))
            if payload.get("confirmed") is not True or payload.get("mode") not in ("set", "retain"):
                raise ValueError("Potwierdź ustawienie X/Y i mocowanie materiału.")
            status = self.cnc.status()
            if not status.get("connected") or not status.get("fresh") or status.get("state") != "Idle" or (
                status.get("job", {}).get("state") in ACTIVE or status.get("z_probe", {}).get("active")
                or status.get("calibration", {}).get("job", {}).get("state") in ACTIVE
            ):
                raise ValueError("Ustawienie X/Y wymaga bezczynnej frezarki.")
            self.cnc._status()
            status = self.cnc.status()
            if not status.get("fresh") or status.get("state") != "Idle":
                raise ValueError("Ustawienie X/Y wymaga aktualnego stanu Idle.")
            expected, current = payload.get("position"), status.get("position")
            if not isinstance(expected, list) or len(expected) != 3 or not current or any(
                isinstance(a, bool) or not isinstance(a, (int, float)) or not math.isfinite(a)
                or abs(a-b) > .002 for a, b in zip(expected, current)
            ):
                raise ValueError("Pozycja zmieniła się. Sprawdź punkt odniesienia ponownie.")
            modal = self.cnc._line("$G")
            tokens = next((line[4:-1].split() for line in modal if line.startswith("[GC:") and line.endswith("]")), [])
            if "G54" not in tokens or "M5" not in tokens:
                raise ValueError("Ustawienie X/Y wymaga G54 i wyłączonego wrzeciona.")
            self._state(run)
            # Clear previous evidence before touching the controller; failures
            # must never leave an earlier confirmation usable.
            self.cnc.project_datum = None
            self.cnc.project_grid = None
            self.cnc.surface.invalidate("Potwierdzono nowe ustawienie X/Y.")
            self.cnc.probe.completed_job_id = None
            if payload["mode"] == "set":
                self.cnc.action("zero_xy", {})
            offset = live_offset(self.cnc._line("$#"))[:2]
            run["xyOffset"] = offset
            write_json(self.filename(run["id"]), run)
            self.cnc.project_datum = {"id": secrets.token_hex(16), "setupId": run["id"], "offset": offset}
            return self.state(run)

    def load(self, payload, *, cycle=False):
        """Explicit tool preparation binds all stage jobs to the same X/Y."""
        with self.lock, self.cam.lock, self.cnc.lock:
            if getattr(self.cnc, "project_cycle", None) and self.cnc.project_cycle.active() and not cycle:
                raise ValueError("Etap PCB jest aktywny.")
            run = self.read(payload.get("setupId"))
            kind = payload.get("stage")
            if kind not in KINDS or kind not in run["stages"]:
                raise ValueError("Etap nie został przygotowany.")
            if payload.get("confirmedTool") is not True:
                raise ValueError("Potwierdź zamontowane narzędzie.")
            status = self.cnc.status()
            if not status.get("connected") or not status.get("fresh") or (
                status.get("state") != "Idle" or status.get("job", {}).get(
                    "state") in ACTIVE or status.get("z_probe", {}).get(
                        "active")
            ):
                raise ValueError("Przygotowanie narzędzia wymaga stanu Idle.")
            item = self.cam.get(run["stages"][kind])
            if kind == "isolation" and any(
                key in payload for key in ("isolationPasses", "isolationOverlapPercent", "overcutMm")
            ):
                if isolation_settings(payload) != isolation_settings(item):
                    raise ValueError("Szerokość izolacji zmieniła się. Przygotuj CAM ponownie.")
            require_pad_trim_acceptance(item, payload)
            # Capture completion of the previous tool before replacing its
            # sender job, even if the operator switches faster than polling.
            self._state(run)
            if item.get("workflow", {}).get("retention") == "through" and (
                payload.get("confirmedThroughCut") is not True
            ):
                raise ValueError("Potwierdź mocowanie PCB przy cięciu "
                                 "na wylot.")
            self.profiles.assert_snapshot(item["processProfile"])
            datum = status.get("project_datum") or {}
            if datum.get("setupId") != run["id"]:
                raise ValueError("Ustaw zero X/Y w przygotowaniu projektu.")
            offset = live_offset(self.cnc._line("$#"))[:2]
            expected = datum["offset"]
            if expected is not None and any(abs(a-b) > .002 for a, b in zip(
                offset, expected
            )):
                raise ValueError("Zero X/Y projektu zmieniło się. "
                                 "Potwierdź ustawienie PCB ponownie.")
            progress = self.progress.read(item["id"], status)
            loaded = progress.get("loaded") or {}
            if loaded.get("jobId") == status.get("job", {}).get("id") and (
                loaded.get("index") == len(progress["completed"]) and
                (status.get("job", {}).get("pcb_flow") or {}).get("datumId") == datum["id"] and
                not progress.get("requiresReload") and
                status.get("job", {}).get("state") not in (
                    "failed", "stopped", "completed")
            ):
                return self.state(run)
            if kind == "isolation":
                self.cnc.action("profile_select", {
                    "profile_id": item["profile"]["id"]})
            self.progress.load(item["id"], {"index": len(progress["completed"]),
                "confirmedTool": True, "confirmedReference": True,
                "acceptedPadTrim": payload.get("acceptedPadTrim")}, self.cnc,
                xy_offset=offset)
            self.cnc.jobs.program["pcb_flow"].update(
                projectSetupId=run["id"], packageId=run["packageId"], datumId=datum["id"])
            run["xyOffset"] = offset
            write_json(self.filename(run["id"]), run)
            return self.state(run)

# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
