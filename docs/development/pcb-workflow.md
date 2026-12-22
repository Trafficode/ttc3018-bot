# Guided PCB workflow

The default Project view uses independent **Ścieżki / Otwory / Obrys** stages.
See [project preparation](pcb-projects.md) for the current operator flow,
semantic THT import and API. Computer-aided manufacturing (CAM) runs in the
existing offline sandbox. It never opens USB or starts motion.

## Setup and output

Enter measured laminate thickness for every new stock setup. Refreshing a loaded
project restores its existing setup, not an assumed thickness for new stock.
The immutable CAM request captures independent tool profiles and setup values.
V-bit calibration is required only for isolation. The project uses one measured
thickness and shared X/Y; a profile selector appears only when needed.

In **Ścieżki**, new workspaces default to one lane with no junction
extension and zero overlap. Check previously saved settings before
comparing with Tractor. For a wider cut, choose two lanes with 50% or 75% overlap.
The second pass moves outward by 50% or 25% of the measured cutting width,
respectively. Tight areas may omit the extra pass. Changing the overlap
requires new CAM and a new review if copper removal needs acceptance.

The V-bit profile can divide its final depth into one to four equal steps.
Each step repeats the validated XY paths, including the selected outward
pass when applicable. All steps share the same Z map. One step is the
default for existing profiles. Changing the count requires a new calibration
and CAM. The final depth still determines the checked cutter footprint.

A V-bit profile can specify an outline feed. This adds one pass at the
profile's shallow isolation depth, just inside the board edge, during the
isolation stage. The validated path must avoid designed copper. The final
cut-out still has its own tool profile and execution step.

Configure feeds and tools once in Profiles, not on every board. Supply XY/Z feed
for the actual tools. Preset dropdowns cover all profiles. Drilling has four
fields. Outline includes step-down in its basic fields (initially 0.2 mm) and has
no Advanced section. Tab width is automatic: max(3 mm, diameter + 2 mm). Both simple
mechanical profiles use fixed S1000 control and operator-verified tool/backing.
See [machining profiles](pcb-profiles.md)
for parameter ownership, persistence and API details.

The mechanical engine supports semantic THT holes in new project packages and
round Excellon holes in legacy CAM. One program is generated per diameter from
0.3 to 4 mm. It supports the rectangular source outline with a
0.5–3 mm end mill. Slots and unknown parser warnings fail, rather than disappear.
The accepted Gerbonara 1.6.3 diagnostic about KiCad's explicit G90 command after
the header only describes command placement; other diagnostics still fail.
Coordinates use the exact isolation/outline transform, including the B.Cu mirror.

New drill tip depth is laminate thickness plus the entered tip overrun into
backing. The operator includes the entire point and required allowance in that
overrun and ensures adequate backing. There is no additional cone calculation
or automatic backing-thickness check. Old API recipes retain their previous
cone/allowance calculation until explicitly edited. The tool centre is one radius
outside the finished rectangle. Simple outline passes end at thickness minus
remaining material for a continuous skin, or thickness plus backing entry between
four side-centred tabs. The same remaining-material field sets tab height.
Full-through mode leaves no retained material. Cutter sweep reduces effective
bridge width near the boundaries. Thickness, overrun and retained material are
operator inputs, not measured or approved by the application.

When isolation is requested, its passing sweep check gates the whole sequence.
Mechanical-only jobs validate the board geometry without a V-bit model or an
isolation sweep claim. Output contains only the selected stages.
Full-through outline cutting requires explicit workholding confirmation.
Hashes cover every NC file, request, source ZIP, implementation and final report.

## Operator transitions

One mounting and G54 XY datum apply throughout. Each tool change is explicit:
confirm the tool and electrical reference, load the current operation, prepare Z,
then use the existing separate confirmation and manual Start. Nothing starts
automatically when a previous phase finishes. Flat tools use their recorded
mechanical parameters and the existing Default profile, never V-bit compensation.
The application switches that profile only on the operator's explicit stage load.

