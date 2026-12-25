# ---------------------------------------------------------------------------
# panel_preview.py
# 2026-12-24
# - Full panel on loopback with isolated CAM, profiles and no hardware workers.
# ---------------------------------------------------------------------------
"""Run the production dashboard against a disconnected local workstation."""

import argparse
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import secrets
from urllib.parse import urlsplit

from monitor.cam import CamCollection
from monitor.cnc import Controller
from monitor.demo_project import regulator_demo_package
from monitor.library import PackageLibrary
from monitor.pcb_progress import PcbProgress
from monitor.pcb_projects import PcbProjects
from monitor.process_profiles import ProcessProfiles
from monitor.preview_recipes import preview_profile
from monitor.server import Handler, State


OFFLINE = "Podgląd lokalny. Sterowanie maszyną jest wyłączone."
PREVIEW_ROOT = Path(__file__).resolve().parents[1] / ".local" / "panel-preview"
DEFAULT_PORT = 4194
EDIT_ACTIONS = {
    "profile_create", "profile_update", "profile_select", "profile_delete",
    "probe_settings_save", "job_load", "job_clear",
}
EDIT_PATHS = {
    "/api/cnc/action", "/api/pcb-projects/session", "/api/pcb-projects/setup",
    "/api/pcb-projects/prepare", "/api/pcb-projects/estimate", "/api/pcb-profiles/save",
    "/api/pcb-profiles/delete", "/api/pcb-profiles/select",
}


class PreviewController(Controller):
    """Reuse the disconnected state and validators, with no link or polling."""

    def connect(self, *args, **kwargs):
        raise ValueError(OFFLINE)

    def connect_sd_watch(self):
        raise ValueError(OFFLINE)

    def panel_action(self, action, payload):
        if not isinstance(action, str) or action not in EDIT_ACTIONS:
            raise ValueError(OFFLINE)
        return super().panel_action(action, payload)

    def action(self, action, payload, **kwargs):
        if not isinstance(action, str) or action not in EDIT_ACTIONS:
            raise ValueError(OFFLINE)
        if action in ("profile_create", "profile_update"):
            if payload.get("source") != "settings":
                raise ValueError(OFFLINE)
        return super().action(action, payload, **kwargs)

    def status(self):
        data = super().status()
        data["preview"] = True
        data["reason"] = OFFLINE
        return data


class PreviewHandler(Handler):
    """Expose the real panel and offline tools, never ingestion or execution."""

    def do_GET(self):
        if urlsplit(self.path).path.startswith("/camera"):
            self.respond(503, "text/plain", b"No hardware in local preview")
            return
        super().do_GET()

    def do_POST(self):
        origin = urlsplit(self.headers.get("Origin", "")).netloc
        if not origin or origin != self.headers.get("Host"):
            self.respond(403, "application/json", b'{"error":"Origin"}')
            return
        if urlsplit(self.path).path not in EDIT_PATHS:
            self.respond(403, "application/json",
                         json.dumps({"error": OFFLINE}).encode())
            return
        super().do_POST()


class NoUsb:
    """Return no observations without inspecting any serial device."""

    def status(self):
        return {"available": None, "disconnects": 0, "returns": 0}


class PreviewServer(ThreadingHTTPServer):
    """Keep the original station stores, ports and credentials out of preview."""

    daemon_threads = True

    def __init__(self, port, root):
        super().__init__(("127.0.0.1", port), PreviewHandler)
        try:
            root.mkdir(parents=True, exist_ok=True)
            self.state = State()
            self.state.camera_error = OFFLINE
            self.state.sensor_error = OFFLINE
            self.cnc_usb = NoUsb()
            self.control_token = secrets.token_urlsafe(32)
            self.cnc = PreviewController(root / "milling-profile.json")
            self.library = PackageLibrary(
                root / "library", builtin=regulator_demo_package())
            self.cam = CamCollection(root / "cam", self.library)
            self.process_profiles = ProcessProfiles(root / "pcb-profiles.json")
            self.cnc.process_profiles = self.process_profiles
            self.pcb_progress = PcbProgress(self.cam, self.process_profiles)
            self.pcb_projects = PcbProjects(
                root / "projects", self.library, self.cam,
                self.process_profiles, self.pcb_progress, self.cnc)
            self.seed_profiles(root)
        except Exception:
            self.server_close()
            raise

    def seed_profiles(self, root):
        """Add editable examples once. Never attest a physical calibration."""
        marker = root / "examples-v1"
        if marker.exists():
            return
        travel = dict(clearanceMm=3, travel=100, rapidZ=300, approach=0)
        profiles = self.cnc.calibration.profiles
        if not profiles.data["profiles"]:
            rows = [
                dict(depth=.05, feed=60, power=300, cornerFeed=20, distance=.2,
                     clearance=3, travel=100, rapidZ=300, approach=0, plunge=20),
                dict(depth=.1, feed=40, power=300, cornerFeed=20, distance=.2,
                     clearance=3, travel=100, rapidZ=300, approach=0, plunge=20),
            ]
            for name, passes in [("Izolacja standardowa", rows[1:]),
                                 ("Dwa przejazdy", rows)]:
                values = dict(tip=.1, angle=30, spinUp=2, acceleration=5,
                              junction=.005, passes=passes)
                data = dict(kind="isolation", schemaVersion=1,
                            name=name, values=values)
                profiles.create(preview_profile(data))
        if not self.process_profiles.status()["profiles"]:
            tools = [
                ("drilling", "Otwory według projektu",
                 dict(drillDiameterMm=0, drillOverrunMm=.2, drillFeed=20)),
                ("drilling", "Elementy przewlekane",
                 dict(drillDiameterMm=.8, drillOverrunMm=.2, drillFeed=20)),
                ("outline", "Obrys z mostkami",
                 dict(outlineDepthMode="remaining", millDiameterMm=1,
                      millFeed=40, millPlunge=20, stepDownMm=.2,
                      retention="tabs", remainingMm=.2, millOverrunMm=.2)),
                ("outline", "Cienka warstwa",
                 dict(outlineDepthMode="remaining", millDiameterMm=1,
                      millFeed=40, millPlunge=20, stepDownMm=.2,
                      retention="skin", remainingMm=.2)),
            ]
            for kind, name, values in tools:
                item = dict(kind=kind, name=name, values={**values, **travel},
                            confirmedTools=True)
                self.process_profiles.save(item, {}, select=False)
        marker.touch()


def main():
    """Start only the loopback HTTP server. No serial, network or camera loop."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    options = parser.parse_args()
    # Staged previews must not share a writable workspace.
    root = PREVIEW_ROOT
    if options.port != DEFAULT_PORT:
        root = root.with_name(f"{root.name}-{options.port}")
    with PreviewServer(options.port, root) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()

# ---------------------------------------------------------------------------
# end of file
# ---------------------------------------------------------------------------
