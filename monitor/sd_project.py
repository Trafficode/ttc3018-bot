"""Own one PCB stage executed as native files on the CNC controller's SD card."""

from concurrent.futures import Future
import copy
import logging
import threading
import time

from monitor.compensation import live_offset
from monitor.pass_parking import remember_tool_change
from monitor.sd_files import build_passes, upload_pass
from monitor.sd_park_recovery import ParkRecovery


TERMINAL = {"completed", "stopped", "failed"}
PREFLIGHT = {"parking", "ready", "between", "waiting", "uploading", "upload_failed"}
FILE_STATUS_TIMEOUT = 5
FINISH_VERIFY_TIMEOUT = 20
MISSING_FINISH_AT_END = "Brak sygnału końca SD. Sprawdź wynik przejazdu przy maszynie."
LEGACY_MISSING_FINISH_AT_END = "Frezarka jest zaparkowana. Sprawdź wynik ostatniego przejazdu."


class SdProject:
    def __init__(self, cnc, host):
        self.cnc, self.host = cnc, host
        self.data = cnc.journal.restore_sd()
        self.restored = self.active()
        self.continuing = False
        self.transfer = None
        self.deadline = 0
        self.command_at = 0
        self.last_status_at = None
        self.percent = None
        self.fault = (self.data or {}).get("fileFault")
        self.reset = False
        self.park_recovery = ParkRecovery(self)
        if self.restored:
            index = self.data["finished"]
            if (self.phase == "review" and index < len(self.data["passes"])
                    and self.data.get("error") == LEGACY_MISSING_FINISH_AT_END
                    and not self.near(self.start_position(), self.data["passes"][index]["end"])):
                self.data.update(reviewFile=self.data["passes"][index]["name"], error=MISSING_FINISH_AT_END)
            if self.phase in ("waiting", "between", "uploading", "upload_failed") and index and not self.fault:
                self.data.update(phase="waiting", error=None)
            elif (self.phase not in ("running", "stopping_reset", "stopping", "stop_unconfirmed")
                  and not (self.can_confirm_pass() or self.review_file("retryFile"))):
                self.data.update(phase="review", error="Sprawdź zapis po restarcie serwisu RPi.")
            if self.phase in ("stopping_reset", "stopping"):
                self.data.update(phase="stop_unconfirmed", retry=False,
                                 error="Restart RPi przerwał potwierdzanie zatrzymania.")
            self.deadline = time.monotonic() + self.observation_timeout()
            self.save()

    @property
    def phase(self):
        return self.data["phase"] if self.data else None

    def active(self):
        return self.phase is not None and self.phase not in TERMINAL

    @property
    def finish_signal_at(self):
        if self.phase != "running":
            return None
        signal = self.data.get("finishSignal")
        index = self.data["finished"]
        if (signal and signal["index"] == index
                and signal["file"] == self.data["passes"][index]["name"]):
            return signal["time"]
        return None

    def observation_timeout(self):
        return FINISH_VERIFY_TIMEOUT if self.finish_signal_at is not None else FILE_STATUS_TIMEOUT

    def can_confirm_pass(self):
        return self.review_file("reviewFile")

    def review_file(self, key):
        if self.phase != "review" or self.fault or self.reset or not self.data.get(key):
            return False
        index = self.data["finished"]
        return index < len(self.data["passes"]) and self.data["passes"][index]["name"] == self.data[key]

    def time_estimate(self):
        """Only report timing for an active plan, never use it for control."""
        passes = self.data["passes"]
        if not self.active() or not all(p.get("timeByReadOffset") for p in passes):
            return {}
        index = self.data["finished"]
        totals = [p["timeByReadOffset"][-1] for p in passes]
        result = {"estimatedSeconds": round(sum(totals))}
        remaining = sum(totals[index:])
        if self.phase == "running" and self.percent is not None and self.finish_signal_at is None:
            curve = passes[index]["timeByReadOffset"]
            remaining -= curve[int(self.percent * 10)]
        elif self.phase not in ("ready", "waiting", "between", "uploading", "upload_failed"):
            return result
        if remaining > 0:
            result["remainingSeconds"] = max(1, round(remaining))
        return result

    def status(self):
        if not self.data:
            return None
        index = self.data["finished"]
        passes = self.data["passes"]
        current = passes[index] if index < len(passes) else None
        can_confirm = self.can_confirm_pass()
        return {**self.data["cycle"], **self.time_estimate(), "active": self.active(), "phase": self.phase,
                "finished": passes[index - 1].get("lastNumber", passes[index - 1]["number"]) if index else 0,
                "total": passes[-1].get("lastNumber", passes[-1]["number"]),
                "finishedFiles": index, "totalFiles": len(passes),
                "file": current["name"] if current else None,
                "passNumber": current["number"] if current else None,
                "lastPassNumber": current.get("lastNumber", current["number"]) if current else None,
                "retryEnabled": self.data["retry"], "percentRead": self.percent,
                "lastStatusAt": self.last_status_at,
                "finishSignalAt": self.finish_signal_at,
                "canConfirmPass": can_confirm,
                "parkRecovery": self.park_recovery.status(),
                "canRetryFile": self.review_file("retryFile"),
                "nextPassPauses": can_confirm and index + 1 < len(passes) and passes[index + 1]["stop"],
                "lastConfirmedAt": self.data.get("lastConfirmedAt"),
                "error": self.data.get("error")}

    def save(self, completion_receipt=None, **changes):
        data = {**self.data, **changes}
        if completion_receipt is not None and data["phase"] != "completed":
            raise ValueError("Cały etap musi być ukończony przed zapisaniem wyniku.")
        self.cnc.journal.save_sd(data, completion_receipt)
        self.data = data
        self.cnc.project_cycle.record = {
            **copy.deepcopy(self.data["cycle"]), "active": self.active(),
            "phase": "sd_" + self.phase if self.active() else self.phase,
            "error": self.data.get("error"),
        }

    def change(self, phase, error=None, **changes):
        self.save(phase=phase, error=error, **changes)
        logging.info("CNC SD stage=%s finished=%s state=%s detail=%s",
                     self.data["cycle"]["id"], self.data["finished"], phase, error)

    def prepare(self, source, execution, surface, travel, profile):
        cnc = self.cnc
        pieces, park, clearance = build_passes(source, execution, surface, travel, profile, info=cnc.info)
        record = cnc.project_cycle.status()
        flow = source["pcb_flow"]
        heights = [point["z"] for point in surface.samples]
        self.data = {"cycle": record, "passes": pieces, "finished": 0, "phase": "parking",
                     "controllerIdentity": self.park_recovery.identity(),
                     "retry": True, "park": park, "clearance": clearance,
                     "offset": surface.offset[:], "xyFeed": travel["xy_feed_mm_min"],
                     "receipt": {"camId": flow["id"], "index": flow["index"],
                                 "mapId": surface.map_id, "xyOffset": surface.offset[:2],
                                 "commands": sum(piece["commands"] for piece in pieces),
                                 "surfaceSpreadMm": max(heights) - min(heights)}}
        self.restored = False
        self.continuing = False
        self.reset = False
        self.fault = self.percent = self.last_status_at = None
        self.save()

        # Compensation, SD validation and saving the journal can outlast the
        # status read at job start. Refresh it before authorizing any motion.
        try:
            cnc._status()
        except OSError as error:
            cnc._close(str(error), link_failure=True)
            return
        if self.fault or self.reset or (cnc.report or {}).get("sdFile"):
            raise ValueError(self.fault or "Sterownik zgłosił restart lub aktywny plik przed parkowaniem.")
        target = {"position": [0, 0, clearance], "offset": surface.offset,
                  "datumId": record["datumId"]}
        cnc.check_tool_return(target, "lift")
        self.park_step = "lift"
        self.move(f"G0Z{clearance:.4f}")

    def move(self, command):
        self.cnc._line(command)
        self.command_at = time.monotonic()
        self.deadline = self.command_at + 120

    @staticmethod
    def near(position, expected, tolerance=.01):
        return position is not None and all(abs(a - b) <= tolerance for a, b in zip(position, expected))

    def checked_idle(self, *, position=None, check_plan=True):
        cnc = self.cnc
        cnc._status()
        report = cnc.report
        if report["state"] != "Idle" or report.get("sdFile") or report["probe_triggered"]:
            raise ValueError("Tryb SD wymaga bezczynnej maszyny i rozwartej sondy.")
        if position is not None and not self.near(report["position"], position):
            raise ValueError("Nie potwierdzono pozycji parkowania CNC.")
        if check_plan:
            datum = cnc.project_datum
            if (not datum or datum["id"] != self.data["cycle"]["datumId"]
                    or not cnc.surface.valid or cnc.surface.map_id != self.data["receipt"]["mapId"]
                    or cnc.jobs.job_id != self.data["cycle"]["jobId"]):
                raise ValueError("Projekt lub pomiar Z zmienił się. Przygotuj etap ponownie.")
        modal = cnc._line("$G")
        if not any(line.startswith("[GC:") and {"G54", "M5"}.issubset(line[4:-1].split())
                   for line in modal):
            raise ValueError("Sterownik nie potwierdził G54 i wyłączonego wrzeciona.")
        if not self.near(live_offset(cnc._line("$#")), self.data["offset"], .002):
            raise ValueError("Zero materiału zmieniło się od pomiaru Z.")
        if self.fault or self.reset:
            raise ValueError(self.fault or "Sterownik zgłosił restart. Przygotuj etap ponownie.")

    def authorize(self, payload):
        self.check_request(payload)
        retry_file = self.review_file("retryFile") and payload.get("file") == self.data["retryFile"]
        if self.phase not in ("ready", "waiting", "upload_failed") and not retry_file:
            raise ValueError("Ten przejazd SD nie oczekuje na uruchomienie.")
        if self.cnc.port is None or self.cnc.transport != "wifi":
            raise ValueError("Poczekaj na połączenie Wi-Fi ze sterownikiem.")
        if self.data.get("parkRecoveries") and payload.get("expected_file") != self.data["passes"][self.data["finished"]]["name"]:
            raise ValueError("Potwierdź aktualny plik po odzyskaniu pozycji.")
        self.checked_idle(position=self.start_position(), check_plan=not self.restored)
        self.change("between", retry=True, reviewFile=None, retryFile=None)
        self.continuing = True
        return self.status()

    def confirm_pass(self, payload):
        self.check_request(payload)
        if not self.can_confirm_pass() or payload.get("file") != self.data["reviewFile"]:
            raise ValueError("Ten plik SD nie oczekuje na potwierdzenie wyniku.")
        if self.cnc.port is None or self.cnc.transport != "wifi":
            raise ValueError("Poczekaj na połączenie Wi-Fi ze sterownikiem.")
        self.finish_pass(operator_confirmed=True)
        self.continuing = True
        return self.status()

    def start_position(self):
        index = self.data["finished"]
        return self.data["passes"][index - 1]["end"] if index else self.data["park"]

    def check_request(self, payload):
        if not self.active() or payload.get("cycle_id") != self.data["cycle"]["id"] or payload.get("confirmed") is not True:
            raise ValueError("Potwierdź akcję dla bieżącego etapu SD.")

    def save_file_evidence(self, **evidence):
        # A failed write must never make uncommitted evidence usable in memory.
        snapshot = {**self.data, **evidence}
        self.cnc.journal.save_sd(snapshot)
        self.data = snapshot

    def observe(self, line, *, starting=False):
        if not self.active():
            return
        if line == "SD Print Finish!":
            if self.phase == "running" and not self.fault and not self.reset and self.finish_signal_at is None:
                index = self.data["finished"]
                name = self.data["passes"][index]["name"]
                self.save_file_evidence(finishSignal={"index": index, "file": name, "time": time.time()})
                self.deadline = time.monotonic() + FINISH_VERIFY_TIMEOUT
                logging.info("CNC SD finish signal: stage=%s file=%s", self.data["cycle"]["id"], name)
        elif line.startswith("Grbl"):
            if starting:
                # The same banner can be a new TCP session's welcome message.
                return
            self.reset = True
            if self.phase not in ("stopping", "stopping_reset", "stop_unconfirmed"):
                self.save_file_evidence(fileFault="Sterownik zgłosił restart podczas pracy z SD.")
        elif line.startswith(("error:", "ALARM:")):
            self.fault = line
            if self.phase not in ("stopping", "stopping_reset", "stop_unconfirmed"):
                self.save_file_evidence(fileFault=line)

    def lost(self, error):
        if self.phase in PREFLIGHT:
            # Only "running" can mean that a file start was sent. Keep the
            # measurement, but require a new operator start after verification.
            self.change("reconnecting", reconnectFrom=self.phase)
        elif self.phase in ("stopping", "stopping_reset"):
            self.change("stop_unconfirmed", "Łączność utracona podczas zatrzymywania.", retry=False)
        elif self.phase == "running":
            self.change("running", error)

    def reattached(self, report):
        if self.phase == "reconnecting":
            self.deadline = time.monotonic() + FINISH_VERIFY_TIMEOUT
            return
        if self.phase != "running":
            return
        self.deadline = time.monotonic() + self.observation_timeout()
        if self.data.get("error") and (self.matches(report) or
                (report["state"] == "Idle" and not report.get("sdFile"))):
            self.change("running")

    def stop(self):
        cnc = self.cnc
        if self.data.get("parkWitness"):
            # The stop transition persists this. Never add a disk write in
            # front of a real-time feed hold.
            self.data["parkWitness"] = None
        reconnecting_park = self.phase == "reconnecting" and self.data.get("reconnectFrom") == "parking"
        if cnc.port is None:
            cnc.tcp_retry_at = None
            if reconnecting_park or self.phase in ("running", "review", "stopping", "stopping_reset", "stop_unconfirmed"):
                self.change("stop_unconfirmed", "Brak łączności. Zatrzymaj frezarkę przy maszynie.", retry=False)
            else:
                self.change("stopped", retry=False)
            return self.status()
        if self.phase in ("stopping", "stopping_reset"):
            return self.status()
        try:
            if self.phase in ("ready", "waiting", "between", "uploading", "upload_failed") or (
                    self.phase == "reconnecting" and not reconnecting_park):
                self.change("stopped", retry=False)
                try:
                    cnc.pass_motion.restore(cnc)
                except (RuntimeError, ValueError) as error:
                    cnc._close(str(error))
                return self.status()
            self.command_at = time.monotonic()
            self.deadline = self.command_at + 15
            self.change("stopping", retry=False)
            cnc.port.write(b"!")
        except OSError as error:
            self.change("stop_unconfirmed", str(error), retry=False)
            cnc._close(str(error), link_failure=True)
        return self.status()

    def pause(self, resume=False):
        report = self.cnc.report or {}
        if (self.phase != "running" or self.cnc.port is None or
                not self.matches(report) or self.cnc.report_time is None or
                time.monotonic() - self.cnc.report_time >= 2 or
                (resume and report["state"] != "Hold:0")):
            raise ValueError("Brak aktualnego potwierdzenia stanu pliku SD.")
        self.cnc.port.write(b"~" if resume else b"!")

    def matches(self, report):
        current = self.data["passes"][self.data["finished"]]
        return report.get("sdFile", "").lstrip("/").casefold() == current["name"].casefold()

    def tick(self):
        cnc = self.cnc
        if not self.active() or not cnc.port or cnc.transport != "wifi" or not cnc.report:
            return
        now = time.monotonic()
        report = cnc.report
        if cnc.report_time is None or now - cnc.report_time >= 2:
            return
        self.last_status_at = round(time.time() - (now - cnc.report_time), 3)
        try:
            if self.data.get("parkWitness") and (report["state"] != "Idle" or report.get("sdFile")
                    or self.fault or self.reset):
                self.save(parkWitness=None)
            if self.phase == "parking":
                self.tick_park(report, now)
            elif self.phase == "reconnecting":
                self.verify_after_reconnect(report, now)
            elif self.phase in ("stopping", "stopping_reset"):
                self.tick_stop(report, now)
            elif self.phase == "between" and (self.transfer is None or self.transfer.done()):
                self.begin_upload()
            elif self.phase == "uploading" and self.transfer and self.transfer.done():
                self.start_uploaded()
            elif self.phase == "running":
                self.tick_file(report, now)
            elif self.phase == "stop_unconfirmed" and report["state"] in ("Idle", "Alarm") and not report.get("sdFile"):
                self.change("review", "Sterownik jest bezczynny. Sprawdź wynik ostatniego przejazdu.")
        except OSError as error:
            cnc._close(str(error), link_failure=True)
        except (RuntimeError, ValueError) as error:
            self.change("review", str(error))

    def verify_after_reconnect(self, report, now):
        if self.fault or self.reset or report["state"].startswith("Alarm") or report.get("sdFile"):
            raise ValueError(self.fault or "Sterownik zgłosił alarm, restart lub aktywny plik przed startem SD.")
        if now >= self.deadline:
            raise ValueError("Po odzyskaniu Wi-Fi nie potwierdzono pozycji przed startem SD.")
        if self.transfer is not None and not self.transfer.done():
            return
        if report["position"] is None or (
                self.data.get("reconnectFrom") == "parking" and report["state"] == "Run" and not report.get("sdFile")):
            return
        self.checked_idle(position=self.start_position(), check_plan=not self.restored)
        self.transfer = None
        self.change("waiting" if self.data["finished"] else "ready", reconnectFrom=None)

    def tick_park(self, report, now):
        if now >= self.deadline:
            raise ValueError("Nie potwierdzono parkowania po pomiarze Z.")
        if report["state"] != "Idle" or self.cnc.report_time <= self.command_at:
            return
        position = report["position"]
        clearance = self.data["clearance"]
        if self.park_step == "lift" and position is not None and abs(position[2] - clearance) <= .01:
            self.checked_idle(position=position)
            self.park_step = "xy"
            self.move(f"G1X0Y0F{self.data['xyFeed']:g}")
        elif self.park_step == "xy" and self.near(position, [0, 0, clearance]):
            self.checked_idle(position=[0, 0, clearance])
            self.park_step = "lower"
            self.move(f"G0Z{self.data['park'][2]:.4f}")
        elif self.park_step == "lower" and self.near(position, self.data["park"]):
            self.checked_idle(position=self.data["park"])
            self.change("ready")

    def tick_stop(self, report, now):
        if now >= self.deadline:
            self.change("stop_unconfirmed", "Nie potwierdzono zatrzymania. Sprawdź przy maszynie.")
        elif (self.phase == "stopping" and self.cnc.report_time > self.command_at and
              report["state"] in ("Hold:0", "Idle", "Alarm")):
            self.reset = False
            self.cnc.port.write(b"\x18")
            self.command_at = time.monotonic()
            self.deadline = self.command_at + 10
            self.change("stopping_reset")
        elif (self.phase == "stopping_reset" and self.reset and
              report["state"] in ("Idle", "Alarm") and not report.get("sdFile")):
            if report["state"] == "Idle":
                self.cnc.pass_motion.restore(self.cnc)
            self.change("stopped")
            self.cnc._close("Etap SD przerwany przez operatora.")

    def begin_upload(self):
        self.checked_idle(position=self.start_position(), check_plan=not self.restored)
        piece = self.data["passes"][self.data["finished"]]
        if self.restored:
            self.cnc.info = self.cnc._line("$I")
        self.cnc.pass_motion.apply(self.cnc, piece["motion"])

        def send(transfer):
            try:
                upload_pass(self.host, piece["name"], piece["content"])
                transfer.set_result(None)
            except Exception as error:
                transfer.set_exception(error)
        self.transfer = Future()
        self.percent = None
        self.change("uploading")
        threading.Thread(target=send, args=(self.transfer,), daemon=True).start()

    def start_uploaded(self):
        error = self.transfer.exception()
        self.transfer = None
        if error:
            self.cnc.pass_motion.restore(self.cnc)
            self.change("upload_failed", f"Wgrywanie na kartę SD nie powiodło się: {error}")
            return
        self.checked_idle(position=self.start_position(), check_plan=not self.restored)
        piece = self.data["passes"][self.data["finished"]]
        self.reset = False
        self.fault = None
        self.deadline = time.monotonic() + FILE_STATUS_TIMEOUT
        # Record the attempt before sending. An interrupted write is ambiguous.
        self.change("running", finishSignal=None, fileFault=None, seenFile=None, parkWitness=None)
        self.cnc.port.write(f"$SD/Run=/{piece['name']}\n".encode("ascii"))

    def tick_file(self, report, now):
        offset_changed = self.cnc.offset is not None and not self.near(
            self.cnc.offset, self.data["offset"], .002)
        if self.fault or self.reset or offset_changed or report["state"].startswith("Alarm"):
            if self.matches(report) and report["state"] == "Run":
                self.cnc.port.write(b"!")
            if offset_changed:
                raise ValueError("Zero materiału zmieniło się podczas przejazdu SD.")
            raise ValueError(self.fault or "Sterownik zgłosił restart lub alarm podczas pracy z SD.")
        if self.matches(report):
            name = self.data["passes"][self.data["finished"]]["name"]
            if self.data.get("seenFile") != name:
                self.save_file_evidence(seenFile=name)
            self.percent = report.get("sdPercent")
            self.deadline = now + self.observation_timeout()
        elif report.get("sdFile"):
            raise ValueError("Sterownik wykonuje inny plik SD.")
        elif report["state"] == "Idle" and report["position"] is not None and self.finish_signal_at is not None:
            self.finish_pass()
        elif now >= self.deadline:
            if self.finish_signal_at is not None:
                raise ValueError("Odebrano koniec pliku SD. Nie potwierdzono pozycji końcowej.")
            piece = self.data["passes"][self.data["finished"]]
            if report["state"] == "Idle":
                retry_file = piece["name"] if self.near(report["position"], self.start_position()) else None
                if self.data.get("seenFile") == piece["name"] and self.near(report["position"], piece["end"]):
                    self.change("review", MISSING_FINISH_AT_END, reviewFile=piece["name"], retryFile=retry_file)
                    return
                if retry_file:
                    self.change("review", "Brak potwierdzenia końca. Sprawdź płytkę przed ponowieniem pliku.",
                                retryFile=retry_file)
                    return
            raise ValueError("Brak potwierdzenia wyniku pliku SD. Sprawdź ostatni przejazd.")

    def finish_pass(self, *, operator_confirmed=False):
        piece = self.data["passes"][self.data["finished"]]
        self.checked_idle(position=piece["end"], check_plan=not self.restored)
        index = self.data["finished"] + 1
        passes = self.data["passes"]
        confirmed_at = time.time()
        changes = dict(finished=index, lastConfirmedAt=confirmed_at, finishSignal=None, reviewFile=None, retryFile=None,
                       parkWitness=None)
        if operator_confirmed:
            confirmations = self.data.get("operatorConfirmations", [])
            changes["operatorConfirmations"] = [*confirmations, {
                "pass": piece["number"], "lastPass": piece.get("lastNumber", piece["number"]),
                "file": piece["name"], "at": confirmed_at,
            }]
        complete = index == len(passes)
        waits = not complete and (passes[index]["stop"] or (self.restored and not self.continuing and not operator_confirmed))
        if complete or waits:
            if self.restored:
                self.cnc.info = self.cnc._line("$I")
            self.cnc.pass_motion.restore(self.cnc)
        if complete:
            confirmations = changes.get("operatorConfirmations", self.data.get("operatorConfirmations"))
            receipt = self.data["receipt"]
            if confirmations:
                receipt = {**receipt, "operatorConfirmations": confirmations}
            if self.data.get("parkRecoveries"):
                receipt = {**receipt, "parkRecoveries": self.data["parkRecoveries"]}
            self.save(receipt, phase="completed", error=None, **changes)
            if piece.get("toolChange"):
                cycle = self.data["cycle"]
                remember_tool_change(self.cnc.project_datum, cycle["id"], {
                    "datumId": cycle["datumId"], "position": piece["end"], "offset": self.data["offset"],
                })
            if self.cnc.jobs.job_id == self.data["cycle"]["jobId"]:
                self.cnc.jobs.state = "completed"
        else:
            self.change("waiting" if waits else "between", **changes)
        self.percent = 100
        if operator_confirmed:
            logging.info("CNC SD file confirmed by operator: stage=%s file=%s passes=%s-%s",
                         self.data["cycle"]["id"], piece["name"], piece["number"],
                         piece.get("lastNumber", piece["number"]))