Isolation requires a fresh grid of at least 3 by 3. Every drill change requires a
fresh reference and four frame corners in the guided Project view. The legacy
manual drilling flow uses a one-point Z probe. Both bind to the exact loaded
job and unchanged work offsets. The operator's tip overrun includes the
required allowance; there is no separate uncertainty field or allowance gate.
Old API recipes keep the preceding-map spread plus uncertainty check.

Guided outline probes the reference and four corners on the uncut copper
frame. The optional edge midpoints and legacy manual outline use an eight-point
perimeter. The setup requires at least 2 mm of supported blank beyond each edge,
safe clamps and verified electrical continuity. The centre is virtual only in
the interpolation lattice in eight-point mode. The guided frame surrounds the
entire program, including any internal mounting holes. Do not use disconnected
PCB copper, holes or milled grooves as electrical references. A removable touch
plate with thickness compensation is not implemented by this flow.

The server requires the fresh matching map, correct perimeter mode, unchanged XY,
and original CAM parameters at Start. It rejects feed/depth overrides and repeated
Starts of a completed/stopped/failed flow operation. Reloading an incomplete stage
creates a new job and requires new Z preparation. Existing exclusive sender,
controller-status, confirmation, pause/stop and surface-offset checks remain active.

## Persistence and API

Choose **Karta SD (Wi-Fi)** under **Przygotowanie PCB**. The project keeps this
choice on the Pi. **Zmierz Z dla SD** prepares the toolpaths and starts
measurement. **Start z SD** is a separate operator approval after parking.
The mobile project list reopens after reload and provides an entry to the
running stage. Longer forms use buttons to turn pages inside the bottom panel.

Use **Opcje** in a project to start a new board or finish the current project.
Starting over opens the isolation stage with a fresh setup. Finishing returns
to the project list. Reopening the finished project starts with a fresh
board and the saved project presets. Both actions keep machining history and
require an idle controller if connected. They send no machine commands.

The project shows missing prerequisites next to the start controls. Select an
item to open the corresponding PCB setup, tool, probe settings or geometry.
On mobile, **Pokaż wszystkie** opens the full list when space is limited.
Waiting for fresh status is shown separately from operator actions. The
standalone Z measurement has its own prerequisites and never starts machining.

The experimental SD delivery mode is also available through the service. In
`POST /api/pcb-projects/execute`, pass `delivery: "sd"` with the usual project,
tool and confirmation data. The Pi probes the selected tool against the same
surface plan and parks at project X/Y zero, 2 mm above the measured surface.
It then waits for a separate, operator-confirmed `project_sd_start` action
with the current `cycle_id`. A configured pause within a stage uses the
same low parking position. The final SD file lifts 15 mm higher at the
parking point for a tool change. Streamed isolation and drilling also
return at travel height before lifting to 17 mm above the measured surface
at the tool change point. Verify there is enough upward Z travel before
starting the stage.

For SD stages and streamed passes with a stop at X0 Y0, keep conductive
copper accessible at the origin. If both the first Z touch and the grid
miss the origin, the Pi probes X0 Y0 immediately after the reference touch.
This extra touch uses the grid descent limit of 1.4 mm and leaves G54
unchanged. Its measured height sets the parking level and contributes to
travel clearance. The original grid still determines all cutting heights.
Missing contact stops the cycle before the grid. Check the copper and the
probe circuit before starting a new measurement. A diagnostic Z-only scan
does not add the parking touch.

After replacing the tool, start the next stage with its existing button.
Check that the new tool has more than 10 mm of clearance before confirming.
When the tool is at the confirmed exchange position, the panel jogs Z
down 10 mm, checks Idle at the lower position, and starts Z probing.
X/Y and work offsets stay unchanged during the jog. In SD mode, starting
machining after the probe still requires **Start z SD**. Keep V-bit outline
cuts in a separate stage before choosing SD delivery.

### Recover a scheduled SD stop after a controller reset

The controller can lose machine coordinates on a hardware restart. If Wi-Fi
is unavailable, first check the work at the machine. Only use **Zapisz postój**
after the whole indicated file has finished, both axes and spindle have stopped,
and you have independently verified project X0 Y0 and a 2 mm tool gap above
the copper. The first file can start and end at the same point. The position
alone does not prove that the file finished. If uncertain, cancel.

