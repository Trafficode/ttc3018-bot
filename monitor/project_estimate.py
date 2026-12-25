"""Read-only project timing. No setup, CAM record, NC file or controller action."""

import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time


def plan(data, project, stage, profile, settings, directory):
    """Keep ordered motion summaries only, including every drill diameter."""
    from monitor.cam_geometry import _motion, _plan, generate, mechanical_preview
    from monitor.pcb_flow import mechanical_programs, validate_tool_values

    if stage == "isolation":
        overlap, overcut = settings
        passes = 2 if overlap else 1
        if profile.get("model"):
            report, view, _ = generate(
                data, project, profile, 3, directory, allow_pad_trim=True,
                isolation_passes=passes, isolation_overlap_percent=overlap,
                overcut_mm=overcut)
        else:
            # Same offline planner as Tractor. A draft has no calibration
            # evidence and must never be passed to production CAM.
            tool = profile["conditions"]
            width = tool["tip"] + 2 * profile["depth"] * math.tan(
                math.radians(tool["angle"] / 2))
            if not .01 <= width <= 2:
                raise ValueError("Szerokość rowka jest poza zakresem CAM.")
            report, view, _ = _plan(data, project, profile, 3, directory, width,
                                    _motion, True, passes, overlap, overcut)
        if not report.get("millingMotion"):
            findings = report["checks"]["findings"]
            raise ValueError(findings[0]["message"] if findings else
                             "Nie można wyznaczyć ścieżek izolacji.")
        # Only the read-only project endpoint needs the unsplit centerlines.
        # Machine-only operations keep the NC summary including optional stops.
        from monitor.profiles import v_outline_schedule
        rows = profile.get("cut_passes")
        motion = report["millingMotion"]
        if (rows and not v_outline_schedule(profile)
                and all(row.get("travel") and not row.get("stop_before") for row in rows)):
            from monitor.copper_preview import _timing_paths
            motion = {**motion, "strokes": _timing_paths(view["paths"])}
        return [motion]

    # Simulate the recipe only. No setup or through-cut confirmation.
    values = dict(profile["values"])
    if stage == "drilling" and not profile.get("kind"):
        values["drillDiameterMm"] = 0
    values = validate_tool_values(values, stage)
    if stage == "outline" and settings <= max(
            values.get(k, 0) for k in ("remainingMm", "skinMm", "tabHeightMm")):
        raise ValueError("Warstwa lub mostki muszą być cieńsze od PCB.")
    flow = dict(operations=[stage], operationSettings={stage: values},
                thicknessMm=settings)
    clearance = values["clearanceMm"]
    report, board = mechanical_preview(data, project, clearance, directory)
    operations, _ = mechanical_programs(data, report["transform"], board,
                                        flow, clearance, directory)
    return [op["millingMotion"] for op in operations]


class ProjectEstimates:
    """One bounded worker and a small shared cache for all open panels."""

    def __init__(self):
        self.lock = threading.Lock()
        self.running = False
        self.results = {}

    def request(self, store, payload):
        workspace = store.workspace_status()
        package = workspace["packageId"]
        stage = payload.get("stage")
        if (not package or package != payload.get("packageId")
                or stage not in ("isolation", "drilling", "outline")):
            raise ValueError("Wybierz aktualny projekt i etap.")
        if stage == "isolation":
            with store.cnc.lock:
                profiles = store.cnc.calibration.profiles.status()["profiles"]
        else:
            # An estimate may use nominal stock. Never write it into a setup.
            settings = workspace["thicknessMm"] or 1.5
            profiles = store.profiles.status()["profiles"]
        profile = next((p for p in profiles if p["id"] == payload.get("profileId")
                        and p["id"] != "default"
                        and p.get("kind", stage) in (stage, "legacy")), None)
        if stage == "isolation":
            settings = [(profile or {}).get("isolation_overlap_percent", workspace["overlap"]),
                        workspace["overcutMm"]]
        if (not profile or profile["fingerprint"] != payload.get("fingerprint")
                or settings != payload.get("settings")):
            raise ValueError("Zmieniono profil lub ustawienia płytki.")
        key = (package, stage, profile["id"], profile["fingerprint"],
               json.dumps(settings))
        with self.lock:
            if key in self.results:
                expires, result = self.results[key]
                if time.monotonic() < expires:
                    return result
            if not self.running and not store.cam.current:
                self.running = True
                threading.Thread(target=self._compute, daemon=True, args=(
                    store, key, profile, settings)).start()
        return {"pending": True}

    def _compute(self, store, key, profile, settings):
        package, stage = key[:2]
        result = {"error": "Nie udało się obliczyć czasu. Spróbuj ponownie."}
        try:
            source = store.library.get(package)
            cad = [f for f in source["files"] if f["kind"] == "cad"]
            if len(cad) != 1:
                raise ValueError("Projekt wymaga jednej paczki PCB.")
            _, data = store.library.file(package, cad[0]["name"])
            with tempfile.TemporaryDirectory(dir=store.root) as folder:
                root = Path(folder)
                (root / "source.zip").write_bytes(data)
                request = [source["project"], stage, profile, settings]
                (root / "estimate.json").write_text(json.dumps(request), "utf-8")
                command = [sys.executable, "-m", "monitor.project_estimate", folder]
                if sys.platform == "linux":
                    command = [
                        "systemd-run", "--user", "--quiet", "--wait", "--pipe",
                        "--collect", "--setenv=OPENBLAS_NUM_THREADS=1",
                        "-p", "PrivateDevices=yes", "-p", "PrivateNetwork=yes",
                        "-p", "NoNewPrivileges=yes", "-p", "Nice=15",
                        "-p", "CPUQuota=50%", "-p", "MemoryMax=1024M",
                        "-p", "TasksMax=32", "-p", "RuntimeMaxSec=180",
                        "-p", "WorkingDirectory=" + str(Path(__file__).resolve().parents[1]),
                        *command]
                worker = subprocess.run(command, timeout=195, check=True,
                                        stdout=subprocess.PIPE)
                result = json.loads(worker.stdout)
        except ValueError as exc:
            result = {"error": str(exc)[:300]}
        except (OSError, subprocess.SubprocessError):
            pass
        finally:
            with self.lock:
                if len(self.results) >= 48:
                    self.results.pop(next(iter(self.results)))
                ttl = 10 if "error" in result else 3600
                self.results[key] = (time.monotonic() + ttl, result)
                self.running = False


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    args = json.loads((directory / "estimate.json").read_text("utf-8"))
    try:
        motions = plan((directory / "source.zip").read_bytes(), *args, directory)
        print(json.dumps({"motions": motions}, allow_nan=False))
    except ValueError as error:
        print(json.dumps({"error": str(error)[:300]}))
