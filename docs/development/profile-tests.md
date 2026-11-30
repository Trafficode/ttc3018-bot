# Fixed-depth profiles and isolation tests

The **Profile** tab has one profile selector and three sections: **Ustawienia**,
**Test** and **Kalibracja**. Settings expose direct creation, editing, deletion and export;
there are no history-based creation controls or nested per-profile panels.
**Kalibracja** shows the current groove width and a live preview for a new
measurement. An operator can enter a physical groove or copper-strip measurement
at the saved cutting depth, even without a completed panel test. For a manual
sample, confirm the profile conditions and the measured XY tracks. Enter the
original programmed groove width if it differs from the current profile width.
An available completed test supplies its own track geometry. Measurements can
be entered during machine work, while saving requires an idle machine and saved
profile settings. **Wyczyść kalibrację** discards the active width model and
measurements after confirmation, retaining the profile's tool and cut settings.
The draft uses nominal geometry for tests until a new calibration is saved.
**Serwis** is an independent five-point experiment: its tool,
depth, widths and speeds are entered manually and never use the selected
profile's correction. Changing profiles does not invalidate a service map.

## Profile data

New profiles contain a fixed positive `depth` in millimetres, tool conditions,
calibration observations, fitted width model, unique ID and fingerprint.
The cutting Z before height compensation is `-depth`. The single-observation
calibration depth is separate from the desired cutting depth. Both are visible
inputs. The latter must fall inside the model's valid range and produce a
positive effective diameter. **Utwórz i wybierz profil** saves and selects a new
profile. Parameter dropdowns offer presets plus an explicit custom-value option.

Selecting an existing profile loads its editable parameters. **Zapisz zmiany**
updates that list entry atomically, retains its ID and changes its fingerprint.
The previous data is retained in the internal `revisions` collection (up to
100 snapshots), outside the UI and status payload. Earlier CAM fingerprints
then fail matching; regenerate CAM after editing. **Usuń profil** requires
confirmation and allows deleting the selected profile, switching to Default
and invalidating its test/file maps. Default cannot be edited or deleted.
Older profiles without `depth` can be opened in Settings and saved directly.
The readonly Default test uses 0.1 mm / 30 degrees,
depth 0.05 mm, XY F100, Z F20 and S300 without width correction.

The Z entry feed is the vertical speed when lowering the tool into material,
distinct from horizontal XY feed. The UI explains that F20 moves 1 mm in three
seconds. Spindle S is the controller scale, not measured RPM. Preset dropdowns
and their units/help text expose these meanings alongside each field.
Trace isolation and the shallow V-bit outline each have their own pass list.
Every depth is measured from the PCB surface, and the final row gives the total
depth. Each row stores its own XY feed and spindle setting. Saved profiles with
equal depth steps keep their existing settings until the list is edited.

## Manual motion and Z zero

Manual jog defaults to 300 mm/min. The standalone Z-zero search accepts
0.1–10 mm, with F10–60 and its existing explicit confirmation, heartbeat and
contact validation. The initial selection remains 1 mm. A 10 mm maximum is
a search distance, not a milling depth. Surface/service/profile-test mapping
retains its separate 1.4 mm maximum search distance.

Contact diagnostics are retained when observed during manual motion, then
remain valid after release and return to Idle. Idle polling is 100 ms so brief
contact is less likely to be missed. The input must still be open at start.
The zero panel explains the exact remaining blocker: connection, fresh report,
Idle, outstanding operation, contact verification/release, input ranges or
missing coordinates. A contact test never bypasses any other start guard.

For new named profiles, uploaded NC must use the exact saved cutting depth,
matching profile metadata, feeds and S. Depth/feed overrides are rejected.
The check runs before surface compensation; local Z correction does not
change the intended penetration below the measured surface. Existing untagged
NC still uses the legacy Default workflow.

## Test pattern

The 5 × 5 mm test has two horizontal copper strips at the top and two vertical
strips at the bottom. Each row has a 0.3 mm strip on the left and a 0.5 mm strip
on the right. All strips are 1.45 mm long with a 0.18 mm cutting width and two
passes at 50% overlap. Wider sweeps can shorten the strips to 0.8 mm to
keep 0.15 mm between strip sweeps. The shallow square outline follows
the strips. Its outer sweep stays inside the 5 × 5 mm field, with
at least 0.02 mm between the perimeter and strip sweeps.
Closed contours use G1 straight segments.
Unused copper is retained. There are no drilling or laminate cut-through moves.
**Frezuj obrys** includes the square by default. Clear it to cut the same strips
without the square. The outline follows its saved passes after all strips.
The shared plunge feed applies to both. Each depth repeats the same XY paths
using the same Z map. Measurements calibrate the final depth with the saved
trace pass list. A finishing pass may repeat the previous depth with its own
feed and spindle setting. A marked pass waits before cutting at local X/Y zero
and 2 mm above the measured surface, with the spindle off. Select
**Uruchom przejazd** to continue. The milling estimate includes parking moves
and excludes operator waiting time.