The offline confirmation records the boundary between two files without
contacting the controller. Wait for the saved confirmation before a manual
reset. Leave the stock, tool and axes untouched. The Pi keeps trying Wi-Fi.
If the original coordinates return, use normal file confirmation.

After a hardware restart, **Odtwórz XYZ** requires a new physical check.
It is restricted to scheduled isolation stops, a matching controller profile,
Idle, M5, G54, clear probe, no active SD file and machine XYZ at reset zero.
One G10 L20 command assigns the saved park coordinates to the current position.
It changes the persistent G54 offset. No axis moves and the spindle stays off.
On an uncertain reply, **Sprawdź G54** only checks the readback. A mismatch,
alarm, missing confirmation or changed setup blocks recovery. The Pi keeps the
original compensated files and invalidates the old live surface. Check the
next pass number and use **Następny plik** separately. Never use **Ponów plik**
to advance to another pass.

Consecutive isolation passes share one file uploaded over HTTP. A configured
operator pause starts a new file. Depth, feed and spindle power remain per
pass. The outline and its mounting holes use one file, as does each drilling
diameter. The Pi polls the active filename and retains confirmed progress
at file boundaries. Read progress within a file is informational.
The project panel estimates machining time for the current tool after CAM.
After Z mapping the SD estimate uses the compiled files, their feeds,
retracts, dwells and parking moves. It excludes probing, uploads and time
waiting for an operator. A compact time curve for each file maps its read
percentage to approximate remaining work across files. The controller can
read ahead of motion. Hide this estimate during lost contact and verification.
Timing never confirms completion or authorizes movement.
A lost Wi-Fi link triggers
status-only reconnection with no attempt limit. If the link drops before a
file start was sent, the Pi checks Idle, parking position, work offsets,
spindle state and the live Z map. A verified setup returns to the start
button and waits for operator confirmation. The Pi sends a file start
once and requires the completion event, fresh Idle and the expected final
position before advancing. It saves the `SD Print Finish!` event with the file and pass
index as soon as it arrives. After a lost connection it uses that saved event to
finish checking position, spindle state and work offsets. A TCP welcome message
is treated as part of reconnection. An explicit controller alarm still requires
review. The live status response does not replay the completion event. If the
event was missed, an observed SD file at its expected end position can be
confirmed by the operator. Before accepting, the Pi checks fresh Idle, the
exact file and position, open probe input, spindle off, G54 and unchanged
work offsets. It records the operator's confirmation and advances to the
next file. A configured pause still requires a separate start. Alarms and
controller resets block this option. The saved plan and review survive a Pi
service restart. After a restart a pass never starts without a new operator
confirmation.
An unconfirmed file can be retried from its beginning if the controller is
idle at the saved start position with unchanged offsets and no alarm or
reported reset. Retrying preserves previously confirmed files.

On project isolation, the execution copy joins straight cuts with the same
direction and feed. It checks the interpolated Z map within each grid cell.
Under **Ustawienia → Kompensacja Z**, set the allowed deviation as a percentage
of current cut depth with a minimum and maximum in millimetres. By default
it is 10% with a 0.005 mm cap. A minimum segment length applies to subdivisions
added by the Z map. A value of zero disables the minimum. The execution copy
keeps CAM corners, feed changes, retracts and short moves required by geometry.
If the map cannot be followed with the selected limits, preparation stops
before cutting. The saved settings apply to new execution files. They leave the
probe grid and already prepared or uploaded files intact.
The `project_sd` status exposes the current state and last observation.
`project_sd_pause`, `project_sd_resume` and `project_sd_reconnect` also
require an explicit confirmation for the current cycle. Stopping while
offline ends retries and leaves the machine stop unconfirmed. Verify the
installed controller firmware and SD card on a supervised bench before
using this mode for cutting. The CNC-Boot bench test with firmware
`1.1h.20250722` verified HTTP upload, native file start, both axes, return to
the start position and the firmware completion message at a fixed Z, with
the spindle off.

