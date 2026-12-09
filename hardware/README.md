# Hardware

The fixture board in a 3D-printed enclosure: ESP32-S3 on a perfboard carrier, a 2-channel relay module, and a bay for the optional `power` module (18650 cell + charger).

Wiring and limits are in [`../profiles/fixture.yaml`](../profiles/fixture.yaml); the parts below follow it.

## Files

| File | What |
|---|---|
| [`enclosure/enclosure.py`](enclosure/enclosure.py) | Parametric enclosure generator. All board sizes and positions are constants at the top |
| [`../drawings/enclosure_base.stl`](../drawings/enclosure_base.stl) | Box, 137.9 × 91.4 × 30.4 mm (interior 128.5 × 82 × 28 mm) |
| [`../drawings/enclosure_lid.stl`](../drawings/enclosure_lid.stl) | Lid, already upside down for printing |

Regenerate the STL files after changing a constant:

```bash
pip install manifold3d trimesh matplotlib
python hardware/enclosure/enclosure.py          # writes to drawings/
```

## Layout

Seen from the front, left to right: the carrier with the ESP32-S3, the relay module, the 18650 bay. The TP4056 pocket is behind the relay module.

- **Front panel:** window for the DUT connector (IDC 2×7) the size of its shroud, with "1" and "14" engraved at its corners; a low slot at the height of the relay terminals' wire entries.
- **Back panel:** one USB-C port cut-out for each ESP32-S3 port and one for the charger. Each is a 10.5 × 4.5 mm slot for the plug's metal shell, inside a 13.5 × 7.5 × 1.6 mm recess for the plug's overmold, so the plug reaches a port that sits behind the wall.
- **Lid:** vent slots over the ESP32-S3.
- **Side walls:** three vent slots on each side.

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
| 23 | PETG filament | ~110 g (base 56.5 cm³ + lid 27.7 cm³, walls nearly solid) |

## Printing

- **Material:** PETG. PLA is fine for a desk. Do not use carbon- or metal-filled filament: it blocks Wi-Fi.
- **Settings:** 0.2 mm layers, no supports.
- **Orientation:** the base prints open side up; the lid STL is already upside down.

## Assembly

1. **Inserts.** Set the inserts with a soldering iron and an insert tip. The wall around the corner insert holes is 1.5 mm thick; do not overheat the inserts there, or the wall bulges.
2. **Carrier.** Solder the female headers so that the USB end of the ESP32-S3 is flush with the carrier's back edge. Otherwise the USB-C ports do not line up with the slots in the back wall.
3. **DUT connector.** Mount the IDC header on the front edge of the carrier, under the "DUT" window, with pin 1 at the lower left as seen from the front (next to the engraved "1"). Shrouded headers mark pin 1 with a triangle.
4. **Relay module.** Mount it with its screw terminals facing the front wall.

## Open items

- **ESP32-S3 USB-C port positions.** The slots are placed by `DEVKIT_USB_X` in `enclosure.py`, which is a guess. Measure the centre of each port from the board's left edge (board seen from above, USB end away from you) and regenerate before printing.
- **Wi-Fi antenna.** With USB to the back, the ESP32-S3 antenna sits over the perfboard copper, next to the DUT ribbon cable and the relays. Either cut the carrier away under the antenna (~18 × 8 mm), or use a WROOM-1U board with an external antenna and add an SMA hole.
- **Power module.** Choose part 15. The charger pocket and a cut-out for the power switch depend on it.
