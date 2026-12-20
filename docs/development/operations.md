# Operations and troubleshooting

Run commands from the repository root. Stop monitoring before using standalone
camera or DHT22 tests; otherwise readers will compete for the same devices.

| Task | Command | Effect |
| --- | --- | --- |
| Static validation | `bash scripts/check.sh` | No hardware access |
| Host inventory | `bash scripts/diagnose.sh` | Read-only; no CNC connection |
| DHT22 check | `bash scripts/sensor-test.sh --gpio 16` | Samples only selected sensor pin |
| Still image | `bash scripts/camera-snapshot.sh` | Captures one image in `.local/captures/` |
| Install monitoring | `bash scripts/install-monitor.sh` | Enables user monitoring service |
| Service status | `systemctl --user status ttc-monitor` | Shows camera/sensor service |
| Service logs | `journalctl _SYSTEMD_USER_UNIT=ttc-monitor.service -n 50` | Shows capture and worker failures |
| Stop monitoring | `systemctl --user stop ttc-monitor` | Stops monitoring and the CNC service |

The dashboard shows temperature, humidity, sample age and camera health.
The light workshop layout uses warm gray surfaces and amber selection marks.
The header shows connection status, telemetry and the explicit Connect action.
A shared G54 axis readout sits above the camera on the left and tools on the
right. The tools have tabs for movement, material zero, files and spindle.
Tabs support click, arrow keys, Home and End. At widths up to 760 pixels,
the readout, camera and tools stack vertically; the page can scroll without
cutting off controls. Touch jog buttons are at least 48 pixels across, with Z
separated from X/Y. Step selection uses 0.1, 1 and 10 mm radio buttons.
Tab and step changes do not send hardware commands. Disconnected controls
stay disabled; file upload works without USB and Start requires CNC.
The manual panel opens one link only after an explicit Connect action.
Wi-Fi is the default and connects directly to `192.168.1.20:23`. USB is
an alternative with an exclusive 115200-baud connection and DTR/RTS low.
Opening USB can still reset the controller, so the panel waits seven seconds
on USB before querying it. Both transports read status,
firmware, settings and modal state without changing
settings. Expected spindle scale is 1000 and laser mode is disabled.
Manual controls: one-axis jog (up to 10 mm, 1–300 mm/min), G54 material zero
and spindle on/off. Power is the controller scale, not measured RPM.
Commands require fresh Idle status and G54 coordinates. Jog cancel is available
while moving; it is not an emergency stop. No automatic homing, probing, unlock,
reset or reconnect exists. Unknown work positions remain dashes; cached work
offsets are discarded after zero changes and connection failures.
File upload and operator-started execution are implemented; hardware acceptance
remains pending. See [supported G-code and controls](file-jobs.md).

First supervised test: confirm clear travel and keep the physical power switch
within reach. Connect, check Idle, select 0.1 mm at 100 mm/min and click X+ once.
Verify direction and movement before other axes. Do not test Z towards the bed
until there is safe clearance. Zero requires a physically established material
reference. Never use power-on machine coordinates as a permanent reference.
The agent does not send movement or spindle commands for bench testing.
Network loss does not guarantee spindle stop: use the physical switch when needed.
It hides numeric sensor readings when failed or older than 20 seconds.
Camera images older than five seconds are unavailable, never passed off as live.
The pause button disconnects the browser's video stream but does not stop the
shared camera worker or the sensor. Network loss clears readings in the browser.

For an agent, prefer `GET /api/status` and `GET /camera.jpg` rather than watching
every frame of `/camera.mjpg`. Status includes the last successful UTC timestamp,
age, error and a health flag. A cached value with `ok=false` is not current data.
Unavailable snapshots and exhausted stream slots return HTTP 503.
POST `/api/cnc/action` accepts only allowlisted manual actions and a random
`X-PiloMill-Token` returned by same-origin status. This prevents cross-site
requests; it is not a separate login or an agent/human permission boundary.
Tailnet users with portal access can control the machine. Never grant untrusted
users access. Unknown actions are rejected. Commands are never retried after
timeout; their outcome may be unknown. Connection errors invalidate control.
Polling alone cannot open the USB port.
Hardware-free unit tests run via `bash scripts/check.sh`.
Frontend connection-state tests run via `node tests/test_web.cjs` on a workstation
with Node.js. They use simulated HTTP and DOM objects, never CNC hardware.

The header shows `Połącz CNC` while disconnected and `Rozłącz CNC` while
connected. Connecting and disconnecting have disabled progress states. USB
ownership (`connected`) is separate from reading freshness (`fresh`); stale
data hides coordinates and disables manual controls without claiming that USB
is closed. Network failure shows an unknown CNC state and disables connection
actions until status returns. Station settings control automatic Wi-Fi reconnect.

Explicit disconnect queries current status and modal state, requires Idle and
M5, then releases control and clears cached coordinates and identity. An open
USB descriptor remains available for diagnostics. Busy status or an
active/unknown spindle mode rejects disconnect. The
operator must physically confirm spindle stop: disconnect never sends M5 and
does not stop the spindle. No settings, motion or reset commands are sent.
During manual Wi-Fi operation a late position report hides coordinates and
blocks the next move. After two seconds the service waits up to two more
seconds for the same status query. This applies to idle polling and the
position read after an acknowledged jog. The panel still allows jog cancel.
A closed socket is reported immediately. Missing command acknowledgements,
probe cycles and machining keep their existing failure handling. The service
never repeats a jog. The journal records link losses and successful TCP returns.

