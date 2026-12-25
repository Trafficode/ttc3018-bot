# Project-based PCB machining

The Project view selects a PCB project rather than a loose file. Tractor supplies
one revision-bound CAD ZIP with computed copper, semantic THT holes and outline.
The operator sets measured laminate thickness once and uses the permanent
**Ścieżki / Otwory / Obrys** selector.

The [built-in 3.3 V regulator demo](../reference/demo-3v3.md) is available in Projects
without a Tractor import. Its source is packaged with the application and
does not use a slot in the imported collection.

Each stage is independent. A missing profile, absent THT holes or failed isolation
does not block preparing another stage. Profiles are created in Profiles before
starting the job. Assign saved tools on the project dashboard.
**Przygotuj SD** confirms CAM and probing for one mounted tool over Wi-Fi.
Machining needs a second confirmation with **Start z SD** after parking.
Offline CAM preparation allows CNC disconnected or connected with a fresh Idle report. It never opens USB, disconnects, moves axes or changes zero.
Measured thickness remains editable with a freshly reported idle CNC connection.
Editing is locked during jobs/probes, preparation, pending commands or unknown
controller state. Entering a changed thickness clears the draft setup; the panel
prepares replacement stages while Idle. It never
disconnects the controller or changes a loaded machine program automatically.

