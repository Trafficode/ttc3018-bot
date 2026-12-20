"""One serial descriptor shared by the USB sender and idle firmware logging."""

import logging
from pathlib import Path
import re
from datetime import datetime, timezone


def firmware_event(line):
    """Keep only identifiable firmware events, never arbitrary serial output."""
    reset = re.match(r"^rst:(0x[0-9a-f]+)\s*\(([\w-]{1,48})\)", line, re.I)
    if reset:
        return "ESP32 reset " + " ".join(reset.groups())
    if "brownout detector was triggered" in line.lower():
        return "ESP32 brownout"
    if line.startswith("Guru Meditation Error"):
        return "ESP32 panic"
    if "watchdog" in line.lower() and any(x in line.lower() for x in ("triggered", "timeout")):
        return "ESP32 watchdog"
    marker = re.match(r"^(Grbl\s+[\w.\-]{1,32}|ALARM:\d{1,4}\b)", line)
    return marker.group(1) if marker else None


class UsbConsole:
    def __init__(self, path):
        self.path = Path(path)
        self.port = None
        self.partial = b""
        self.skipping = False
        self.last = None
        self.error = None

    def status(self):
        return {"active": self.port is not None, "last": self.last, "error": self.error}

    def open(self):
        import serial
        if self.port is not None:
            return False
        port = serial.Serial(port=None, baudrate=115200, timeout=.2,
                             write_timeout=1, exclusive=True)
        port.dtr = port.rts = False
        port.port = str(self.path)
        try:
            port.open()
        except OSError as exc:
            port.close()
            self.error = "Nie można otworzyć portu diagnostycznego USB."
            logging.warning("CNC USB console open failed: %s", exc)
            raise
        self.port, self.error = port, None
        logging.info("CNC USB console opened")
        return True

    def observe(self, chunk):
        lines = (self.partial + chunk).split(b"\n")
        self.partial = lines.pop()
        for raw in lines:
            if not self.skipping and len(raw) <= 512:
                event = firmware_event(raw.decode("ascii", "replace").strip())
                if event:
                    self.last = {"time":datetime.now(timezone.utc).isoformat(), "event":event}
                    logging.warning("CNC USB firmware: %s", event)
            self.skipping = False
        if len(self.partial) > 512:
            self.partial, self.skipping = b"", True
        return chunk

    @property
    def in_waiting(self):
        return self.port.in_waiting

    def read(self, size):
        return self.observe(self.port.read(size))

    def readline(self, size):
        return self.observe(self.port.readline(size))

    def write(self, data):
        return self.port.write(data)

    def drain(self):
        if self.port is None:
            return
        try:
            available = self.in_waiting
            if available:
                self.read(min(available, 4096))
        except OSError as exc:
            self.error = "Utracono port diagnostyczny USB."
            logging.warning("CNC USB console unavailable: %s", exc)
            self.close()

    def close(self):
        if self.port is not None:
            self.port.close()
            self.port = None
            self.partial, self.skipping = b"", False
            logging.info("CNC USB console closed")