Run `timeout 30s .venv/bin/python scripts/monitor-smoke.py` for a live local
acceptance test: fresh sensor data, a valid snapshot and at least two video frames.
This uses the existing service, not competing hardware readers.

If `journalctl --user` has no journal files on Raspberry Pi OS, use the system
journal filter in the table; it was verified on this host with the `adm` group.

The header shows USB removals and returns for the CNC adapter since the page
loaded. The service observes udev tty events and checks the device path again
1, 3 and 6 seconds after removal. Reloading only resets the displayed counts.
USB events remain in the monitor journal. Changing the connection method
requires an explicit disconnect and connect. A stopped test cannot resume
over a new connection.

Sensor test returns success after three valid reads, failure otherwise. It retries
up to ten times, 2.5 seconds apart, with a 40-second process limit. JSON
(JavaScript Object Notation) records include a UTC timestamp and units.
No result is silently substituted when the sensor fails.

If SSH times out, check Pi power, `tailscale status`, `hostname -I` and
`systemctl is-active ssh` locally. Do not change client keys on a network timeout.

If no camera appears, disconnect power before checking ribbon seating and cable
orientation. Confirm the actual sensor model before changing a driver overlay.
Never connect or disconnect the ribbon while powered. If the camera is busy,
identify the existing capture owner instead of killing arbitrary processes.

If DHT22 reads fail, check `DHT_GPIO=16` in `.env`: header label GPIO16 is
physical pin 36, while physical pin 16 is GPIO23. Check 3.3 V supply,
common ground, module pull-up and `gpio` group membership. Do not run two
sensor readers at once. Keep DHT22 away from the Pi CPU heat and CNC dust.

Update using `git pull --ff-only`, then run checks. If Python dependencies change,
stop monitoring before running bootstrap without `--install-system`.
Review dependency changes before applying them. Restart with
`systemctl --user restart ttc-monitor` after a reviewed code/config update.
Use the dashboard endpoints for hardware verification while monitoring is active.
Keep captures, logs, credentials and local configuration outside tracked files.
Record new system packages and service setup in the setup guide when implemented.

To disable autostart use `systemctl --user disable --now ttc-monitor`.
To remove only this private Serve route use
`sudo tailscale serve --http=8765 off`; do not use `serve reset` on a shared host.
Linger may also support other user services; do not disable it indiscriminately.

## Operator dialogs and messages

Project stages over Wi-Fi and USB save the original program, compensated moves, profile,
work offsets and measured grid in the service's local SQLite database. Each
retract ends one isolation track, drill hole or outline pass. The sender waits
for acknowledgement and Idle, then commits that boundary before continuing.
Open Projects after a link failure or service restart. Confirm the same board,
fixture, tool and reference. Resume repeats the first unconfirmed unit. After
the last confirmed retract only the end of the program and any tool return remain.

If Z is uncertain, go to the saved reference X/Y, then select **Zmierz Z do
wznowienia**. The service measures the original grid again and rebuilds the
compensation. Start the remaining work separately over the original transport.
**Usuń zapis wznowienia** abandons the pending operation. Checkpoints apply
to project stages. Restarting the service requires a new operator connection.

The monitor journal records the failure type, last reported position, accepted
commands, last completed track and the attempt to stop/reset the controller.
Station settings allow travel clearance from 0.5 to 10 mm and can disable
automatic TCP reconnect. Up to ten reconnect attempts are spaced two seconds
apart. The header shows link losses, restored connections and resumed cuts
since the page was opened. The operator can enable automatic resume for trace
isolation in the station settings. It requires a confirmed stopped position between tracks, unchanged work offsets
and the original map. Restarting the process requires explicit recovery. If loss occurs mid-track, the panel offers manual recovery.

Connection, disconnection, Start, Resume, material-zero changes and spindle start
use an in-panel confirmation dialog. Initial focus is Cancel; Escape cancels.
No command is sent before confirmation. After confirmation the panel fetches
current status again and rejects changes to the job, readiness or reported
position rather than sending an outdated action. The backend checks still apply.

Pause, Stop, jog cancellation and spindle off do not require a dialog. Resume
confirmation includes an immediate Stop button while a job is active. Brief
success messages report accepted or requested actions, not physical verification.
Command errors remain in the topbar notice until acknowledged. CNC alarm, job
failure, stale CNC reports and lost panel contact remain visible while the
underlying condition persists. Acknowledging a command message sends no command.
The topbar owns connection state, positions, environment and the current notice.
Its PROBE indicator reports digital contact without moving any axis. The Zero
tab also offers guarded single-point probing; see [probe workflow](z-probe.md).
Its details disclosure contains session history. There are no separate tool
status messages or floating toasts. See [frontend source and spindle preset](operator-ui.md).

The RPi continues the approved operation over Wi-Fi or USB after all panels
close. Opening the panel reads the selected project, tool, stage and progress.
Pause and Stop are available on every connected operator panel. Returning to
a paused job or starting another stage requires an operator decision.

The RPi stores the selected setup, tool choices, stock thickness, grid,
isolation width and manual controls in its private project data directory.
Each device can browse its own tabs. An edit or Start from an out-of-date
screen is rejected.
