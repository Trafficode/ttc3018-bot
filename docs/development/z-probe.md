# Probe input and automatic Z zero

The topbar shows the current logical PROBE input reported by GRBL, the machine
controller firmware. The **Sonda** label is visible on mobile and desktop.
The solid green circle means triggered. A hollow white circle means released.
A gray circle with a minus means disconnected, stale or unknown. The icon
and label share the action row centerline. In the mobile profile editor they
align with the station icon and status text above. The full reading is
available to screen readers, in the desktop tooltip and in the mobile
station details.
It is a digital contact indication, not a voltage measurement or proof that the
probe wire is connected. A fresh GRBL report without `Pn:P` means not triggered.
The operator can check the wiring with this indicator at any time.

The existing serial owner reads `?` status reports. No extra serial connection,
motion command or settings write is used for the indicator. Browser polling is
500 ms while connected; the idle serial poll is also 500 ms. Hold the clips
together for at least one second when testing.

## Operator workflow

1. Connect the probe wiring with machine power off: GND to the metal tool and
   S to exposed copper. Leave 5V unused. Keep the spindle switched off.
2. Power on, then explicitly connect CNC in the panel. Opening serial may reset
   the controller; do not do this during machining.
3. Touch the clips together until **Sonda** turns green, then separate them
   and verify the white ring returns. The start dialog reminds the operator
   to check the contact. No history of a manual short is required.
4. Position the tool close above copper and make sure a 1 mm upward retract
   above the contact surface is clear. Use no separate touch plate or paper.
5. In Zero, choose maximum descent (0.1 to 5 mm; default 1 mm) and feed
   (10 to 60 mm/min; default 20). Choose the smallest practical descent.
6. Select automatic Z zero and confirm at the machine. The tool descends only
   along Z, sets the copper contact as G54 Z=0, then moves to Z=1 mm.
7. Remove the tool clip before starting the spindle. Check the result before
   machining. This Zero-tab action measures one point. For a full grid and
   compensated file execution use [File surface measurement](surface-plan.md).

## Guards and failure behavior

Start requires Idle, no active file job, a fresh work position and MPos (machine
position) and an untriggered input. The backend checks
the confirmed position again, current modal G54/G21/G90/G94/M5, and the connection
settings `$6=1` and `$13=0`. This installation requires inverted probe logic,
confirmed by the operator's open/closed clip test. The inversion is stored in
the controller, so both the live indicator and G38.2 use the same contact logic.
There is no UI-only inversion or polarity toggle. Normal connection and probing
never write these settings automatically.

The bounded `G38.2` descent must return a successful `[PRB:...:1]` and subsequent
Idle. The controller's captured machine position is used to compensate for
stopping overshoot before `G10 L20 P1` assigns the Z offset. Only then does an
absolute `G0 Z1` retract run. X/Y are neither moved nor zeroed. Feed is left at
the probing value; jog commands and supported file jobs specify their own feed.

The RPi runs the probe over Wi-Fi or USB once the operator confirms it.
Stop, timeout, alarm, reset,
unexpected coordinates, missing status or serial failure abort through hold and
reset, then close the connection. No automatic retry, resume or reconnect occurs.
After abort, check the machine and spindle and establish zero again. An abort
after offset assignment may already have changed Z; no success is reported until
the retract finishes. The topbar Stop is available during every active phase.

```mermaid
flowchart LR
    A[Fresh state and open input] --> B[Operator confirmation]
    B --> C[Bounded G38.2 descent]
    C --> D[Successful contact and Idle]
    D --> E[Set G54 Z from contact]
    E --> F[Retract to Z=1 and confirm Idle]
    C --> G[Error or Stop: reset and disconnect]
```

## API and validation

`cnc.probe_triggered` is true, false or null. `cnc.probe_tested` records a triggered
Idle report since this connection. `cnc.z_probe` exposes phase, active state and
error. CSRF-protected actions are `probe_start` (confirmed, distance, feed and
expected position) and `probe_stop`. The panel reads progress from status.
The maintenance action `probe_polarity` writes only `$6` with confirmation,
expected previous value, fresh Idle and M5 guards, then reads the setting back.
It resets the input test and never retries an uncertain write. It is not exposed
as an operator UI control. `probe_inverted` reports the cached firmware setting.

Run `python -m unittest discover -s tests -v`, `node tests/test_web.cjs`,
`node tests/test_probe_web.cjs`, and the UI build. Local browser checks use a mock
API. Hardware-free tests cover pin transitions/staleness, start guards, contact
versus overshoot, completion, cancellation, malformed results, stale controller status and
timeouts. Physical probing still needs its first supervised validation on this
machine. Deployment itself does not initiate motion or reconnect CNC.