The preview, probe rectangle and G-code use the same layout. Test options
whose sweeps exceed the available field are rejected before probing.

The initial X/Y is the lower left of the displayed probe rectangle, not the
edge of the first copper strip. Keep that whole field over fresh copper and
clear of clamps. Legacy separate preparation can advance the field by its height plus 1.5 mm in Y.
The unified test always captures the current X/Y as its local origin. It does
not rewrite G54 X/Y or automatically select a subsequent field.

## Operator flow

1. Select the saved V-bit profile and inspect its fixed conditions and pattern.
2. Jog above fresh copper. Current X/Y is the local lower-left origin of the
   test field. Place the tip above the surface within the search distance in
   **Ustawienia stanowiska**. Verify probe contact and release.
3. Press **Uruchom test profilu** and confirm the entire cycle once. The RPi
   references G54 Z using the configured search distance and probe feed,
   retracts to the configured clearance and maps the 3×3 field. A complete
   map authorizes exactly one compensated pattern cut. G54 X/Y is preserved.
   The contact search at each grid point is capped at 1.4 mm.
   A verified no-contact outcome ends the test with the connection available.
4. Monitor reference, mapping and cutting in the same view. Stop is available
   throughout. A failed/stopped scan, stale owner heartbeat, profile/offset
   drift or invalid map prevents transition to cutting. There is no automatic
   retry and no transition triggered by status polling or reopening the page.
5. Inspect the completed pattern. A finishing pass still requires a separate
   explicit operator command. For a new test, jog onto fresh copper first.

The probe lead is permanently attached to the spindle housing, not the rotating
cutter, and may remain attached during PCB milling. The test UI does not require
clip removal or a second start. The wire must remain clear of the moving axes.
One confirmation explicitly authorizes Z reference, mapping and spindle/cutting.

The combined `profile_test_start` action requires the saved profile identity,
current session/position, `confirmed: true` and `fixed_probe: true`. It returns a
private `cycle_lease`; only its owning browser can renew it with
`profile_test_heartbeat`. The lease spans both probing and cutting. It is never
included in status, persisted, or restored after restart. Observers cannot
continue the cycle. Existing standalone service preparation/cutting remains
independent; legacy profile preparation/cut routes remain for compatibility.

The original uploaded job has its own runner and is never replaced by the test.
A new Z reference invalidates the production surface map and point-probe
evidence. One probe/runner owns the serial stream at a time.

## Rapid vertical approach and manual finishing

Profile tests use the workstation XY travel feed and clearance plus the
map's highest positive height. After XY reaches a contour, a separate vertical G0
descends to the interpolated local surface height plus 0.5 mm. From there,
the profile's plunge feed descends to the unchanged cutting depth. This
optimization is applied only while compiling the mapped profile test. It does
not change manual jog, probing, service coupons or uploaded NC programs.

After confirmed completion, the panel offers **Powtórz przejazd wykańczający**.
The operator can clean and inspect the PCB with spindle stopped, then confirm
unchanged material, clamping, tool and zero, with the fixed probe wire clear of motion. A separate
dialog starts exactly one additional pass, using the same profile and depth.
No pass starts automatically and no additional cutting depth is added.

The service retains an immutable in-memory copy of the already compensated
execution, map area, work offset and profile configuration. Replay does not
run CAM or compensate Z again. Before each start it checks the completion
state, repeat/session/profile identity, current position, Idle, open probe,
modal G54/G21/G90/G94/M5 and the live combined work offset. Place the tool
above the saved map rectangle at work Z between 0 and 3 mm before repeating.

Disconnect/reset, work-zero/profile changes, new probing or a different
production program invalidate replay. A failed/stopped pass cannot be replayed
through this control. Hardware/tool/material changes cannot be detected solely
in software; the operator must confirm their continuity. Completed pass count
is displayed. Extra passes do not create duplicate calibration observations.
Replay is ephemeral: service restart loses its captured execution and map.

## PC CAM

Export a named fixed-depth profile and run:

```powershell
python scripts/calibration_cam.py profile.json
```

The helper prints effective tool diameter, fixed cutting Z, feeds and S.
Supplying a different `--depth` is rejected. Regenerate the toolpath on the PC
with these values, then tag the final linear file using the existing explicit
`--tag final.nc --output final-profile.nc --confirm-cam-profile` command.
The marker asserts the operator used the specified CAM tool diameter; it does
not prove XY provenance or transform an existing path.

## Validation

`python -m unittest discover -s tests -p 'test_*.py'` includes simulated
nine-point contacts, preservation of work zero, profile/mode/clip interlocks,
exact copper dimensions, tool-sweep coverage, immutable versions and fixed
CAM depth. Browser validation uses a loopback fixture at 1440 x 900, 390 x 844
and 360 x 740. It covers independent service inputs, fixed test parameters,
preview, nine measured values, a single confirmed reference/map/cut cycle and
revision creation. All physical probing and cutting remain operator actions.
