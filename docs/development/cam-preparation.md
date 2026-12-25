# Prepare copper isolation on Raspberry Pi

## Dense Gerber contours

If normal tool offsets fail and global trimming would exceed 30,000 sites,
the trim-enabled planner first attempts fitted contours on the unchanged
Gerber. A numerical margin on both sides can otherwise seal a channel that
fits one cutter. Facing islands share a cut. The solver limits the margin
near neighbouring copper and checks blind thermal slots and straight rails.
It preserves the original cutter diameter and bounded trim fallback.

Short fitted cuts can be omitted when other retained paths already cover
their swept area within XY tolerance and preserve the required copper
boundary. The solver pins those other paths, preventing mutual removal.
Check the rounded motion independently and retry all cuts on rejection.
Run test_fitted_isolation.py after changing these checks.

Check the emitted XY sweep, distinct owners of all protected islands, stock
containment and actual copper intersection. A fitted candidate may have
unreachable concave edges. Inspect the warning length and overlay in Tractor
and check the physical tool, reliefs and return paths separately. A red cut
into copper requires its own existing review. Failed isolation is never a
valid program. No simulation authorizes loading or starting the machine.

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
pour. The decision uses local geometry and connectivity. There is no
minimum fraction of board area. The Gerber digest, area and interior point
identify a unique conductor. Only verified ground can reach the board edge.
The complete edge must then belong to that same GND component.

For single-sided Tractor archives with an explicit mechanical inventory,
automatic isolation can absorb unused stock before planning both lanes.
GND takes priority. With `mergePours`, each internal island may instead join
one adjacent, independently verified filled zone. When protected clearances
split the candidate, CAM checks every piece against the same original zone.
Only pieces with their own valid connection to that zone can join it.
Ordinary signal pads and tracks alone never authorize growth. Explicitly
retained islands, grouped clearances, protected fill areas and a V-score
disable this operation.
Mounting apertures keep their clearance. Pad flashes, thermal openings and
all other conductors remain protected. A final check of the rounded NC sweep
must preserve the original one-to-one connected regions, ownership and
edge isolation. A failed trial discards the growth and replans the original
copper. The final mechanical outline is unchanged.

### Automatic isolation between pads

For new single-sided Tractor archives, `copper-readback.json` includes
`autoIsolation` with the Gerber hash, projected pad windows, verified zone
bodies and any native exclusion polygons. Use the same board-side transform
as the copper and the drill inventory. Respect explicit island retention and
grouped clearance rules. Keep the existing trim-review procedure for a tool
that cuts into the original circuit. Re-export older packages in Tractor.

On the fitted fallback, join adjacent thermal slots only with verified
tangent turns. Test every replaced arm and small closed path for cutter
coverage. Recheck each Gerber body independently, including physically
separate regions of one net. A short cut can be necessary.

When clearances match the cutter, try redundant local pour closures and
the permitted outer GND loop. Exclude mechanical guards locally. Require
original conductor ownership, signal coverage and full-width returns or
proven dead ends. In a projected pad gap a contained strip may join only
its own crossing conductor, with an actual Gerber line spanning the gap
and an unchanged pad-side cut. Leave all other track boundaries alone.
These changes affect the machined stock only.

For leftover patches, try a short local clearing path without crossing
intended copper, a guard or other surviving conductors. Test the final
rounded sweep for shorts, splits, loss and floating patches within the
windows. Repeat ownership and pad checks with the package openings removed.
Block unresolved gaps and report references. Review unused copper elsewhere
separately. The optional whole-island cleanup filter has no effect on this
decision. Exercise `test_pad_isolation.py` with the shared CAM regressions.

### Single groove along a filled zone

Tractor supplies the actual zone values in `statistics.sharedPour` for one
uncut zone. The worker checks its net against the Gerber witness. When
the cutter width matches both native gaps, one contour around a conductor
can also serve as the inside edge of the pour. Cutter centres follow the
available clearance and straight common lines stay tangent to the lands.
Check every candidate shortcut on the NC grid against the actual distance
to the Gerber. A faceted offset alone misses contacts near convex corners.
Retain local waypoints on a conflict. The final rounded sweep still has
to pass ownership and coverage checks. If the shared plan is rejected,
`sharedPourFallback` follows the replacement plan into the Tractor preview.
Disabling shared contours by policy does not raise this diagnostic.
Standalone openings and mounting guards retain their cuts. When only part
of an open contour serves a thermal relief, CAM keeps the local part if
the cutter still sweeps the entire original cut inside the thermal gap.
This includes the ends and turns. Otherwise it keeps the whole contour.
A blind slot ends before its spoke. Non-ground pours retain the outer loop.

