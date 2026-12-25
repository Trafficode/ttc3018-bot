# PCB machining profiles

Choose a board in **Projekty** to see its copper, side, dimensions and plan.
Use the three selectors to assign saved recipes for **Ścieżki**, **Otwory**
and **Obrys**. An assignment changes only the project's selected tool. Use
**Profile** to edit recipes. Refresh and NC import are in the project menu.
**Przygotuj PCB** opens the stage workflow. It never commands the machine.
Printed circuit board (PCB) jobs select operations and enter measured laminate
thickness once. Tool values are stored on the station for phone and desktop.
Drilling and outline profiles do not require V-bit calibration.

## Plan timing

The operator-only POST `/api/pcb-projects/estimate` uses the selected package,
stage, profile ID and fingerprint. It checks settings against the workspace.
Poll a 202 result until the panel returns motion summaries or a diagnostic.
Only one estimate runs at a time. Temporary calculations use the CAM planner
without recording a CAM attempt, binding a tool or confirming a through cut.
Draft V-bit geometry in local preview uses the nominal tip and angle.
Missing thickness uses 1.5 mm for the estimate only. A real setup still
requires measured stock and calibration.

Times start from XY zero and include tool travel, cutting and programmed
delays. The total includes all passes and all drill diameters. Continuous V
recipes with explicit travel use the same motion estimator as Tractor.
Keep the two standalone copies of isolation-motion.js synchronized.
Legacy travel, separate V outline cuts and stops use the NC motion summary.
It excludes Z mapping, operator stops and tool changes.
An unavailable estimate leaves the total blank. A board with no THT holes
skips the drilling stage. Check with `node tests/test_project_plan.cjs` and
`python -m unittest discover -s tests -p test_panel_preview.py`.

## Choosing a tool

The profile screen uses the same stage names and icons as the PCB project.
Choose **Ścieżki**, **Otwory** or **Obrys**. Each stage has its own local profiles.
The V-bit editor shows passes first. Each row has **Cięcie** and **Przejazdy**.
Set the tool geometry, acceleration, junction deviation and spin-up once.
New passes run continuously. Existing planned stops remain visible.

The drill and outline editors share the V-bit switch. The first page opens
on **Wiercenie** for drills or **Cięcie** for outlines, including board
retention. **Przejazdy** shows the four travel controls together. Switching
pages preserves the draft and confirmation. Editing motion parameters on
either page clears confirmation. The profile name and save actions are shared.

Set **Szerokość izolacji** in the V-bit profile. One lane uses the measured
groove width. Two lanes use 50% or 75% overlap. This is independent of the
depth schedule and does not change a single groove's calibration. The chosen
value is part of the profile fingerprint. The plan estimate, preview and
stage execution must use the same value. A saved zero means one lane.
Older profiles without `isolation_overlap_percent` use the project's saved
overlap until the operator explicitly picks a width in the profile.

Station settings still govern probing, auxiliary moves and older profiles.
For a V-bit pass without a travel override, use **Ustaw przejazdy w profilu**
to review and save a complete set. Changes to rapid Z, plunge or clearance
clear an invalid approach height. Check both editors and run
`node tests/test_profile_motion.cjs` after changing the choices.

## Full local panel

Use the station UI for a complete application review. Install the UI and CAM
dependencies including `requirements-cam.txt` in a development environment.
From the repository root build the normal web assets with
`npm --prefix ui run build` and run `python -m monitor.panel_preview --port 4194`.
This serves the same Preact app, project geometry, profile stores and operator
validators as the station. Rebuild and reload after changes to the UI.

The server is loopback-only. It starts no hardware workers. It stores all edits
in `.local/panel-preview/` on the default port. Other ports use their own
`.local/panel-preview-<port>/`. Browsers using one server share its edits.
The first launch seeds a demo board and example tools.
No real station files are imported. A V-bit draft can be inspected and chosen
in the preview. Isolation CAM still requires calibration. Camera, connections,
machine actions, calibration writes and external ingestion are blocked. Never
present example settings as measurements or copy them onto the machine.

On Windows, start the server in a hidden process to keep the preview running
after the launch terminal closes. Use the Python environment with CAM installed.

