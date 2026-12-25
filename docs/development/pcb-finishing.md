# PCB isolation joins and historical cleanup records

The operator panel keeps the saved overrun at closing points and connected ends.
It shows a nonzero value in the confirmation. New workspaces default to zero. A join follows
existing paths. CAM checks the emitted NC and counts accepted joins.
The V-bit profile separately controls the overlap between adjacent lanes.
See [machining profiles](pcb-profiles.md).

## Archived operations

The panel offers Ścieżki, Otwory and Obrys. Opening a workspace that had
cleanup selected now opens Ścieżki. Stored CAM history, setup IDs and
recovery records remain intact. The panel rejects new cleanup preparation,
measurement, loading and execution requests. An interrupted historical
operation still has its recovery controls.

Tractor can still display isolated islands in an offline copper simulation.
This overlay does not add a machining stage. The legacy planner replays
the recorded isolation program and excludes copper connected to designed
features, including thermal spokes. Its rounded paths are checked separately.
See [CAM preparation](cam-preparation.md) for preview limitations.