For a directly routed SMD pad, Tractor can provide Gerber coordinates in
`statistics.sharedPour.routedLandCentersMm`. Check the X2 rectangular
flash, net and track endpoint against the verified owner. A local return
can share an adjacent signal cut only when both ends meet the same path,
the tool disks overlap throughout and no other relief or mechanical
opening is involved. Keep the return when any evidence is missing.

For a solid obround X2 flash, reconstruct the straight tangents and round
ends from the actual land dimensions. Stop at the existing spokes. Require
coverage of the local cuts within the intended relief and check the final
sweep against the land, other nets, stock, slots and mounting clearance.
The same recovery can supply missing reliefs on the conservative path.

When the thermal gap equals the calibrated groove, CAM can join pairs of
perpendicular slots at a rectangular pad. Four tangent segments turn the
cutter around the corner. Their nominal radius is half the groove width.
The far endpoints stay clear of the spokes. On a side without a spoke, CAM
can also join two turns with one straight cut. Both ends of the old side
must come from the pad clipping boundary. The cutter must cover the old
cut inside the radial gap. Ambiguous or obstructed turns keep their
original cuts.

When only one end was clipped by a thermal guard, record its origin at
clipping time. A single blind slot can meet that end with a tangent turn.
Split the adjoining contour one cutter diameter back from the corner.
Keep its far junction and the original end at the spoke. Never infer a
clipped endpoint from position alone. Require a unique local match and
verify the full radial relief again after NC rounding. Test both axes
and mirrored corners in `tests/test_pour_channels.py`.

A clipped contour can also turn back to the same guard beside a short
blind slot. Both ends must have clipping records. Match a single return
and a single collinear slot on the same half of the pad. Both cutter
disks must reach the return. Replace the three cuts with one tangent
turn only after checking the original radial gap and both spoke ends.
Keep the original cuts if a second match, obstacle or lost coverage
makes the turn unsafe. On the optional second pass, omit an empty closed
loop only when its cutter would revisit the retired end and the entire
loop lies within one tool diameter of that end.

If only the return and one arm exist, require a flat spoke across the
entire gap before reconstructing a blind slot. The round cutter cap
can retain extra fill on the outer side of that spoke. A tiny closed
corner loop can disappear only in the same thermal opening when the
new turn covers its centreline and its sweep within the radial gap.

When a signal already defines one edge of a relief, a perpendicular
blind arm can finish on the shared straight. Require the rail to cover
the last tangent and at least one radius along the pad. Both return
ends must be on the rail network or have a clipping record, with one
confirmed rail contact. Keep ambiguous or protected cuts intact. Check
both orientations and their mirrors after rounding to the NC grid.

CAM rounds tangent vertices away from the pad before testing clearance.
Only the verified outer pour in the corner quadrants can use up to one NC
coordinate unit (0.00001 mm) against faceted Gerber edges. This corner
allowance excludes pad lands, spokes, other nets and mounting guards.

An exact-fit common line between signal edges has its own rounding check.
Measure drift and minimum clearance at both ends of the common interval.
A distant endpoint outside the overlap must not invalidate a usable run.
Before snapping the endpoints, CAM checks the clipped centreline against
all original copper with the full cutter radius. Only the signal edges
inside that proven tool footprint plus one NC unit may use this allowance.
This handles diagonal cuts whose rounded coordinates put the tool on one
side of the ideal centreline. A narrower physical gap cannot qualify.
The rounded sweep must preserve one-to-one conductor ownership. The
combined rounding area for turns and common lines must stay below
0.0001 mm². Neither check changes the groove or the PCB.

If a different gap forces ordinary contours or a trim review, CAM checks
the thermal slots of the verified zone independently. When the groove
matches the native gap, it restores missing cuts around flashed pads,
including blind ends and corner turns. It checks the extra sweep against
the stock and copper, then checks final coverage after both lanes and
any extensions. A missing or unsafe relief blocks NC output. A real
undercut elsewhere still requires its own review. The report records
the number of restored paths under `optimization.recoveredThermalPaths`.
Compare the plunge count and travel time when checking the result.

The planner checks stock pockets from 0.04 mm² against the minimum fill
width. The same two exceptions apply to ground and other verified pours.

- A narrow strip may remain if both ends meet the same body through a
  full-width path with all narrow strips removed.
- A single narrow attachment may remain if it ends in unused copper.
  The pocket must be clear of the original Gerber. Only the original pour
  may touch the strip at its base. The rest must contain no designed
  copper. A strip cannot feed a pad or bridge separate bodies.

The full-width test can round a faceted bank inward, leaving a small
part of the original pour at the mouth. Beyond the numerical margin,
allow only one connected cap without holes, attached along the bank
and fitting in one minimum-fill-width disk. This proof requires one
dark Gerber region and excludes bounds of flashes and strokes, including
features on the same net. Repeat it against the emitted sweep. Never
reduce the minimum width of a required connection to reclaim stock.