```powershell
Start-Process -FilePath (Get-Command python.exe).Source -ArgumentList @('-m','monitor.panel_preview','--port','4194') -WorkingDirectory (Get-Location).Path -WindowStyle Hidden -PassThru
```

Check the HTTP listener from a new shell before routing a private Tailscale
Serve port to `http://127.0.0.1:4194`. Check the existing route first and
preserve other services. Verify the index, JS and CSS over HTTPS. Confirm
`/api/status` has `cnc.preview` true and `cnc.connected` false without
printing the operator token. Open the board and check a profile save through
the HTTPS URL. Serve can persist after the process exits, resulting in HTTP
502. This command does not create a startup task. Run the boundary tests with
`python -m unittest discover -s tests -p test_panel_preview.py`.

### Component-only preview

`node ui/preview/serve.mjs 4193` runs the old isolated profile workbench.
It stores edits in the browser by origin. These drafts stay separate from
the complete panel and the station. Use it only for component checks.

## Local profile ownership

The operator creates and edits recipes in **Profile**. Tractor keeps its
own estimation settings. A PCB package carries no profile. The retired
`/api/library/profiles` routes return 410 and never read pending records
or write a profile. Previously accepted tools remain in the local library.
V-bit drafts need local calibration before use.

For `isolation`, one to four continuous passes carry absolute depth, cutting
feed, spindle S, corner cap and approach distance, travel height and XY feed,
rapid Z, slow approach offset and plunge. Dynamics and initial spindle delay
are shared. Only a matching calibrated profile with a valid project map can
override station travel for isolation. Probe, test approach, tool return and
other operations keep their own rules. A new measurement for recovery reuses
the verified travel snapshot. Legacy rows continue to use workstation travel.

For `drilling` and `outline`, the stored values match the simple tool editor.
Stock thickness is entered per job. For both new profile types, `clearanceMm`
(1–10 mm) sets the nominal NC height and the clearance above the highest
sample for XY travel. `travel` sets XY feed (25–300 mm/min), `rapidZ` sets the
retract and optional fast descent (25–1000 mm/min), and `approach` sets the
switch to `drillFeed` or `millPlunge` at 0.05–1 mm above the local map. Zero disables fast
descent. A positive offset must be below clearance and rapid Z must exceed
the tool's plunge feed. The three new fields are optional as a group for older
profiles. Keep all four fields expanded on **Przejazdy**. On an older
profile only editing a travel field and saving opts into the displayed values.

Use the validated stored tool in a mechanically mapped drilling or outline stage.
Apply fast Z to full retracts and optional entries from clearance only.
Tab lifts and returns stay at `millPlunge`. Point-zero jobs, probe moves
and parking retain station travel.
Run `tests/test_profile_inbox.py` with the travel,
profile and SD tests before deploying the monitor and rebuilt web panel together.

## Parameters

| Profile | Basic | Other controls |
| --- | --- | --- |
| Tracks / V-bit | Copper depth, tip, angle, XY feed, calibration | Plunge feed, spindle control |
| Drilling | Diameter, drilling feed, tip overrun into backing | Clearance, XY feed, rapid Z, approach height |
| Outline | Diameter, XY/Z feed, step-down, separation mode, conditional remaining material and backing entry | Clearance, XY feed, rapid Z, approach height |

Outline tools support 0.5–3 mm diameters; the centreline uses the actual radius.
Round source holes remain separate stages by diameter, 0.3–4 mm. An exact drill
diameter must match every source group. Use “Według pliku PCB” for several sizes.
The engine never silently omits or enlarges holes. Slots remain unsupported.

Preset dropdowns support arrow keys, Enter, Escape and Tab. Existing non-preset
values remain available. A numeric keyboard opens only after **Własna wartość…**.
Only tracks have an advanced section. Spindle percentage represents
the controller's S0–S1000 scale: 30% sends S300. It is not RPM or measured power.
New drilling and simple outline profiles use fixed S1000 (100% control).

