"""Persist read-only service diagnostics; never import or access CNC control."""

import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import signal
import subprocess
import threading
import time
from datetime import datetime, timezone
from urllib.request import ProxyHandler, build_opener

try:
    BOOT_ID = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
except OSError:
    BOOT_ID = None


def redact(value):
    """Never retain credentials, even if a later status adds nested fields."""
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items()
                if not any(word in key.lower() for word in
                           ('token', 'secret', 'password', 'authorization'))}
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def diagnostic_status(status):
    """Allowlist machine observations; exclude the operator token and images."""
    cnc = status.get('cnc', {})
    camera = status.get('camera', {})
    return redact({
        'cnc': {key: cnc[key] for key in (
            'connected', 'transport', 'fresh', 'awaiting_status', 'state', 'reason', 'position',
            'tcp_recovery', 'usb_console', 'project_recovery', 'project_history_error',
            'job', 'probe_triggered', 'probe_tested', 'probe_inverted',
            'z_probe', 'surface_map', 'calibration', 'project_cycle', 'project_datum') if key in cnc},
        'cnc_usb': status.get('cnc_usb'),
        'axisSettings': [line for line in cnc.get('info', [])
                         if re.fullmatch(r'\$10[012]=[\d.]+', line)],
        'camera': {key: camera[key] for key in ('ok', 'error', 'reason')
                   if key in camera},
        'cam_preparing': status.get('cam_preparing'),
    })


def open_log(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    logger = logging.getLogger('cnc-readonly-diagnostics')
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = RotatingFileHandler(directory / 'cnc-diagnostics.jsonl',
                                  maxBytes=10 * 1024 * 1024, backupCount=5,
                                  encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(message)s'))
    logger.addHandler(handler)
    return logger


def emit(logger, event, **data):
    logger.info(json.dumps({'time': datetime.now(timezone.utc).isoformat(),
                           'bootId': BOOT_ID, 'monotonic': round(time.monotonic(), 3),
                           'event': event, **data}, ensure_ascii=False))


def host_link():
    """Local counters only. No ping, network scan or opening of device files."""
    snapshot = {}
    try:
        rows = Path('/proc/net/wireless').read_text().splitlines()
        for line in rows[2:]:
            interface, _, data = line.partition(':')
            stats = data.split()
            if len(stats) >= 10:
                snapshot[interface.strip()] = {'signalDbm':float(stats[2]), 'retryDiscards':int(stats[7]),
                                               'missedBeacons':int(stats[9])}
        for path in Path('/sys/class/hwmon').glob('*/in0_lcrit_alarm'):
            if (path.parent/'name').read_text().strip() == 'rpi_volt':
                snapshot['piUndervoltage'] = path.read_text().strip() == '1'
    except (OSError, ValueError):
        pass
    try:
        stats = subprocess.run(['ss','-tinH','dst','192.168.1.20:23'], capture_output=True,
                               text=True, timeout=1, check=True).stdout
        snapshot['tcp'] = dict(re.findall(r'\b(rtt|rto|unacked|lost|retrans|bytes_retrans|bytes_sent):([\d./]+)', stats))
    except (OSError, subprocess.SubprocessError):
        pass
    return snapshot


def journal_source(entry):
    message = str(entry.get('MESSAGE', ''))
    if entry.get('_TRANSPORT') == 'kernel':
        return 'kernel' if re.search(r'ch34[01]|ttyUSB|USB disconnect|reset .*USB device|under.?voltage|voltage normal|wlan0|brcmf', message, re.I) else None
    if entry.get('_SYSTEMD_USER_UNIT') == 'ttc-monitor.service':
        return 'monitor' if re.search(r'\bCNC\b|\bGRBL\b|PCB project request failed|Traceback', message, re.I) else None
    return None


def follow_journal(process, logger):
    """Mirror only the existing monitor unit's journal, without changing it."""
    for line in process.stdout:
        try:
            entry = json.loads(line)
            source = journal_source(entry)
            if source:
                emit(logger, 'service_log', source=source, message=str(entry.get('MESSAGE'))[:1500],
                     journalTime=entry.get('__REALTIME_TIMESTAMP'), cursor=entry.get('__CURSOR'),
                     journalBoot=entry.get('_BOOT_ID'), priority=entry.get('PRIORITY'))
        except (ValueError, TypeError):
            continue


def start_journal(logger):
    journal = subprocess.Popen([
        'journalctl', '-b', '--follow', '--since=-2min', '--output=json', '--no-pager',
        '_SYSTEMD_USER_UNIT=ttc-monitor.service', '+', '_TRANSPORT=kernel'],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    threading.Thread(target=follow_journal, args=(journal, logger), daemon=True).start()
    return journal


def main():
    os.umask(0o077)
    directory = Path.home() / '.local/share/bark-beetle/diagnostics'
    logger = open_log(directory)
    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())
    emit(logger, 'recorder_started', intervalSeconds=2)
    journal = start_journal(logger)
    opener = build_opener(ProxyHandler({}))
    previous, last, last_host, link_state = None, 0, 0, None
    try:
        while not stop.is_set():
            if journal.poll() is not None:
                emit(logger, 'journal_restarted', exitCode=journal.returncode)
                journal.stdout.close()
                journal = start_journal(logger)
            try:
                with opener.open('http://127.0.0.1:8766/api/status',
                                 timeout=3) as response:
                    current = diagnostic_status(json.load(response))
                cnc = current['cnc']
                link = (cnc.get('connected'), cnc.get('fresh'), cnc.get('transport'), cnc.get('reason'),
                        cnc.get('tcp_recovery'), current['cnc_usb'])
                if link != link_state or time.monotonic()-last_host >= (10 if cnc.get('connected') else 60):
                    emit(logger, 'host_link', **host_link())
                    last_host, link_state = time.monotonic(), link
                if current != previous or time.monotonic() - last >= 60:
                    emit(logger, 'status', **current)
                    previous, last = current, time.monotonic()
            except Exception as error:
                # Do not log HTTP bodies, request headers or credential values.
                current = {'errorType': type(error).__name__}
                if current != previous or time.monotonic() - last >= 60:
                    emit(logger, 'status_unavailable', **current)
                    emit(logger, 'host_link', **host_link())
                    link_state = None
                    previous, last = current, time.monotonic()
            stop.wait(2)
    finally:
        journal.terminate()
        try:
            journal.wait(timeout=3)
        except subprocess.TimeoutExpired:
            journal.kill()
        emit(logger, 'recorder_stopped')


if __name__ == '__main__':
    main()
