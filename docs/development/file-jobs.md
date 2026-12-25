# G-code file jobs

Persistent packages from Tractor are selected through **Z kolekcji** beside the
disk-file workflow. See [local collection](file-library.md) for the transfer and
storage contract. Import does not replace the current in-memory job.

Use raw files for preview and diagnostic measurement. An upload never
opens a connection or executes a command. The panel rejects raw program
starts. Use [PCB projects](pcb-workflow.md) for machining from SD. The
in-memory file is lost on service restart. Active and paused jobs block
manual actions and file replacement.

## Input

One tool per file; .nc/.gcode/.tap/.ngc, ASCII, maximum 1 MiB, 60,000 commands and
78 normalized characters per line. Semicolon/non-nested parenthesis comments
are removed. Supported G words: G0, G1, G4 P0..10, G17, G21, G40, G49, G54,
G80, G90, G94. Supported M words: M3, M5, M2, M30. Other letters: X/Y/Z, F, S, N.
Uploaded files limit F to 1..300 mm/min and S to 0..1000 controller units.
Only internal mapped isolation travel may use a higher requested Z speed.
The execution parser requires a generated vertical move with the exact
station rate. It rejects inherited high feed on any following feed move.
SD export and restart validation use the same snapshot. Checkpoints remain
at full retraction and recovery starts with an absolute clearance move.

Declare G21 G90 G94 G54 before motion. First move: G0 Z>0 without X/Y. First
XY move supplies both axes. G1 requires F; M3 requires positive S. A separate
M5 line and off-spindle end state are required. No code follows M2/M30.
Arcs, probing, homing, unlock, settings, macros, incremental/inch modes, canned
drill cycles, T/M6 and coordinate-offset changes are rejected. Use a linear GRBL
CAM post and separate files per tool. Add G54 to a reviewed header if CAM omits it.

See [CAM export preparation](cam-export.md) for the export contract and a
spindle-off octagon format example. Actual CAM output must be checked separately.

Bounds describe programmed endpoints, not tool diameter or the initial move from
the current position. Coordinates are restricted to ±300 X, ±180 Y and ±20 Z mm.
These are application limits, not calibrated travel limits or collision detection.
The operator checks clamps, backing, zero and safe clearance before Start.

## Internal sender

The details below describe the underlying job engine and historical stream
tests. The panel does not expose a stream start or a raw-file feed override.

### Per-job XY feed

The Milling view offers original file feeds or an explicit XY feed of 1–300
mm/min, with numeric input, slider and 50/75/100/150 presets. Start confirmation
states the selected value. Changing inputs never sends serial commands. A new
upload resets this choice to the original file. The selection is fixed at Start;
it is not a live controller override.

`job_start.xy_feed` is optional. The RPi validates it and prepares a separate
execution copy. It changes level G1 moves with actual XY displacement, preserving
Z-only moves, original ramps, G0, spindle settings and coordinates. Original
modal F values are tracked separately and restored explicitly on other G1 moves.
This avoids a horizontal override accidentally speeding up a later plunge.
Feed selection runs before height compensation, so Z changes introduced by the
surface map keep the chosen horizontal feed. Both transformations pass the normal
program validator and retain original source-line numbers. The upload stays
unchanged. Job status reports `xy_feed`, `compensated` and original `z_feeds`;
an adjusted feed alone does not imply surface compensation.

If the program intentionally uses several horizontal feeds, an explicit value
replaces them all on level XY G1 moves. Choose original mode to preserve them.

### Serial execution

The existing CNC worker is the only serial reader. It sends one line and waits
for matching `ok`; push status messages do not consume ACKs. Fragmented replies
are accumulated. Progress counts accepted commands. Completion additionally
requires a subsequent Idle. Start requires connected USB, current Idle, known
work coordinates, G54, M5, matching file ID and operator confirmation.

Pause sends `!` and waits for Hold:0 or Idle; the spindle may keep running.
Confirmed Resume sends `~` with fresh status and waits for Run/Idle before more
lines. Stop sends hold plus GRBL soft reset, aborts and closes USB. Physically
check spindle stop, reconnect and establish zero again. No resume-from-line or
automatic reconnect exists. Software Stop is not a physical emergency stop.

The station runs the confirmed program even when every panel closes. Any panel
can request Pause or Stop. Resuming requires explicit confirmation.

Alarm, startup banner, error, status missing for three seconds, oversized reply
or ACK timeout aborts without retry. ACK timeout is 120 seconds while running;
exceptionally slow jobs may exceed it. A line may have executed before failure;
the original source line is retained. Service shutdown during a job attempts
hold/reset and discards it. No program starts on upload or service startup.

## Acceptance

Tests use an in-memory byte port and simulated HTTP/DOM: fragmented ACKs,
interleaved status, pause/resume, operation without a browser, alarms/reset/error, stale status,
timeouts, confirmation and manual-command exclusion. Hardware acceptance is
still pending. First test a short spindle-off file above the material with the
operator present, including Pause/Resume/Stop. Test spindle behavior separately
before cutting. The agent does not perform these physical tests.

[GRBL protocol reference](https://github.com/gnea/grbl/blob/master/doc/markdown/interface.md).