Drilling tip depth is exactly laminate thickness plus `drillOverrunMm` (0.05–5 mm).
The operator includes the whole drill point and allowance for uneven material in
this value and provides sufficiently thick backing. There is no automatic cone
addition, declared accuracy budget or assumed backing thickness. Feed and tip
overrun start blank; preset options are choices, not cutting recommendations.
Simple outline profiles use `outlineDepthMode: remaining`. XY/Z feed starts blank.
Skin cuts end at stock thickness minus `remainingMm`. Tabs keep that thickness
only at four bridges; between them the cut enters backing by `millOverrunMm`.
Through cuts use backing entry without retained material. Irrelevant fields are
hidden and excluded from stored values. Stock thickness is still entered per job.

Step-down is a basic editable field, initially 0.2 mm. It is saved explicitly.
There is no Advanced section. Tab width is automatic:
max(3 mm, cutter diameter + 2 mm), displayed beside the separation settings.
New UI saves omit a tab-width override. Old stored overrides remain unchanged
until a reviewed edit is saved; old APIs remain compatible. The server resolves
defaults; engine hashes make results stale when those defaults change.
There are no assumed cutting/backing lengths or separate uncertainty input.
The operator provides adequate cutter length, backing and setup allowances.
Full-through cutting needs a separate job confirmation of secure workholding.

## Storage and compatibility

The version-1 store remains at
`~/.local/share/bark-beetle/pcb-profiles.json`, outside Git, with at most 30
records. Typed records add `kind: drilling|outline`; `activeByKind` holds their
separate selections. Records contain ID, name, revision, fingerprint and tool
values, without laminate thickness. Writes are atomic. Corruption is reported.

Older combined recipes keep their original fingerprints and V-bit binding.
Their original calculation remains available through the legacy API. The new UI
requires an explicit tip overrun before using an old drilling profile. Editing
and saving a typed profile replaces its old drill values with the four simple
values and increments its revision; editing a combined recipe creates a typed
copy and preserves the original. No stored file is silently migrated. The old
combined and isolation-only APIs remain compatible.

Existing outline profiles retain their original values and validation. Editing
them maps skin/tab height to remaining material and breakthrough to backing entry;
only an explicit reviewed save replaces them with the simple profile format.

Saving requires tool review and the previous fingerprint for edits.
Save/select shares the Start lock and is blocked during machining or probing.
Typed mechanical selection never selects a V-bit or contacts the controller.
Legacy selection without a mechanical kind keeps its original V-bit behavior.

## Computer-aided manufacturing (CAM)

Jobs can request all stages, drilling and outline, or any single operation.
Only selected tools are required. Mechanical-only jobs validate the real source
archive and shared coordinates without a V-bit model or isolation sweep claim.
When isolation is selected, its existing sweep check gates the entire result.

Requests freeze selected profile snapshots and per-operation values.
Browser feed overrides are ignored. Profile or engine changes invalidate old
results and require recalculation before stage load or Start.

All routes require `X-PiloMill-Token`; POST requires same-origin JSON.

| Route | Payload / response |
| --- | --- |
| GET `/api/pcb-profiles` | Version, active IDs, records and storage error |
| POST `/api/pcb-profiles/save` | Kind, name, values, confirmedTools; edits add ID and expectedFingerprint |
| POST `/api/pcb-profiles/select` | ID, fingerprint, optional mechanical kind |
| POST `/api/cam/prepare` | Source, operations, processProfiles by kind with ID/fingerprint, material.thicknessMm, confirmations; isolation also supplies profileFingerprint and clearanceMm |

Preparation runs offline with CNC disconnected. Stage load, tool change, fresh Z
preparation and manual Start remain separate operator actions.

## Verification

The V-bit settings form exposes vertical entry and spindle level in an
always-visible Cutting parameters fieldset. Calibration inputs identify the
groove assumed for the historical specimen separately from a read-only result
showing the saved profile's effective CAM width at its saved depth. This result
does not preview unsaved draft changes or mutate the stored calibration.

Tests use temporary stores, real source fixtures and mocked controllers.
They cover legacy data, stale snapshots, independent values, hole grouping,
cutter-radius offsets, full-through confirmation and actual worker output
without V-bit calibration. Desktop/phone checks intercept profile and CAM writes.
No test recipe is saved on the station. Physical cutting remains unverified.
