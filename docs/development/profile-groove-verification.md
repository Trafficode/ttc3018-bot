# Profile groove verification

Open **Profile → Frez V → Kalibracja**. The current effective groove width,
cutting depth and measurement source are shown above the form. Desktop shows
the new reading next to the calculated width. The mobile form scrolls vertically
without pagination. Clearing the calibration still requires confirmation.

Measure a straight section away from corners at 0.01 mm resolution. A single
track gives the effective width directly. For two continuous tracks, enter
the combined width. The panel and server subtract the spacing between tracks.
A completed test supplies its saved spacing. For a manual measurement, the
spacing is the programmed single-track width times one minus the overlap
fraction. Use the original CAM width if it differs from the profile.

Confirm continuity when applicable and attest the physical measurement before
saving. An edit resets the confirmation. The server checks the profile revision,
test identity where applicable, measurement precision, track overlap and range.
It stores the fitted model and binds groove verification to the observation,
cutting conditions, effective width and UTC confirmation time.

New profile calibration accepts only a groove measurement. Historical profiles
keep their original readings, verification status and model. No automatic
migration occurs. Existing tests still mill the same coupon. Verification
does not establish electrical isolation. Recompute CAM after a profile change.

UI persistence checks use an isolated ProfileStore on localhost. They never
forward requests to the Raspberry Pi or serial controller, and do not attest
any real physical measurements.
