# Prepare copper isolation on Raspberry Pi

Computer-aided manufacturing (CAM) converts checked Gerber copper into tool
movements. The panel has two collections under **Plik → Z kolekcji**:

1. **Paczki z Tractor** retains immutable original packages.
2. **Programy obróbki** retains independent computation attempts and reports.

Select a source package, choose a measured fixed-depth profile in the existing
profile bar, set retract height, confirm the machining-side datum, and choose
**Oblicz izolację na RPi**. The computation continues if the browser closes.
Inspect the toolpath and checks, then explicitly load a successful isolation
program. Loading invalidates the previous surface map. Preparation and manual
Start remain separate. No computation opens USB or sends controller commands.

The source-package UI now also offers the complete guided
[PCB workflow](pcb-workflow.md), with mandatory laminate thickness, round-hole
drilling and a retained rectangular outline. Legacy isolation-only requests remain
supported. A CAM result is not physical machining acceptance. The optional original
NC attachment workflow remains available.

## Geometry contract

The first engine uses Gerbonara 1.6.3 and Shapely 2.2.0. It reads the checked
source-bound Tractor isolation ZIP, including retained no-net copper. It requires
a closed rectangular line outline, one matching copper layer and clean source
validation/readback. Unknown parser warnings fail. It never alters the PCB,
nominal tool width, calibration or source files to obtain a passing result.

The effective diameter is `intercept_mm + slope * depth` from the selected
calibration. One contour pass offsets protected copper by radius plus 0.008 mm.
Gerber arc approximation is 0.001 mm; contour simplification is 0.004 mm; emitted
coordinates round to 0.00001 mm. These numerical budgets are recorded in reports.
The independent readback reconstructs paths from the emitted NC, checks cutter
sweep against protected copper, detects inaccessible boundaries and compares
remaining-stock connectivity with intended copper islands. A failure keeps a
coordinate-marked preview and report, but produces no selectable NC.

One transform comes from the original board outline. Front copper translates to
machined-side lower-left G54. Back copper also mirrors X. The matrix and original
outline bounds are saved for future operations; never centre drills or outline
independently. The preview is from the machined side, +X right and +Y up.

This conservative planar engine can reject geometry that another strategy could
machine. It does not infer electrical nets from Gerber or prove every machining
strategy impossible. It rejects rather than claiming a complete validated board.
Physical tool width, flatness, copper thickness, Z accuracy, clamps, material,
registration, spindle speed, cleaning and electrical isolation need operator
acceptance. The selected single-observation width model is not a full process
qualification. Isolation-only output proves neither holes nor board cut-through.

## Pad-corner seam correction (2026-11-15)

The pad-trimming fallback previously turned numerical gaps and missing
Voronoi cell fragments into real plunges at pad corners. It now uses a fixed,
deterministic 0.00001 mm site perturbation, closes cell seams on that NC grid
and removes only territory holes that contain no other copper owner.
Real nested pads keep their own territories. An independent emitted-NC check
rejects cutter centrelines crossing copper even when footprint overlap has
been approved. Genuine narrow-gap footprint loss still requires exact CAM
review approval; the calibrated tool width/depth and Z mapping are unchanged.

The clipped contours are snapped onto a common 0.00005 mm grid and joined
before and after line simplification. This removes duplicate and near-coincident
edges that would otherwise cause repeated very short cuts with a fresh plunge.
The emitted program still has to pass the same copper and isolation checks.

At branches, the base paths use the minimum number of continuous trails
and prefer straight continuations. Disconnected contours and the outward
widening pass remain separate.

## Validated isolation reductions

The worker first computes and checks the ordinary isolation program. It
tries a second simplification of up to 0.004 mm, then half that tolerance,
then the original contours. Each retained path keeps its start, end and
direction. Only candidates with fewer commands and no increase in estimated
fixed cutting time qualify. The independent check uses the rounded NC moves,
the measured cutter width, the original copper and the remaining stock.
It rejects shorts, split lands, new copper loss above the area tolerance and
increased inaccessible boundary length beyond the 0.005 mm numerical budget.
Boards that already require copper removal keep their original approval flow.

For a TTC package with explicit ground permission and a matching Gerber
readback, the worker can omit one closed loop surrounding the outer GND
pour. The verified point and area must identify a single component whose
outer ring covers at least 85% of the board area. Only its exterior is
exempted from boundary coverage. The complete board edge must belong to
that ground component after cutting. Inner holes, other lands and thermal
reliefs remain subject to the isolation checks. Widening skips the matching
outer shell and still checks the full two-lane result. An explicit V-score
keeps its existing behavior. The final mechanical outline is unchanged.

Older versioned Tractor packages can simplify contours but retain edge
isolation. Unversioned reference patterns preserve their original vertices.
For a new board with edge permission, resend the Tractor archive and prepare
CAM again. In the geometry section, **Optymalizacja ścieżek** compares CAM
command counts and estimated motion times before Z compensation, with the
same travel settings. It also indicates whether GND reaches the edge.
Use **Ponów przygotowanie** for stale results after a worker update.

## Isolation travel

The travel optimizer reorders whole contours and preserves their vertices.
Older signed V profiles may retain a finishing overlap value in their saved
history. It has no effect on CAM. The percentage overlap of the optional
outward widening lane still controls the distance between its parallel cuts.