The final report includes `sequence` and `material`. Programs are stored beside
the immutable isolation result. `progress.json` is separate mutable execution
evidence, with exact sender job IDs, completion events and the original XY offset.
Only an actually completed matching job in this server session advances progress.
Browser closure does not mark completion. Restart or file replacement requires
reloading the unfinished operation. Manual checkboxes cannot skip a phase
in a streamed job.

Operator routes, with the existing token and same-origin POST checks:

- GET `/api/cam/flow/:id`: progress, updated from sender completion.
- POST `/api/cam/load-stage`: id, index, confirmedTool, confirmedReference.
- POST `/api/cam/prepare`: source identity, calibrated-profile fingerprint,
  `operations`, `processProfiles`, `material` and explicit confirmations.
  The server resolves saved tool values; browser tool overrides are ignored.

The collection ingestion token cannot access these routes. The old isolation-only
API remains compatible; the UI prepares selected operations. Existing completed
isolation results remain history and become stale when implementation hashes change.
Changed machining profiles mark their results stale and block both loading and
Start, including a program already loaded before the profile was edited.

## Verification limits

Tests cover real Gerber/Excellon fixtures, mirror/datum, drill grouping, drill-tip
depth, outside offset, pass depths, skins/tabs, missing thickness, thin backing,
eight-point interpolation, sender-based progress and fresh-Z Start gates. Target
acceptance generates all operations in the actual sandbox with CNC disconnected.
No physical probing, spindle or cutting acceptance has been performed. The
Miniroom isolation findings still block production preparation; this change does
not alter native PCB geometry or grant manufacturing approval.

On 2026-11-09, all 144 Python tests passed on the target, together with the
controller UI, surface-map, eight-point flow and PWA lifecycle JavaScript checks.
The actual private-device worker generated a four-operation fixture (isolation,
two drill diameters, outline) in approximately 0.18 seconds. This small-fixture
timing is not a full-board benchmark. No program was loaded into the real sender.
Browser checks at 1440 by 1024 and 390 by 844 verified required thickness, depth
calculation, retention selection, stage loading, point-Z gating and the eight-point
outline view. Execution/probe states used intercepted HTTP and actual worker
reports; physical-action POSTs were intercepted and none were attempted.
The active-step panel links directly to the existing map/zero preparation views.
The header shows the mechanical operation's actual CAM depth rather than the
Default V-profile depth. No page errors or horizontal overflow were found.
Scoped deployment compared source hashes, tested a separate tree, backed up every
replaced file and restarted only a disconnected station with an empty job.
The milling and relay HTTPS endpoints both continued to return HTTP 200.

The later compact-UI/profile change passed 152 Python tests and desktop/phone
browser checks. A saved recipe was also resolved into a real offline-worker
fixture with four operations; station profiles and the sender were untouched.

The independent-tool update on 2026-11-13 passed all 161 Python tests on the
target, the nine existing JavaScript check scripts, and desktop/phone browser
checks. The actual private-device sandbox generated drilling-only, outline-only
and full-sequence fixtures. Browser checks verified custom-value focus, percent
conversion, separate advanced sections and drilling without V-bit calibration.
Station profiles and physical CNC controls were not used by these tests.

The simplified drilling update passed 168 Python tests on the target, all nine
JavaScript check scripts and desktop/phone browser checks. Actual sandbox runs
used a temporary saved four-field profile: 1.6 mm stock plus 0.6 mm tip overrun
produced exactly 2.2 mm tip depth for both source drill diameters, with S1000.
Legacy profile data stayed unchanged until an explicit reviewed save. No actual
station profile, USB connection, spindle or physical movement was used in testing.

The simple outline update passed all 176 Python tests on the target, nine
JavaScript check scripts and browser checks for all three retention modes at
desktop and phone sizes. Profiles saved without opening Advanced. Tests covered
resetting overrides, conditional fields, exact depth previews and through-cut
workholding confirmation. The real private-device sandbox produced skin, tabs
and through fixtures using only basic settings and server defaults. No test
profile or NC program was inserted into the station's actual operator stores.