The test ignores point contacts and uses a 0.005 mm inset for numerical
stability. Required connections still use the authored minimum width.
Floating stock stays separate. Its local thickness alone does not trigger
crosscuts. Optional cleanup considers the entire isolated region.

The second lane skips the retained strips. The final check repeats the
connectivity test on the rounded cutter sweep after widening and overcuts.
It also verifies the retained strips, original conductors and mandatory
cuts. Smaller corner remnants may follow the signal boundary directly.
An unsuccessful candidate falls back to the contour planner.
`optimization.sharedPour` records this selection. The merged island count
only covers additional stock joins, excluding material already in the
native zone. For old packages export again and prepare a new program.
When the cutter is narrower than the zone gap, the ordinary contour planner
can still grow a verified zone inside a cavity containing other conductors.
It retains separate boundaries and respects the larger clearance.

Tractor calls `monitor.copper_preview` offline using the same planning,
lane, join and rounded XY sweep code. The supplied width is a simulation
input. It never grants calibration, milling or reduced-pad acceptance.
The reference is one isolation lane at one depth with no overlap or join
extension. New workspaces use the same lane and join defaults. Existing
jobs keep their settings. With `--details`, the preview includes
`timing.strokes` in cutting order. Each stroke has flat XY integers in
0.00001 mm units and `turns` as pairs of vertex indices. Equal indices mark
an isolated corner. A range marks an arc. Use the same non-coincident
vertices and feature detector as `corner_moves`, before feed subdivision.
Keep the reference motion fields for older Tractor clients. Check timing
against the emitted virtual program whenever corner detection changes.

The gear in Tractor changes browser estimates for this XY plan. It can model
multiple depth levels and optional acceleration. The estimator does not
change the planner, tool calibration, machine settings or exported files.
It omits surface measurement and compensation, setup, optional cleanup,
drilling, the outline and parking.

The cyan overlay shows removable islands checked by the cleanup planner.
The default area limit is 0.25 mm², with the extra width filter disabled.
Changing the preview limit filters approved pieces locally. No material is
removed in the preview. The mill panel has no island cleanup stage. The preview
cannot predict physical Z errors, runout or a different machine recipe.

Older versioned Tractor packages can simplify contours but retain edge
isolation. Unversioned reference patterns preserve their original vertices.
For a new board with edge permission, resend the Tractor archive and prepare
CAM again. In the geometry section, **Optymalizacja ścieżek** compares CAM
command counts and estimated motion times before Z compensation, with the
same travel settings. It also indicates whether GND reaches the edge.
Use **Ponów przygotowanie** for stale results after a worker update.

## Common-line isolation

Start from the calibrated groove at the selected depth. The Tractor design
gap and the measured groove must be matched manually. For example, a 0.24 mm
gap between facing straight edges accepts a 0.24 mm groove. A 0.305 mm groove
would remove intended copper. Inspect the reduced-pad result and resolve
the mismatch before milling. Preview settings cannot calibrate a tool.

Find parallel spans of the finished copper union, including holes, pads,
tracks, thermal geometry and zone edges at any angle. Use a shared centreline
only where the cutter fits and the guarded contour would miss the channel.
Keep both sides of a wider channel. Split partial and reversed repetitions
at intersections on the NC grid and merge consecutive segments. Keep the
original endpoint joins, planned overcuts and separate depth passes.
Trim a widening lane only where the complete cutter disk has been swept
at this depth, coverage survives rounding and entries do not increase.

Verify the emitted sweep, connected copper and planned reliefs. Run the
common-line tests and compare both the default and wider-tool preview before
releasing changes. Report common length per depth separately from total
distance, entries, commands and estimated travel time. Compare like recipes
and regenerate CAM from the latest manufacturing archive.

## Isolation travel

The travel optimizer reorders whole contours and preserves their vertices.
Older signed V profiles may retain a finishing overlap value in their saved
history. It has no effect on CAM. The percentage overlap of the optional
outward widening lane still controls the distance between its parallel cuts.

Reorder whole contours within each lane independently. Work in blocks of
up to 128 contours, then centre one more block on each boundary. This lets
the planner shorten long lifts between adjacent blocks. Each operation
keeps its first and last contours fixed. The lane endpoints and cutting
directions stay unchanged. Use nearest neighbours and up to twelve 2-opt
improvements, weighting XY distance plus 0.6 times the absolute Y displacement.
Keep the original order unless the new order reduces total XY travel without
increasing total Y travel. The order is the same at every depth. No shortcuts
or near-coincident cuts are merged.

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
