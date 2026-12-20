# V-bit profile workflow

Choose a V-bit profile from the list to open its settings, test and calibration.
The list also provides an entry point for creating a profile. The editor keeps
previously saved shallow outlines compatible. The separate outline tab holds
profiles for cutting a board out of the stock.
Saved V-bit, drill and outline profiles can be deleted from the top of their
editor after confirmation. The built-in Default V-bit profile stays available.
Deleting a shared legacy recipe removes it from both mechanical profile lists.
Rebuild any prepared CAM that depends on a deleted profile.
Settings can persist a draft without observations. A draft can run profile
tests, but it cannot generate production CAM. Changing cutting conditions
returns the profile to draft and leaves its previous revision in history.

The test still requires operator confirmation, a local Z reference and a fresh
3 × 3 map on a 5 × 5 mm field. It contains 0.3 and 0.5 mm copper strips in each
orientation, horizontal at the top and vertical at the bottom. One or two
passes run as one job. The second path goes outward for
every shape, at an offset equal to the planned cutter width times one minus
the selected overlap. The map covers both passes and their cutter sweep.

Each new test reads the current saved revision and its selected pass options.
It regenerates the paths and applies a fresh Z map. Draft profiles calculate
groove width from the tip, full angle and depth; calibrated profiles use their
saved width model at the same depth. Feed and spindle settings control
cutting, but do not directly change the coordinates of the paths. A stale
profile revision is rejected before probing. The test preview identifies the
source of the width estimate and shows the active cutting settings.

Each isolation depth pass can specify its own corner feed and approach distance
for the profile test and production isolation. The distance defaults to 0.5 mm and can
be set from 0.05 to 5 mm. The lower feed applies on the approach to a sharp
corner, and on the approach to a smooth arc and through its full length. The
normal feed resumes after the corner or arc unless the next approach already
starts there. Straight vertices do not trigger a slowdown. The CAM recognises
arcs from consecutive curved chords, without a maximum radius cutoff.
Saved profiles with shared settings still use them for passes without an
override, capped by each pass's XY feed. An empty corner feed uses that pass's
normal feed throughout. All passes retain the same XY path and subdivision.
Shallow V-bit outline and mechanical stages keep their own feeds. Editing the
corner settings retains the measured model and observations but clears the
groove confirmation if the effective settings change. Regenerate CAM for the
updated profile. GRBL still controls the physical acceleration.

The V-bit profile has one **Dynamika ruchu** section for its isolation and
shallow-outline passes.
Choose a shared acceleration and braking rate for X, Y and Z from 1 to 10
mm/s² in steps of 1, and a GRBL junction deviation from 0.001 to 0.010 mm in
steps of 0.001. Either field can inherit the controller value from before the
job. These options apply to profile test cuts and validated CAM using the
matching saved profile revision. Existing profiles with matching values
across passes can use those values in SD mode. If an old profile has
different values, select shared values in the profile editor before using SD.

The editor estimates junction speed and braking distance for a 90° turn from
X to Y after a straight long enough to reach the selected XY feed. Short
segments and other angles produce different results. Inherited values use the
controller's readback when available. With no readback, the editor labels
reference inputs of 10 mm/s² and 0.010 mm for any missing setting. The configured
corner feed can lower the approach speed on the actual cut.

The job drains the motion queue and checks Idle before writing settings.
For a native SD file, it applies the shared settings before starting the file.
The panel verifies the settings by readback and restores the original values
before marking the job complete. After an interrupted write or lost link, it
restores the saved original values on the next verified Idle connection.
Saving a profile only updates the stored profile.

Calibration is tied to the most recent completed test for the exact profile
revision. The operator selects the strip by width and orientation, then enters
the copper strip or full groove measurement at 0.01 mm resolution. A strip
estimates the effective width from the planned spacing between the two sides. A single-pass groove gives
the width directly. For two passes, the operator confirms that they form one
continuous groove and the panel subtracts the planned offset between paths.
The second measurement is optional. If both estimates differ by more than
0.02 mm, the operator must confirm which estimate to use. Only the selected
measurement is stored and used for the model. A strip result is not labeled
as groove verification. Existing profiles made using both measurements
retain their old readings and model.

The lane count and overlap selected in Test apply to the coupon.
