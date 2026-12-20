"""Observe CNC USB presence through udev without touching the serial stream."""

import logging
import os
from pathlib import Path
import selectors
import subprocess
import threading
import time
from uuid import uuid4


class UsbPresence:
    def __init__(self, serial_path):
        self.serial_path = Path(serial_path)
        self.lock = threading.Lock()
        self.device_path = None
        self.last_event = None
        self.checks = []
        self.observation = {
            "epoch": uuid4().hex,
            "available": None,
            "disconnects": 0,
            "returns": 0,
        }

    def status(self):
        with self.lock:
            return {**self.observation, "checks_remaining": len(self.checks)}

    def _event(self, message, now):
        properties = dict(line.split("=", 1) for line in message.splitlines()
                          if "=" in line)
        action = properties.get("ACTION")
        device = properties.get("DEVPATH")
        if action not in ("add", "remove") or not device:
            return
        matches_link = str(self.serial_path) in properties.get("DEVLINKS", "").split()
        if not matches_link and (action != "remove" or device != self.device_path):
            return
        if self.last_event == (action, device):
            return
        self.last_event = (action, device)
        with self.lock:
            if action == "remove":
                self.device_path = None
                self.checks = [now + delay for delay in (1, 3, 6)]
                self.observation["disconnects"] += 1
                self.observation["available"] = False
            else:
                self.device_path = device
                self.observation["returns"] += 1
                self.observation["available"] = True
        logging.info("CNC USB %s: path=%s", "detected" if action == "add" else "removed", device)

    def _check(self, now):
        with self.lock:
            if self.checks and now >= self.checks[0]:
                self.observation["available"] = self.serial_path.exists()
                self.checks = [deadline for deadline in self.checks if deadline > now]

    def _listen(self, stop):
        with subprocess.Popen(
            ["udevadm", "monitor", "--udev", "--subsystem-match=tty", "--property"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as monitor, selectors.DefaultSelector() as selector:
            try:
                selector.register(monitor.stdout, selectors.EVENT_READ)
                available = self.serial_path.exists()
                self.device_path = None
                self.last_event = None
                if available:
                    tty = self.serial_path.resolve().name
                    try:
                        path = Path("/sys/class/tty", tty).resolve(strict=True)
                        self.device_path = "/" + str(path.relative_to("/sys"))
                    except (OSError, ValueError):
                        pass  # Removal events can also identify the adapter by its link.
                with self.lock:
                    self.observation["available"] = available
                buffer = b""
                while not stop.is_set():
                    if selector.select(timeout=0.25):
                        chunk = os.read(monitor.stdout.fileno(), 8192)
                        if not chunk:
                            raise OSError("udevadm monitor exited")
                        *messages, buffer = (buffer + chunk).split(b"\n\n")
                        for message in messages:
                            self._event(message.decode(errors="replace"), time.monotonic())
                    self._check(time.monotonic())
            finally:
                monitor.terminate()
                try:
                    monitor.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    monitor.kill()

    def worker(self, stop):
        while not stop.is_set():
            try:
                self._listen(stop)
            except OSError as error:
                logging.warning("CNC USB presence monitor unavailable: %s", error)
                with self.lock:
                    self.observation["available"] = None
                    self.checks.clear()
                stop.wait(5)