**Przygotuj PCB** shows the board, milling side, origin, dimensions and selected
tool with an estimated time. Select a measured thickness or enter a custom
value with **Inna grubość**. Select the isolation grid from **Gęstość siatki Z**.
The magnifier on the drawing shows the probe plan. A warning opens the
corresponding check directly. Use **Sprawdź zwężenie padów** to review any
highlighted copper reduction. The back arrow returns to the profile picker
without closing the board. **Przerwij produkcję** requires confirmation.
See [interrupting a board](pcb-workflow.md#persistence-and-api).
### One surface per setup

1. In **Ścieżki**, set X/Y zero at the lower-left corner of the finished
   board as seen from the machined side. Move manually to X −1, Y −1 mm
   above intact copper outside the cuts. Verify probe contact and release,
   wire and clamp clearance, and the available Z travel.
2. Check the preview. The full grid extends 1.75 mm beyond each edge to
   cover the supported outline tools. Allow at least 2 mm of supported stock
   around the board. Every point must have electrical continuity to the probe.
   Choose 3–11 points per axis (default 5×5). The controller checks that the
   plan encloses the actual program before probing.
3. **Przygotuj SD** measures the reference, sets G54 Z and samples the grid.
   For a scan without cutting, use **Zmierz mapę Z bez frezowania** in the
   Ścieżki drawing preview. It requires the measured stock thickness and XY
   datum. It never runs CAM or starts a spindle. Check every contact location
   again if copper has already been removed.
4. Select **Otwory** or **Obrys**. These stages display the shared map status.
   Each explicit start measures only the mounted tool at the original reference
   (XY tolerance 0.01 mm). The new G54 Z accounts for the tool length.
   The same relative heights correct the entire job. No corner or edge scan
   is available, including during recovery. Each drill diameter needs a new
   tool change, confirmation and touch. No automatic stage or tool changes.
5. The final SD file returns to the
   reference with the spindle off. Wait for confirmed arrival and spindle
   stop before changing the tool. A failed cut never initiates a return.

The grid lasts only in the live controller session. Changing board, stock,
XY datum, grid dimensions or relevant probe settings, loss of connection or
position, and starting a replacement scan invalidate it. If missing, inspect
the setup and measure in **Ścieżki**. Unclamping or shifting the board requires
a new setup even if reported coordinates have stayed constant. A saved job
checkpoint remains specific to that job and cannot recreate the shared grid.
The probe lead stays on the spindle housing.

**Ponów przygotowanie** is a small secondary recovery action after CAM failure.

### Probe readiness and retry

The Project view lists every current condition preventing execution beside the
Start button. The same readiness result drives the disabled state and its text:
Wi-Fi for SD, fresh Idle, current coordinates, released probe input, live XY
datum, valid material/tool, source bounds, geometry and exact reduction approval.
Diagnostic measurement has its own smaller set of prerequisites. A failed older
cycle is historical evidence, not a permanent execution interlock. Recovery
details link to Move without moving or zeroing anything automatically.

Project execution and diagnostic probing authorize a first reference descent of
up to 10 mm below the current position, stopping at contact. The confirmation
shows current XY, start/target Z, limit and feed; work Z is not a measurement of
the physical air gap. Every project descent uses G38.3 from its first move.
Use the [station settings](setup.md#workstation-probe-settings) for the
gap above the latest contact and a shared feed for Z lift and XY travel.
Each grid descent is capped at 1.4 mm from its reported start. Manual
surface scans retain their own limits. All existing contact, modal, ownership,
coordinate and machine-state guards apply.

A missing contact is recoverable only after the controller
reports a coherent PRB success=0 at the commanded limit, acknowledges the command
and confirms fresh Idle, unchanged XY/WCO and a released probe. The probe and
cycle end without assigning Z or starting any machining. USB, XY, selected tool,
and CAM remain available. The operator
corrects the position/circuit and starts a fresh cycle; incomplete maps are never
reused. There is no automatic retry, withdrawal or move on this outcome.
Unexpected ALARM/error, bad probe coordinates, timeout, Stop or loss of controller status
still abort/reset/close as before because a stopped machine cannot be assumed.

`z_probe.attempt` retains phase (reference/grid), point number, start XYZ, target
Z, travel and feed in status/diagnostics. Failed-probe details show the old attempt
separately from current readiness. ALARM:5 means no contact in the programmed
travel, not a CAM rejection. The historical alarm can be acknowledged and clears
from the primary banner after reconnection with a fresh Idle and open input or a
new explicit start. It never grants a valid map or bypasses machine guards.

### Tight gaps and pad reduction

Project isolation first tries the original protected-copper contours. If they
cannot isolate the board, its isolated worker may compute a reduction candidate:
sampled boundary Voronoi territories share tight gaps at their approximate medial
line. A groove wider than the gap can intentionally undercut pad edges if the
operator approves the predicted loss and the remaining pads are suitable for
assembly. The actual calibrated diameter and fixed depth do not change. The emitted
rounded NC is checked again: each original connected copper island must still
intersect exactly one remaining conductor, and different islands cannot share
one conductor. Erased islands, split conductors and remaining bridges block.
Only copper loss and inaccessible detail become warnings in this candidate.
This planar check does not certify pad annular rings, current capacity or assembly.

The secondary **Przygotuj podgląd** action computes a missing preview after
material/tool selection, including while CNC is disconnected; it never probes.
The preview overlays predicted removed copper in red and quantifies its area.
`report.padTrimReview` contains the source/profile/program-bound review ID.
If approval is absent, the execute cycle ends in inactive `review` phase before
loading or probing. The operator must inspect the preview, tick the reduction
approval and explicitly start again. Approval is not persisted as a reusable UI
preference. Changing setup, stock, profile or CAM clears it. Both project loading
and legacy progress loading require `acceptedPadTrim: {camId, reviewId}` matching
the exact immutable result. Loading records a timestamped acceptance and binds it
to the job metadata; Start checks that binding. The source CAD is untouched.
Wide gaps retain the original program without a reduction approval. Legacy CAM
remains strict unless explicitly requested with `allowPadTrim: true`. Geometry
parser checks, source/artifact hashes, operator approval, XY, Z and Stop gates remain.

One setup binds the source package, measured thickness and live G54 X/Y offset.
All stages must retain that X/Y datum. Position with Move, select the project,
and press **Ustaw zero X/Y** below the measurement plan. This single
explicit click writes the zero immediately; no extra dialog, navigation action
or retain-existing-zero alternative is shown. No disconnect/reconnect is needed.
XY can be set before thickness and before CAM has been computed. The first
thickness assignment and all three stage calculations preserve that datum.
Set XY writes only G10 L20 P1 X0 Y0; retain confirms the existing datum without
changing coordinates. Both require fresh Idle, G54, M5, unchanged position and
operator confirmation. Both invalidate Z and force reloading a prepared tool.
The datum is the lower-left finished PCB outline corner viewed from the machined
side (already mirrored for B.Cu), not the corner of a larger stock blank.
A live in-memory datum identity gates project loading, probing and Start.
Disconnect/restart/manual XY changes or observed XY-offset drift invalidate it;
Z-only reference changes preserve XY. Changing thickness never moves or zeros
axes; replacing an already prepared thickness creates a fresh setup and requires
its XY confirmation. Entering the first thickness after zero preserves XY.
Completed operations remain historical evidence for that setup; use a new setup
for another stock blank rather than reusing completion from the previous board. A refreshed page restores the
loaded project and stage. A service restart invalidates loaded/probe evidence.
Completion comes only from the exact sender job, never from a checkbox.

## API and persisted state

Operator-only routes require `X-PiloMill-Token`; POST requires same-origin JSON:

- `GET /api/pcb-projects/preview?packageId=<id>` returns cached source copper,
  outline bounds and semantic holes without toolpath calculation or CNC access.
- `GET /api/pcb-projects?packageId=<id>` returns recent setups in `runs`.
- `POST /api/pcb-projects/setup`: `packageId`. Creates empty material metadata
  (`thicknessMm: null`, no stages) without any machine commands. Shared by zero
  and CAM setup so simultaneous UI requests cannot create two active setups.
- `POST /api/pcb-projects/prepare`: `packageId`, optional `setupId`, `stage`,
  `thicknessMm`, `profileId`, `fingerprint`, optional `confirmedThroughCut`.
- `POST /api/pcb-projects/xy`: `setupId`, `mode: set|retain`, `position: [x,y,z]`,
  `confirmed: true`. The explicit zero button is the operator confirmation.
- `POST /api/pcb-projects/execute`: setup/stage, thickness, selected profile
  ID/fingerprint, current position, isolation grid counts or the live
  `cnc.project_grid.id` as `baseMapId` for drilling and outline, `confirmed: true`,
  `fixed_probe: true`, `delivery: "sd"` and through-cut approval when applicable.
  Omitted delivery defaults to SD. Streaming is rejected. A reduction candidate
  additionally requires the exact
  `acceptedPadTrim` pair described above before any probing can begin. `/measure`
  only accepts isolation and never starts machining. Use `forProject: true`
  with thickness and the fixed reference to create a shared grid. A legacy
  diagnostic scan cannot publish its samples as a project grid.
- `project_cycle_stop` cancels the cycle, including preparation.
- `project_interrupt` requests the same stop after confirmation for a
  specific `setup_id` and `cycle_id`. The unscoped Stop stays available.
- `POST /api/pcb-projects/load`: `setupId`, `stage`, `confirmedTool: true`, and
  fresh `confirmedThroughCut: true` for full-through outline profiles.

Setups live in the private application data `projects/` directory. Each stage
references an immutable CAM attempt. Source/profile/implementation/artifact
hashes remain checked before loading. The existing isolated CAM worker retains
private devices/network and resource limits. Connect and preparation share locks.
Loading itself never probes or starts a job. The new ephemeral project cycle
reserves the controller and owns the explicit preparation→probe→cut transition.
The station runs the approved cycle even when every panel is closed. Stop,
failed CAM/probing, stale position or changed datum/profile prevent progression.
The serial worker handles probe→cut without acquiring store/CAM locks. The bounded
CAM preparer uses store→CAM→CNC lock order and checks the active cycle and position again.
After a service restart the checkpoint requires explicit recovery.
The library ingestion token cannot use these routes or control the machine.

## CAD import contract

`machining-project.json` binds exactly three stages to the source
board hash, side, shared absolute KiCad datum and Gerber-mm bounds. Each stage
has a file name and SHA-256. `tht-holes.json` has the same source hash and semantic
component-pad holes. Unassigned slots or unknown pad holes disable drilling.
Schema 3 adds a hashed `plated-slots.json` to the outline stage. Its two tool
centres use the same transform as the round holes. The outline mill must match
the slot width. CAM requires a continuous copper land extending at least
0.30 mm beyond the slot, rejects overlapping holes and cuts the slots through
before the perimeter. The outline preview shows the full width and rounded
ends of the slots beside the mounting holes, even before preparation.
Prepared CAM paths overlay the slots. Drilling shows only round THT holes.
Schema 2 additionally binds `mounting-holes.json` to outline. Round mechanical
holes are pocketed through the laminate before the outer profile, using the
same centre-cutting end mill and depth steps. Slots, overlapping openings,
an oversized tool or a sweep touching copper block outline preparation.
A retained outer skin uses a 0.1 mm backing entry for the pockets. All geometry
uses one transform, including B.Cu mirroring. Schema 1 archives remain readable.
Path traversal, repeated ZIP members, oversized files, invalid coordinates and
changed hashes are rejected. Only warning-level `silk_overlap`, `silk_over_copper`
and `silk_edge_clearance` entries explicitly marked `informational: true` may
coexist with zero blocking issues. Copper/connectivity findings, errors, malformed
validation and failed independent Gerber readback still block production. Legacy archives require re-export for THT drilling.

Single-file NC import remains a separate entry from the project list. Existing
manual control and saved profiles remain available. Manual Zero and contact-test
settings live in the advanced Service disclosure (also reachable from NC import).
Project, Move and Profiles are the main navigation. Common material and XY setup
use a compact toolbar. Desktop uses bounded forms, aligned parameter columns
and a preview next to the operation controls; mobile stacks the same controls.

Validation covers offline geometry/CAM, sender doubles and intercepted browser
actions. It does not replace an operator's physical tool, fixture and probe check.

Measured project-map points show signed Z offsets in millimetres relative to
the initial reference touch, not relative to the first grid sample. Values
appear as samples arrive and remain available after completion. Unknown points
stay blank. Readback is bound to the project cycle, sender job and grid;
retained invalid-map readings are marked historical. Dense maps scroll locally
to keep labels readable, and a collapsed list exposes numeric readings.
