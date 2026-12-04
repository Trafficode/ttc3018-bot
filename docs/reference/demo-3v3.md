# Built-in 5 V to 3.3 V regulator demo

Open **Projekty PCB → Demo CNC — stabilizator 5 V → 3,3 V**. The single-sided
24 × 14 mm board is part of the application and needs no Tractor import.

| Project stage | What it makes |
| --- | --- |
| Ścieżki | X and Y tracks with 45° and 90° turns, an SOT-23-5 footprint and two 1206 footprints |
| Otwory | Four Ø1.0 mm holes for the power input and output |
| Obrys | One Ø3.2 mm demo hole in the free area below U1, then the rectangular outer cut |

Use the normal stock setup and actual tool profiles. A calibrated groove wider
than a pad gap may undercut the pads. Review the red copper loss in the CAM
preview before accepting it. Check that the remaining pads can be soldered.
The CAM still rejects shorts, severed conductors and erased copper islands.

Use a centre-cutting end mill smaller than the mounting holes. Set the outline
profile to tabs for the demo. Use a larger copper blank for the intact probe
frame and leave room for clamps and backing.
The demo hole has at least 0.9 mm of clearance from the designed copper.

## Assembly and checks

- **U1** is TLV75533PDBVR. Pin 1 is the upper-left pad viewed from the copper
  side with the demo hole below U1. EN is tied to IN. Pin 4 is unused.
- **C1/C2** are 4.7 µF, 16 V X7R ceramic capacitors in 1206. Check capacitance
  under DC bias. C1 is the input capacitor on the left, C2 is the output
  capacitor on the right.
- **J1** accepts regulated 5 V DC and **J2** supplies 3.3 V. Both are 5.08 mm
  pitch. Their upper pad is positive and the lower pad is ground.
- Use the connector pads for voltage measurements. Fit through-hole parts
  from the side opposite the copper. Solder SMD parts on the copper side.

Check isolation between input, output and ground on the bare board. After
assembly, verify about 3.3 V at J2. To check operation under load, connect an
external 68 Ω, 0.5 W resistor across J2 for a load of about 49 mA.
Software tests verify geometry and CAM. Physical and electrical validation
requires an assembled board.
