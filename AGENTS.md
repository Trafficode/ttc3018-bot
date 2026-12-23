# Raspberry Pi CNC host

## Product integration

For products using Tractor and this mill, work in the parent repository's
`tools/ttc3018-bot` Git submodule alongside `tools/pilo-tractor`. Use one pair
per product repository for all boards. Reuse these checkouts for CAM, tests
and fixes. Never create or maintain extra working copies for a product task.
The deployed controller has its own runtime installation.

Commit only on request and push only on request. For a requested full
publication, verify each changed tool on its own `origin/main` before
committing and pushing the parent submodule revisions. Git publication
does not authorize a machine restart or physical work.

## Host and machine

Keep deployable code, dependency versions and operator instructions in this repo.
Update the setup guide whenever host configuration changes. Distinguish tested
features from planned features. Never store credentials, private keys, Tailscale
state, Wi-Fi passwords or captured images in Git.

The operator starts all physical CNC work. Do not open the CNC serial port, jog,
home, probe, start/resume milling, enable the spindle, unlock/reset the controller
or change its settings without explicit task-specific authorization. Opening USB
serial can reset the controller. Only one sender may own that connection.

Before a reboot or service change that could interrupt CNC operation, confirm
the machine is idle and the operator is ready. Never enable public network
exposure or Tailscale Funnel. Camera and sensor access do not authorize CNC work.

The operator's probe lead is fixed to the spindle housing, not the rotating
cutter. It may remain attached during PCB milling. Do not require clip removal
in the V-bit profile test; its explicit start authorizes Z reference, mapping
and one automatic pattern cut. Keep wire-clearance instructions and all probe,
lease, Stop and machine-state interlocks. Agents still never start physical work
without a separate explicit operator request to perform that work.

Project XY setup uses one explicit "Ustaw tutaj zero X/Y" button while CNC is
connected and idle. Do not require disconnect/reconnect, thickness, finished CAM,
a second confirmation dialog, or a retain-zero alternative in that project flow.
Keep fresh position, Idle, G54, spindle-off and active-work interlocks.

The Project view uses "Wykonaj etap" as the primary action: one explicit operator
confirmation covers CAM preparation, fresh Z and machining for one mounted tool.
Never advance automatically across drill diameters or stages. Show the source
layout/probe plan independently of CAM; keep recovery actions secondary. A
"Tylko pomiar Z" diagnostic measurement must never authorize machining.

Project isolation may generate a pad/track reduction candidate when the
calibrated groove is wider than a copper gap. Local pad undercut is an allowed
machining compromise. Keep the actual groove width at the selected depth and
show the predicted copper loss so the operator can judge the remaining solder land.
Require explicit approval bound to the exact CAM and review IDs before loading
or probing. Remaining shorts, erased islands and severed conductors still block.
Never implement this by globally ignoring geometry checks or faking tool width.

Use common-line isolation for matching tool-width gaps between parallel
copper edges. Deduplicate partial and reversed cuts at one depth before
intentional joins. Preserve protected copper, distinct depths and overcuts.
Validate the rounded sweep with tests/test_common_lines.py and the Tractor
preview. See docs/development/cam-preparation.md.
Measure nearly parallel gaps over the actual overlap. Require matching
Gerber flash and net evidence for obround turns and a verified track
endpoint for shared routed lands. Check the spoke ends and the rounded NC.

Reuse a signal groove as an interior pour edge only with matching native
and measured clearances, verified Gerber ownership and mechanical inventory.
Keep pad reliefs, mounting clearances and full width for required connections.
Preserve a narrow strip with an independent full-width return on one
verified body. Also allow a single attachment if it leads only to unused
stock. Never use it to reach a pad, feed a track or connect two bodies.
With a matching groove, join perpendicular thermal slots around rectangular
pads using tangent moves. Replace the hooked ends of a clipped open side
only when the full radial gap remains covered. Protect the spokes, other
conductors and mechanical cuts. Do not cut floating stock just for being
narrow. Keep optional cleanup separate.
For a single clipped thermal end, use the actual clipping record and a
verified tangent turn. Preserve the opposite junction and spoke. Never
remove short cuts globally or hide protrusions in the preview.
Replace a local return onto a signal separator only after proving rail
coverage, both endpoints and the rounded sweep within the thermal gap.
For a return between two blind slots require both clipping records,
unique arms and full radial coverage. Check that widening does not
reintroduce local empty loops. A rounded pour tip on a blind stock
branch needs proof of a bare bank, clear of pads and strokes. Check
both cases against the final NC, cleanup and preview.
Allow NC rounding on a common line only where the unsnapped cutter fits
the original Gerber. Keep the local one-grid depth limit and combined
area budget. Recover verified thermal slots on fallback paths, including
trim-review candidates. Check the final rounded sweep before releasing NC.
Validate rounded paths, including both lane counts, using
`tests/test_pour_channels.py`. Never treat a floating remnant as a signal.

An additional isolation pass widens outward only. Preserve the validated
single-pass paths and never increase their copper loss, even with pad-trim
approval. Suppress extra lanes where adjacent copper leaves too little room.
Never split a wider virtual medial contour into inward/outward cutter lanes.

Only the operator may attest a physical groove measurement. Keep that explicit
confirmation bound to the exact calibration observations, cutting conditions and
depth. Editing those values clears the confirmation; old profiles start
unverified. Agents may simulate confirmations only in isolated test stores,
never mark a real machine's profile as measured or change its cutting model.

Project Z reference permits at most 10 mm travel; subsequent surface-grid
descents remain capped at 1.4 mm. Project probes use G38.3: only a coherent
PRB success=0, command acknowledgement and fresh Idle/unchanged WCO may end as a
recoverable no-contact result while retaining USB and XY. Never mark Z valid,
start cutting, retry automatically or reset zero on this result. Stop, timeout,
lost ownership, unexpected alarms and inconsistent position still abort safely.
Show current execution blockers separately from historical probe failures.

Use apply_patch for source edits. Keep documentation under docs/ in simple
English. Validate shell syntax, Python compilation and relevant hardware tests.
Do not describe a tested setup on one host as a validated fresh-image install.