Reorder whole contours within each lane independently. Keep the first and
last contour fixed in each block of at most 128. Use nearest neighbours and
up to twelve 2-opt improvements, weighting XY distance plus 0.6 times the
absolute Y displacement. Keep the original order unless the new order
reduces total XY travel without increasing total Y travel. The order is
the same at every depth. No shortcuts or near-coincident cuts are merged.

The same paths feed the preview, NC readback, surface compensation and SD
export. Drilling, board outlines and calibration samples are unchanged.
Check the physical result and electrical isolation on the first board.

Regenerate CAM after updating the worker: the implementation hash invalidates
older results. Offline regressions cover rotated rectangular lands, nested
pads, a valid narrow gap and an invalid pad spur. A new physical cut remains
an operator acceptance step. The contour generator does not promise complete
clearing of a wider gap; wider isolation bands need overlapping area-clearing
paths rather than only changing the PCB gap setting.

## Worker boundary and storage

Project isolation offers one pass or outward widening (two passes where space
permits, default in the Project UI). The first single-pass NC remains unchanged.
The added lane is the boundary of the union of original copper expanded by one
calibrated cutter diameter plus the numerical margin. Its distance from the
normal first lane is half the cutter width. The maximum nominal band is 1.5
times that width, with unchanged depth/feed/power. Holes and adjacent lands are
handled by the same copper-union geometry, not by guessing path orientation.
Extra lanes are suppressed in tight gaps and fully redundant loops are omitted.

The former virtual-band / symmetric-lane implementation could narrow traces
when a medial contour was clipped in a tight gap. The 2026-11-15 correction
removes that construction. An independent emitted-NC sweep check rejects ANY
additional copper loss beyond the validated single-pass result, even when
pad-trim consent exists. Width is an upper nominal value, not a promise to
force a 0.514 mm gap between lands that are only 0.4 mm apart.

The first pass may still need the existing narrow-gap pad-trim review. Erased
islands, severed conductors and remaining shorts still block. Pass count is
validated as integer 1 or 2 and frozen in the worker request. Old results are
made stale by the implementation hash and must be regenerated; old clients
without a pass setting retain one pass.

```mermaid
flowchart LR
  Tractor --> Sources[Immutable source collection]
  Operator --> Prepare[Capture source and profile]
  Sources --> Prepare
  Prepare --> Worker[Private-device offline CAM worker]
  Worker --> Results[Programs and reports]
  Results --> Review[Operator review]
  Review --> Load[Existing job loader]
  Load --> Setup[Prepare and manual Start]
```

Preparation requires a disconnected CNC, exact current profile fingerprint and
explicit datum confirmation. One worker runs at a time. A transient user systemd
unit has `PrivateDevices=yes`, `PrivateNetwork=yes`, `NoNewPrivileges=yes`,
1.5 GiB memory limit, 75% of one CPU, 32 tasks and a 180 second lifetime.
It cannot see physical USB devices or connect to the control HTTP API. Missing
sandbox support fails preparation. Cancellation stops only the CAM unit, never
the CNC. Restart recovery stops an orphaned unit and marks the attempt interrupted.

Results live separately at `~/.local/share/bark-beetle/cam/<id>/`. Each attempt
captures package ID, original ZIP hash, PCB hash, full profile snapshot and
fingerprint, parameters, implementation hashes, engine version and transform.
Final reports, preview, source copy and NC have byte hashes and a metadata hash.
The history is retained; no automatic deletion or overwrite. Limits are 100
attempts / 512 MiB, 100 ZIP entries / 32 MiB uncompressed, 1 MiB / 60,000 NC
commands. Profile or engine changes mark old results stale and prevent loading.

Operator-only APIs use `X-PiloMill-Token`; every POST also checks Origin:

| Route | Meaning |
| --- | --- |
| GET `/api/cam` | History and current freshness |
| GET `/api/cam/preview/:id` | Finalized, hash-checked geometry |
| POST `/api/cam/prepare` | packageId, name, profileFingerprint, clearanceMm, confirmedDatum |
| POST `/api/cam/cancel` | Cancel computation by id |
| POST `/api/cam/select` | Recheck artifact/source/profile, then existing job_load |

The Tractor ingestion credential has no access to these routes. There is no
CAM Start API. The existing sender remains the only serial owner.

## Install and verify

On a supported Linux host, install direct pinned dependencies into the existing
monitor environment: `.venv/bin/python -m pip install -r requirements-cam.txt`.
The service needs a working user systemd manager and private-device/network
namespaces. Rebuild the existing frontend in `ui/` with `npm run build`.

Run `.venv/bin/python -m unittest discover -s tests -p 'test_*.py'`.
`tests/test_cam.py` exercises actual Gerber fixtures, calibrated offsets, polarity,
narrow-gap blocking, altered NC sweeps, common datum/mirror, source binding,
archive paths, profile freshness, interrupted attempts and HTTP permissions.
Tests never open the controller. Preserve dirty checkout work and hash-check each
replaced file; restart only an inactive, disconnected station with a rollback copy.

The 2026-11-08 RPi acceptance also ran real sandboxed computations, cancelled a
running computation and checked that the CNC remained disconnected with an empty
job. Miniroom's current package was rejected by the planar checks, with no NC
available for loading. This is diagnostic evidence, not production approval.
