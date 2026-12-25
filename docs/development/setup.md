# Set up another Raspberry Pi

For optional source-package copper isolation, also follow
[RPi CAM setup and limits](cam-preparation.md#install-and-verify).

## Target and prerequisites

Use Raspberry Pi 5 with 64-bit Raspberry Pi OS Trixie. The baseline was tested
with Python 3.13.5. It is not yet a validated unattended fresh-image installer.
Internet access and an operator with sudo permission are required for setup.

1. Write the OS image with Raspberry Pi Imager. Set your own username, hostname,
   Wi-Fi and Secure Shell (SSH) access. SSH provides the remote terminal.
2. With power disconnected, attach a Camera Rev 1.3 using a camera-specific
   22-to-15-pin cable for Pi 5. Attach DHT22 DATA to General-Purpose Input/Output
   (GPIO) 16, physical pin 36; power to 3.3 V, physical pin 1; ground to pin 6.
   GPIO numbers are not physical pin numbers. Check the sensor module labels;
   a bare sensor needs an external DATA pull-up to 3.3 V per its datasheet.
   Never connect a 5 V signal to a Pi GPIO. Disconnect CNC USB during setup.
3. Boot and install Git if needed: `sudo apt-get update` then
   `sudo apt-get install -y git`.
4. Clone and install:

```bash
mkdir -p "$HOME/github"
git clone https://github.com/Trafficode/ttc3018-bot.git "$HOME/github/ttc3018-bot"
cd "$HOME/github/ttc3018-bot"
bash scripts/bootstrap.sh --install-system
```

Without `--install-system`, bootstrap uses existing system packages and needs
no sudo. It creates `.venv` with system packages available, so Raspberry Pi's
`lgpio` driver remains accessible. Python dependencies use the checked-in
version lock. OS packages track the configured distribution repositories;
this is repeatable setup, not a bit-for-bit frozen OS image.

## Private remote access

Install Tailscale using its [official Linux instructions](https://tailscale.com/download/linux).
For the standard installer, download it, inspect it, then execute it:

```bash
curl -fsSL https://tailscale.com/install.sh -o /tmp/ttc3018-tailscale-install.sh
less /tmp/ttc3018-tailscale-install.sh
sudo sh /tmp/ttc3018-tailscale-install.sh
sudo tailscale up
tailscale ip -4
```

Complete account authorization yourself. Do not put an authentication key in
this repo. Each new Pi receives its own Tailscale identity and address; do not
copy the old host's Tailscale state or SSH private/host keys. Do not enable Funnel.

For agent access, create a dedicated client key outside this repository and add
only its public key to the Pi user's `~/.ssh/authorized_keys`, prefixed `restrict`.
Set `.ssh` permissions to 700 and `authorized_keys` to 600. Verify the Pi host
fingerprint in its local terminal with
`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` before the first remote login.
Use `IdentitiesOnly=yes`, `BatchMode=yes` and `StrictHostKeyChecking=yes`.
Do not disable host-key checks to resolve a connection error.

## CNC connection

On CNC-Boot the MKS DLC32 V2.1 uses its existing `1.1h.20250722` firmware
in Wi-Fi station mode. The panel defaults to `192.168.1.20:23` (raw GRBL
over TCP). Keep that endpoint on the private local network. The browser
continues to reach the Pi through Tailscale.

Open **Połącz** and choose Wi-Fi for PCB production from SD. USB remains
available for manual controls and diagnostics. The service opens one link
at a time. Reconnection restores status only. It never authorizes a cut or
resumes an old stream. Verify position and offsets before proceeding.

## Persistent, read-only CNC diagnostics

The monitor's stdout/stderr is already collected by the system journal. On the
tested Pi the journal is volatile; query it with
`journalctl _SYSTEMD_USER_UNIT=ttc-monitor.service` (a user-unit query alone may
show no entries). To retain troubleshooting evidence across reboots, install
`systemd/ttc-diagnostics.service` as a user unit and enable/start that unit only.
It does not require restarting the existing monitor or opening CNC USB.

The independent recorder reads loopback GET `/api/status` every two seconds
and follows CNC service events and relevant kernel USB, WLAN and voltage messages. It writes private, timestamped JSON
under `~/.local/share/bark-beetle/diagnostics/cnc-diagnostics.jsonl`, with five
rotated backups and a 10 MiB limit per file (approximately 60 MiB maximum).
It records changes in position, state, job/probe progress, errors and service
messages. Status credentials and camera images are excluded. A 60-second heartbeat
distinguishes a quiet controller from a stopped recorder. This is sampled
diagnostics, not an exact serial transcript or a replacement for controller logs.

Each record includes the host boot ID and monotonic time so clock corrections
can be distinguished from restarts. On link changes and every ten seconds while
connected, `host_link` records available RPi Wi-Fi signal and retry counters,
undervoltage and TCP retransmission/RTT observations from the existing socket.
USB presence and firmware boot events have distinct sources. The RPi voltage
indicator and wireless signal describe the host. A GRBL banner alone does
not identify the cause of an ESP32 reset. A job abort can itself send a reset.

USB presence monitoring starts automatically without opening the serial port.
The first confirmed **Połącz** opens USB for diagnostics when available. With
Wi-Fi selected this requires a fresh Idle report and M5 before opening USB.
Opening the onboard USB bridge may reset the ESP32. The monitor records received
ESP32 reset reasons, watchdog/panic, brownout, GRBL banners and alarms. On USB
it records from the sender's stream. When using Wi-Fi or after an operator
disconnect, the same descriptor listens without sending commands. Starting the
service and automatic network retry never open USB. After a service restart or
USB unplug, the next operator connection reestablishes USB diagnostics.

The helper never imports the controller, sends POST requests, loads a program,
changes connection state or moves the machine. Preserve deployed files before
updates. Restarting the monitor or Pi still requires the operator's explicit
confirmation of machine inactivity and readiness.

## Workstation probe settings

The gear button opens **Ustawienia stanowiska**. Project probing uses four
settings shared by all browsers.

| Setting | Range | Default |
| --- | --- | --- |
| Limit pierwszego zjazdu | 0.1–10 mm | 10 mm |
| Posuw sondowania Z | 10–60 mm/min | 20 mm/min |
| Wysokość przejazdu | 0.5–1.2 mm | 1 mm |
| Podnoszenie Z i ruch XY | 25–300 mm/min | 100 mm/min |

**Zaawansowane** contains the isolation Z compensation tolerances. The
first save creates `~/.local/share/bark-beetle/probe-settings.json`.
Saving requires a free workstation and sends no machine commands. An older
station inherits its XY rate for probing. Its original parking and profile
fallback settings are preserved.

Position the tool above the reference on intact copper. The first G38.3
search uses the reference limit. For each grid point the panel first lifts
to the last contact height plus the selected gap. The reference counts as
zero. Both lift and XY use the selected travel rate. The whole search from
there uses G38.3 at the probing feed. Each grid descent stops at most 1.4 mm
below the actual start, 0.4 mm below the last contact or 1 mm below the
reference, whichever comes first. A 1 mm gap allows up to 0.4 mm of local
drop. A 1.2 mm gap allows up to 0.2 mm. A missing contact ends the cycle.

Check flatness, clamps and wire clearance along the entire path. An unknown
rise between samples can exceed the gap even within the ±1 mm envelope.
The panel rejects offsets outside that envelope, contacts within 0.2 mm
of the start and a reported probe contact during XY. These checks cannot
predict a ridge between points. Only isolation measures the grid. Each new
drill diameter and the outline tool touch the original reference once.

### Machining travel

Choose retract, approach and machining feeds in the saved tool profile.
The map gap and shared probe travel feed do not change these parameters.

XY travel stays above the highest sampled point. After XY reaches each
contour, a controlled vertical feed ends at the interpolated local copper
height plus the chosen margin. The next move uses the original profile
plunge and depth. The planner handles the speed transition. When the
requested Z rate is at or below plunge, the whole descent uses plunge.
This option requires a valid complete map. Existing project checks block
execution with stale data or a changed work offset. Check clearance over
clamps and allow for residual mapping and machine errors. An example
threshold is not a measured accuracy guarantee. Neither these Z settings
nor the preview change probing, calibration, standalone NC or drilling.

The reference search limit also caps profile tests. Manual probes can have
shorter limits. Existing parking and calibration travel settings remain
independent of project mapping. XY rapid
blocks that also specify Z are split so the lift occurs before XY movement.
Pure Z moves and cutting ramps retain their purpose and feeds. With a map,
the travel plane clears the highest measured surface. Manual jog remains direct axis
positioning, with Z chosen by the operator.

A change to workstation settings invalidates completed Z preparation and
profile replay.

## Camera and sensor acceptance

Keep the stock `camera_auto_detect=1` in `/boot/firmware/config.txt` for the
official Camera Rev 1.3. Do not copy an entire boot configuration from another
host. No manual camera overlay or legacy camera stack is needed for our current
working hardware. A camera change can require a different profile.

```bash
bash scripts/check.sh
bash scripts/diagnose.sh
bash scripts/sensor-test.sh --gpio 16
bash scripts/camera-snapshot.sh
```

Verify that diagnostics lists OV5647, the sensor returns plausible temperature
and humidity, and the image is usable. A detected camera alone does not prove
capture works. A checksum-valid sensor response does not prove calibration.

The sample `config/host.env.example` records the chosen profile. It is not
automatically sourced: pass `--gpio` to the sensor command and use
`CAMERA_INDEX=0 bash scripts/camera-snapshot.sh` for camera selection.

Baseline test scripts do not start a persistent service, open a CNC port or reboot.
The portal starts with CNC disconnected. At the machine, use Connect CNC only
when idle and with the spindle off; opening USB may reset the controller.
Manual controls and the first supervised test are in the operations guide.
Reboot only after confirming the CNC is idle. For remote sudo, an operator can run installation
locally; do not weaken sudo restrictions just to let an agent install packages.

## Persistent private monitoring

After the separate hardware tests pass:

```bash
bash scripts/install-monitor.sh
loginctl enable-linger "$USER"
sudo tailscale serve --bg --http=8765 http://127.0.0.1:8766
tailscale serve status
```

The user systemd unit expects the checkout at `~/github/ttc3018-bot` and starts
on boot when user linger is enabled. If enabling linger needs authentication,
run `sudo loginctl enable-linger "$USER"` locally. No reboot is performed by
these commands. The unit runs as the normal user, not root, with no new privileges.
Tailscale Serve configuration persists independently of the user service.
Port 8765 must be unused and permitted by your tailnet access rules; review an
existing Serve configuration before changing it. Never reset unrelated routes.

Open the URL printed by `tailscale serve status` on a device connected to your
tailnet. Use its MagicDNS hostname, not the numeric IP: Serve routes by the HTTP
Host header and can return 404 for an IP URL. On the current host the URL is
`http://cnc-boot.tail6ec209.ts.net:8765/`; a replacement host gets its own name.
No router port forwarding is needed. The backend remains loopback-only even
if Serve cannot be configured, so authentication failure does not expose a LAN port.

To change the GPIO/camera profile, copy `config/host.env.example` to `.env`, edit
the two values, then restart only `ttc-monitor.service`. Systemd loads that file;
set `DHT_GPIO=16` for the header contact labelled GPIO16, physical pin 36.
The service must have this explicit setting; without the file/override the
legacy application fallback remains GPIO17. Physical pin 16 is GPIO23 and is
not the selected contact.
the one-shot scripts still use their explicit parameters. Do not copy credentials
or host-specific IP addresses into the template. Stop monitoring before running
the separate sensor or camera scripts: both devices must have one owner.

Sources: [Raspberry Pi camera software](https://www.raspberrypi.com/documentation/computers/camera_software.html),
[Adafruit DHT driver](https://docs.circuitpython.org/projects/dht/en/latest/),
[Tailscale Serve](https://tailscale.com/docs/reference/tailscale-cli/serve).
