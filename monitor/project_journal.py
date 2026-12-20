"""Power-loss-safe progress for the single Wi-Fi sender. No machine access."""

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone


class ProjectJournal:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA synchronous=FULL")
            with db:
                db.execute("""CREATE TABLE IF NOT EXISTS pending (
                    slot INTEGER PRIMARY KEY CHECK(slot=1), job TEXT UNIQUE,
                    snapshot BLOB NOT NULL, digest TEXT NOT NULL, finished INTEGER NOT NULL,
                    needs_z INTEGER NOT NULL DEFAULT 0)""")
                db.execute("CREATE TABLE IF NOT EXISTS receipts (job TEXT PRIMARY KEY, evidence TEXT NOT NULL)")
                db.execute("""CREATE TABLE IF NOT EXISTS sd_project (
                    slot INTEGER PRIMARY KEY CHECK(slot=1), snapshot BLOB NOT NULL,
                    digest TEXT NOT NULL)""")
                yield db

    def restore_sd(self):
        if not self.path.exists():
            return None
        with self.connection() as db:
            row = db.execute("SELECT snapshot,digest FROM sd_project WHERE slot=1").fetchone()
        if row is None:
            return None
        blob, digest = row
        if hashlib.sha256(blob).hexdigest() != digest:
            raise ValueError("Suma kontrolna zapisu SD jest niepoprawna.")
        return json.loads(blob)

    def save_sd(self, saved, receipt=None):
        blob = json.dumps(saved, separators=(",", ":"), allow_nan=False).encode()
        with self.connection() as db:
            db.execute("INSERT OR REPLACE INTO sd_project VALUES(1,?,?)",
                       (blob, hashlib.sha256(blob).hexdigest()))
            if receipt:
                evidence = {**receipt, "completedAt": datetime.now(timezone.utc).isoformat()}
                db.execute("INSERT OR IGNORE INTO receipts(job,evidence) VALUES(?,?)",
                           (saved["cycle"]["jobId"], json.dumps(evidence)))

    def restore(self):
        if not self.path.exists():
            return None
        with self.connection() as db:
            row = db.execute("SELECT job,snapshot,digest,finished,needs_z FROM pending").fetchone()
        if row is None:
            return None
        job, blob, digest, finished, needs_z = row
        if hashlib.sha256(blob).hexdigest() != digest:
            raise ValueError("Suma kontrolna zapisanego programu jest niepoprawna.")
        saved = json.loads(blob)
        if saved["job_id"] != job or not 0 <= finished <= len(saved["tracks"]):
            raise ValueError("Niespójny punkt wznowienia.")
        return {**saved, "finished": finished, "needs_z": bool(needs_z)}

    def snapshot(self, saved, *, replace=False):
        data = {k: v for k, v in saved.items() if k not in ("interruption", "finished", "needs_z")}
        blob = json.dumps(data, separators=(",", ":"), allow_nan=False).encode()
        digest = hashlib.sha256(blob).hexdigest()
        with self.connection() as db:
            if replace:
                changed = db.execute("UPDATE pending SET snapshot=?,digest=?,needs_z=0 WHERE job=?",
                                     (blob, digest, saved["job_id"])).rowcount
                if changed != 1:
                    raise ValueError("Zapis wznowienia zmienił się.")
            else:
                db.execute("INSERT INTO pending(slot,job,snapshot,digest,finished) VALUES(1,?,?,?,0)",
                           (saved["job_id"], blob, digest))

    def advance(self, job, finished):
        with self.connection() as db:
            if db.execute("UPDATE pending SET finished=? WHERE job=? AND finished=?",
                          (finished, job, finished-1)).rowcount != 1:
                raise ValueError("Niespójny postęp frezowania w historii.")

    def require_z(self, job):
        with self.connection() as db:
            if db.execute("UPDATE pending SET needs_z=1 WHERE job=?", (job,)).rowcount != 1:
                raise ValueError("Brak zapisu do ponownego pomiaru Z.")

    def close(self, job, evidence=None):
        with self.connection() as db:
            if db.execute("DELETE FROM pending WHERE job=?", (job,)).rowcount != 1:
                raise ValueError("Zapis wznowienia zmienił się.")
            if evidence:
                evidence = {**evidence, "completedAt": datetime.now(timezone.utc).isoformat()}
                db.execute("INSERT INTO receipts VALUES(?,?)", (job, json.dumps(evidence)))

    def receipt(self, job):
        if self.path.is_file():
            with self.connection() as db:
                row = db.execute("SELECT evidence FROM receipts WHERE job=?", (job,)).fetchone()
                if row:
                    return json.loads(row[0])
