# Hardware

The fixture board in a 3D-printed enclosure: ESP32-S3 on a perfboard carrier, a 2-channel relay module, and a bay for the optional `power` module (18650 cell + charger).

Wiring and limits are in [`../profiles/fixture.yaml`](../profiles/fixture.yaml); the parts below follow it.

## Files

| File | What |
|---|---|
| [`enclosure/enclosure.py`](enclosure/enclosure.py) | Parametric enclosure generator. All board sizes and positions are constants at the top |
| [`enclosure/topopt.py`](enclosure/topopt.py) | Topology optimisation: works out where the ribs go, see [Structure](#structure) |
| [`enclosure/ribs.json`](enclosure/ribs.json) | Rib layout written by `topopt.py`, read by `enclosure.py` |
| [`../drawings/enclosure_base.stl`](../drawings/enclosure_base.stl) | Box, 137.9 × 91.4 × 29.2 mm (interior 128.5 × 82 × 28 mm) |
| [`../drawings/enclosure_lid.stl`](../drawings/enclosure_lid.stl) | Lid, already upside down for printing |
| [`../drawings/topopt.png`](../drawings/topopt.png) | Rib layout and convergence of the optimisation |

Regenerate the STL files after changing a constant. The rib layout depends on the constants too, so run the optimisation first; `enclosure.py` warns if `ribs.json` was made for other constants.

```bash
pip install manifold3d trimesh matplotlib numpy scipy pypardiso
python hardware/enclosure/topopt.py             # ~20 min on 8 cores; writes ribs.json, drawings/topopt.png
python hardware/enclosure/enclosure.py          # writes the STL files to drawings/
python hardware/enclosure/topopt.py --verify    # optional: FE check of the result against the old enclosure
```

## Layout

Seen from the front, left to right: the carrier with the ESP32-S3, the relay module, the 18650 bay. The TP4056 pocket is behind the relay module.

- **Front panel:** window for the DUT connector (IDC 2×7) the size of its shroud, with "1" and "14" engraved at its corners; a low slot at the height of the relay terminals' wire entries.
- **Back panel:** openings for standard USB-C plugs (USB Type-C spec R2.0, fig. 3-3): the overmold may be up to 12.35 × 6.5 mm, and with the plug fully in it stops only 0.15–0.45 mm in front of the receptacle (§3.8.1.7, fig. 3-80). The receptacles sit 0.3 mm behind the inner face of the wall, so an opening for the overmold goes through the whole wall: 12.95 × 7.1 mm, 0.3 mm clearance per side. The two ESP32-S3 ports are 14 mm apart, too close for a wall between two openings, so they share one 26.95 mm wide opening; the charger has its own.
- **Lid:** vent slots over the ESP32-S3.
- **Side walls:** three vent slots on each side.
- **Floor:** the 18650 holder lies on a 1.2 mm pad, the TP4056 on a 1.4 mm pad, so the opening for its plug stays above the floor.

## Structure

The floor, the lid and the side walls are 1.2 mm skins (3 perimeters or 6 layers). Ribs stiffen them only where it pays off:

- **Floor:** ribs 3 mm high. Under the carrier and the relay board they leave at least 2.5 mm for leads.
- **Lid:** ribs 3 mm deep, level with the lip. The vent slots sit in a grille of the same depth: the 1.2 mm bars between the slots alone would be much weaker than the old 2.4 mm lid there.
- **Walls:** pilasters that take the wall to its full 2.4 mm. The top 3 mm of the walls, where the lid lip sits, is 2.4 mm all round, with a 45° chamfer under it. So are the walls next to the 18650 holder and the TP4056, which they hold in place.

Every rib is a vertical prism, so both parts still print without supports.

Where the ribs go comes from a topology optimisation, [`enclosure/topopt.py`](enclosure/topopt.py). The result is in [`../drawings/topopt.png`](../drawings/topopt.png).

- **Model.** The base and the lid together, standing on rubber feet under the corner towers. The lid is joined to the rim and the towers. The voxels are sliced from the real geometry, so towers, standoffs, cut-outs and bays are all in it. PETG is linear elastic: E = 2 GPa, ν = 0.38. Elements are 8-node hexahedra with incompatible modes.
- **Problem.** Use the least rib material such that, in every load case below, the box is at least as stiff as the same box with a solid 2.4 mm floor, lid and walls (the previous design). Stiffness here is compliance, the work done by the load.
  - The exception is twisting the whole box: the limit there is 2/3 of the old stiffness. Twisting loads the floor and the lid in in-plane shear, which wants a solid plate; ribs add little. Even with every rib zone filled, 1.2 mm skins do not reach the old twist stiffness.
- **Method.** SIMP density method with one design variable per column of voxels (this is what makes every rib a prism), a 3 mm density filter, Heaviside projection and MMA. It runs on a 2 mm mesh. `--verify` then analyses the built geometry on a 1.5 mm mesh.

Result, built parts against the previous design:

| Load case | What | Old: max. displacement | New | Stiffness new/old | Required |
|---|---|---|---|---|---|
| `lid_center` | 50 N down on a 20 mm pad, middle of the lid | 1431 µm | 1374 µm | 1.06 | ≥ 1.00 |
| `lid_left` | 50 N down on a 20 mm pad, lid over the ESP32-S3 vents | 4106 µm | 1721 µm | 2.21 | ≥ 1.00 |
| `lid_right` | 50 N down on a 20 mm pad, lid over the 18650 | 992 µm | 899 µm | 1.09 | ≥ 1.00 |
| `lid_pressure` | 100 N spread over the whole lid | 885 µm | 738 µm | 1.05 | ≥ 1.00 |
| `relay_screwdriver` | 40 N down on the relay terminals (front standoffs) | 128 µm | 118 µm | 1.01 | ≥ 1.00 |
| `plug_dut` | 30 N backwards on the carrier: plugging the DUT ribbon | 47 µm | 21 µm | 1.58 | ≥ 1.00 |
| `wall_left` | 30 N spread over the left wall | 195 µm | 202 µm | 1.00 | ≥ 1.00 |
| `wall_right` | 30 N spread over the right wall | 110 µm | 102 µm | 1.08 | ≥ 1.00 |
| `wall_front` | 30 N spread over the front wall | 58 µm | 55 µm | 1.10 | ≥ 1.00 |
| `wall_back` | 30 N spread over the back wall | 46 µm | 42 µm | 1.05 | ≥ 1.00 |
| `twist` | left feet held, 10 N up/down at the right feet | 110 µm | 146 µm | 0.71 | ≥ 0.67 |

Plastic: base 58.0 → 50.2 cm³, lid 27.7 → 27.2 cm³; 109 → 98 g of PETG (−10 %).

- **Stiffness is the compliance ratio,** so the peak displacement can move slightly against it. On `wall_left` the old/new compliance is 1.005, while the peak displacement is 7 µm (4 %) larger than before.
- **The walls stayed nearly solid.** The optimisation filled almost all of the wall band: for the side loads the old 2.4 mm walls were already close to the minimum. The saving comes from the floor and the lid.
- **The numbers are for comparing the two designs.** A 1.5 mm mesh is coarse for 1.2 mm skins, so absolute deflections are only approximate. The model covers stiffness only. It does not cover strength, impact, creep or the anisotropy of printed parts.

## Connecting a device under test

Signals go through the DUT connector; power goes through the relays. One ribbon cable runs from the enclosure to an adapter made for the particular device (pogo-pin jig, breakout, Dupont leads). The enclosure and the cable stay the same for every device.

```
 PSU +  ──► COM ┐ relay 0 (dut_power)
            NO ─┴──► PTC fuse ──► DUT power in
 PSU −  ───────────────────────► DUT GND ◄── fixture GND (ribbon)

 fixture [DUT IDC-14] ══ ribbon ══ [adapter for this DUT] ── DUT signals
```

### DUT connector pinout

IDC 2×7. Seen from the front: odd pins in the lower row (next to the carrier), even pins in the upper row, pin 1 on the left. The enclosure has "1" engraved at the lower left of the window and "14" at the upper right.

| Pin | Signal | GPIO | Direction | Notes |
|---|---|---|---|---|
| 1 | GND | — | | |
| 2 | `dut_rail` | 1 (ADC0) | ← DUT | DUT 3V3 rail, sensed through the ×2 divider. Used by the relay 0 guard |
| 3 | UART TX | 17 | → DUT | To DUT RX |
| 4 | UART RX | 18 | ← DUT | From DUT TX |
| 5 | GND | — | | |
| 6 | `dut_reset_n` | 4 | → DUT | 0 holds the DUT in reset; default 1 |
| 7 | I2C SDA | 8 | ↔ | |
| 8 | I2C SCL | 9 | → DUT | |
| 9 | GND | — | | |
| 10 | `dut_ready` | 6 | ← DUT | DUT drives 1 once booted; pulled down on the fixture |
| 11 | `aux_out` | 5 | → DUT | |
| 12 | `spare_in` | 7 | ← DUT | Pulled up on the fixture |
| 13 | `aux_in` | 2 (ADC1) | ← DUT | No divider: 0 to ~3.1 V |
| 14 | GND | — | | |

- **No power pin.** The connector carries no 3V3 from the fixture: the DUT is powered only through relay 0, so the fixture can always switch it off.
- **3.3 V logic only.** Never put 5 V on these pins.
- **Series resistors (part 9) are required.** When the DUT is off and a fixture line is high (`dut_reset_n` idles at 1, UART TX idles high), current flows into the DUT through its pin protection diodes. The DUT can then half-power itself, and the guard would read a false rail voltage. The resistors limit that current.

### Relay terminals

| Relay | Name | Use |
|---|---|---|
| 0 | `dut_power` | DUT power. After switching on, the board reads `dut_rail`; outside 0.5–3.6 V it switches the relay off again and the call returns `GUARD_TRIPPED` (short circuit, overvoltage) |
| 1 | `aux_power` | No guard. A second supply, a load, or a dry contact that presses a button or closes a jumper on the DUT |

- **Use NO, never NC.** When a run ends, the link drops or the run times out, the board switches every relay off. On NO that leaves the DUT unpowered; on NC it would power it.
- **Low voltage only,** up to about 24 V DC. The relays are rated for mains; the enclosure is not.
- **Connect PSU − to the fixture GND.** UART, I2C and the ADC need a common ground.

## Bill of materials

### Electronics

| # | Part | Qty | Notes |
|---|---|---|---|
| 1 | ESP32-S3 board, N16R8 (16 MB flash), 63.5 × 28.5 mm | 1 | A WROOM-1U variant takes an external antenna, see [Open items](#open-items) |
| 2 | 2-channel 5 V relay module, 50 × 38.5 mm, 4 × M3 holes | 1 | **Must switch on a high input level, or have an H/L trigger jumper.** The profile has `active_high: true`. Many cheap modules switch on a low level; if a module does not respond to a 3.3 V GPIO, get another one |
| 3 | Perfboard 60 × 80 mm (carrier) | 1 | M2 holes in the corners |
| 4 | Female pin header, 1 row, length to match the ESP32-S3 board | 2 | About 8.5 mm tall. The enclosure height assumes this |
| 5 | Right-angle shrouded IDC box header 2×7 | 1 | DUT connector, on the front edge of the carrier |
| 6 | IDC-14 socket + 14-way ribbon cable | 1 + ~0.5 m | Cable to the DUT |
| 7 | Resistor 100 kΩ | 2 | ×2 divider on `dut_rail` (ADC0, GPIO1) |
| 8 | Resistor 4.7 kΩ | 2 | I2C pull-ups (SDA 8, SCL 9) to 3V3, if the DUT has none |
| 9 | Resistor 220–330 Ω | 6–8 | In series on the lines to the DUT (GPIO 4–7, UART 17/18), to protect the pins |
| 10 | Capacitor 100 nF | 2 | On the ADC inputs (GPIO1, GPIO2) |
| 11 | Resettable fuse (PTC), 0.5 A | 1 | In the `dut_power` line after the relay. Hardware short-circuit protection that holds even if the firmware hangs |
| 12 | Silicone wire 24–26 AWG, several colours | ~2 m | Wiring inside the enclosure |

### Power module (`power`, optional)

| # | Part | Qty | Notes |
|---|---|---|---|
| 13 | 18650 cell with protection board | 1 | |
| 14 | Single 18650 holder with leads | 1 | About 77 × 21 mm, fits the bay |
| 15 | Charger + 5 V boost module (e.g. IP5306) | 1 | **Not chosen yet.** The pocket is sized for a TP4056 (26 × 17 mm); a TP4056 alone gives 3.0–4.2 V, not 5 V |
| 15a | …or TP4056 (USB-C, with protection) + MT3608 boost converter | 1 + 1 | Alternative; the enclosure has no place for the MT3608 yet |
| 16 | Power switch (mini slide or rocker) | 1 | **The enclosure has no cut-out for it yet** |

### Fasteners

| # | Part | Qty | Where |
|---|---|---|---|
| 17 | Brass heat-set insert M3, OD ~4.5 mm, length ≤ 5.7 mm | 8 (+4) | 4 in the top of the corner towers (lid), 4 in the relay standoffs. The tower holes go through, so 4 more can go in from below for feet or a mount |
| 18 | Brass heat-set insert M2, OD ~3.5 mm, length 3–4 mm | 4 | Carrier standoffs |
| 19 | Screw M3×8, button head (ISO 7380) or socket head (DIN 912) | 4 | Lid. **Not countersunk**: the lid holes are plain |
| 20 | Screw M3×5 or M3×6 | 4 | Relay module |
| 21 | Screw M2×5 | 4 | Carrier |
| 22 | Self-adhesive rubber feet | 4 | Optional |

### Printing

| # | Item | Qty |
|---|---|---|
| 23 | PETG filament | ~98 g (base 50.2 cm³ + lid 27.2 cm³) |

## Printing

- **Material:** PETG. PLA is fine for a desk. Do not use carbon- or metal-filled filament: it blocks Wi-Fi.
- **Settings:** 0.4 mm nozzle, 0.2 mm layers, no supports. Set at least 3 perimeters and 6 top/bottom layers so the 1.2 mm skins print solid: the stiffness figures in [Structure](#structure) assume solid plastic.
- **Orientation:** the base prints open side up; the lid STL is already upside down.

## Assembly

1. **Inserts.** Set the inserts with a soldering iron and an insert tip. The wall around the corner insert holes is 1.5 mm thick; do not overheat the inserts there, or the wall bulges.
2. **Carrier.** Solder the female headers so that the USB end of the ESP32-S3 is flush with the carrier's back edge. Otherwise the USB-C ports do not line up with the openings in the back wall.
3. **DUT connector.** Mount the IDC header on the front edge of the carrier, under the "DUT" window, with pin 1 at the lower left as seen from the front (next to the engraved "1"). Shrouded headers mark pin 1 with a triangle.
4. **Relay module.** Mount it with its screw terminals facing the front wall.

## Open items

- **ESP32-S3 USB-C port positions.** The openings are placed by `DEVKIT_USB_X` in `enclosure.py`, which is a guess. Measure the centre of each port from the board's left edge (board seen from above, USB end away from you), then run `topopt.py` and `enclosure.py` again before printing. Ports at least 14.95 mm apart get two separate openings.
- **Wi-Fi antenna.** With USB to the back, the ESP32-S3 antenna sits over the perfboard copper, next to the DUT ribbon cable and the relays. Either cut the carrier away under the antenna (~18 × 8 mm), or use a WROOM-1U board with an external antenna and add an SMA hole.
- **Power module.** Choose part 15. The charger pocket, the height of its USB-C opening and a cut-out for the power switch depend on it.
