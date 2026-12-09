"""Parametric 3D-printed enclosure for the fixture board.

Builds two parts and writes them as STL:
  enclosure_base.stl  - box with standoffs, panel cut-outs, battery bay
  enclosure_lid.stl   - lid with vents and screw holes (exported upside down, ready to print)

Requires: pip install manifold3d trimesh matplotlib
Run:      python hardware/enclosure/enclosure.py [output_dir]   (default: drawings/)

Coordinates: X = width (left to right, seen from the front), Y = depth (front wall at
Y=0, back wall at max Y), Z = up. Board positions below are in interior coordinates:
(0, 0, 0) is the front-left corner of the floor's top face.

Everything that depends on real parts is a constant here. Measure your boards and
change the numbers before printing.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import trimesh
from manifold3d import CrossSection, Manifold, OpType
from matplotlib.font_manager import FontProperties
from matplotlib.textpath import TextPath

SEG = 48  # circle segments

# ---------------------------------------------------------------- shell
WALL = 2.4          # side walls
FLOOR = 2.4         # bottom
INNER_X = 128.5     # interior width: carrier 60 + relay 38.5 + 18650 bay 21.5 + gaps
INNER_Y = 82.0      # interior depth: set by the 60x80 carrier and the 77 mm 18650 holder
INNER_H = 28.0      # interior height (floor top to rim); relays are ~23 mm tall, lid lip 3 mm

# Corner screw towers, axis in the middle of the wall: they stick out 2.3 mm outside and
# round the interior corners by ~2 mm inside, clear of the carrier, relay and 18650 holder.
TOWER_OFFSET = WALL / 2  # tower axis distance from the interior corner, along X and Y
TOWER_R = 3.5
# Through holes in the corner towers for M3 heat-set brass inserts (OD ~4.5 mm, hole 4.0).
# Through, so an insert can be set from either end; the lid screws into the top ones.
SCREW_HOLE_D = 4.0
SCREW_HOLE_CHAMFER = 0.6  # lead-in at both ends so the insert starts straight

# ---------------------------------------------------------------- lid
LID_T = 2.4
LID_LIP_H = 3.0
LID_LIP_T = 1.6
LID_FIT = 0.3       # gap between the lip and the walls
LID_SCREW_D = 3.4   # M3 clearance, on the same axes as the insert holes in the base
# No countersink: the 7 mm towers leave no rim around one. Use button-head (ISO 7380)
# or socket-head (DIN 912) M3x8 screws; set e.g. 6.2 here to countersink for flat heads.
LID_CSK_D = 0.0

# ---------------------------------------------------------------- carrier board
# Perfboard 60x80 mm. The ESP32-S3 DevKit sits on female headers on it; the
# voltage divider, pull-ups and the DUT connector are soldered on it too.
# y puts the devkit's USB-C ports 0.3 mm from the back wall (see DEVKIT_USB_PROTRUDE).
CARRIER = dict(x=2.0, y=1.2, w=60.0, d=80.0, hole_inset=2.5)
CARRIER_STANDOFF_H = 6.0
# Blind holes for M2 heat-set brass inserts (OD ~3.5 mm, length 3-4 mm).
CARRIER_INSERT_D = 3.2
CARRIER_INSERT_DEPTH = 5.0
CARRIER_STANDOFF_OD = 6.5
PCB_T = 1.6

# DevKit on the carrier: USB end flush with the carrier's back edge.
DEVKIT_L = 63.5           # measured ESP32-S3 board, along Y (USB end at the back)
DEVKIT_W = 28.5           # along X
DEVKIT_X = 8.0            # devkit left edge, from the carrier's left edge
DEVKIT_HEADER_H = 8.5     # female header height
DEVKIT_PIN_SPACER = 2.5   # plastic strip of the devkit's male pins, rests on the female header
DEVKIT_PARTS_H = 3.3      # tallest parts on top of the devkit PCB (module shield, USB-C)
DEVKIT_USB_PROTRUDE = 0.5 # USB-C ports stick out past the devkit's edge by this much
# USB-C port centres, mm from the devkit's left edge, seen from above with the USB end away
# from you (as when looking at the enclosure from the front). MEASURE: these are a guess.
DEVKIT_USB_X = (7.25, 21.25)

# Port cut-out in the back wall: a slot for the plug's metal shell (8.3 x 2.5 mm) and,
# around it, a recess for the plug's overmold, so the plug reaches the port through the wall.
PORT_SLOT = (10.5, 4.5)
PORT_RECESS = (13.5, 7.5)
PORT_RECESS_DEPTH = 1.6   # leaves 0.8 mm of wall around the slot

# Right-angle 2x7 IDC box header on the carrier's front edge (DUT connector).
IDC_CENTER_X = 42.0       # from the carrier's left edge
IDC_WIN = (26.2, 9.8)     # shroud 25.4 x 8.9 + clearance
# Pinout is in hardware/README.md: odd pins in the lower row (next to the carrier), pin 1 on
# the left as seen from the front. "1" and "14" are engraved next to the window's corners.
PIN_MARK_SIZE = 3.5

# ---------------------------------------------------------------- relay module
# Common 2-channel 5 V relay module, 50 x 38.5 mm, 4 x M3 holes, screw terminals
# along the 38.5 mm edge that faces the front wall.
RELAY = dict(x=65.0, y=1.0, w=38.5, d=50.0, hole_inset=2.75)
RELAY_STANDOFF_H = 6.0
# Blind holes for M3 heat-set brass inserts (OD ~4.5 mm, length up to 5.7 mm).
# Deeper than the standoff: the hole goes 0.7 mm into the floor, leaving 1.7 mm below it.
RELAY_INSERT_D = 4.0
RELAY_INSERT_DEPTH = 6.7
RELAY_STANDOFF_OD = 8.0
INSERT_CHAMFER = 0.5      # lead-in at the top of every standoff hole
RELAY_TERM_WIN_H = 7.0    # slot at the height of the terminals' wire entries

# ---------------------------------------------------------------- power module bay (future)
BATT = dict(x=106.5, y=2.0, w=21.5, d=78.0)   # single 18650 holder, ~77 x 21 mm
BATT_RAIL_H = 4.0
TP4056 = dict(w=17.5, d=27.5)                 # 26 mm module + room for its USB port sticking out
TP4056_PCB_T = 1.0                            # module lies on the floor, USB-C on top

# ---------------------------------------------------------------- vents and text
TEXT_DEPTH = 0.6
FONT = FontProperties(family="DejaVu Sans", weight="bold")

OUT_X = INNER_X + 2 * WALL
OUT_Y = INNER_Y + 2 * WALL
BASE_H = FLOOR + INNER_H


# ================================================================= helpers
def box(x0, y0, z0, x1, y1, z1) -> Manifold:
    return Manifold.cube((x1 - x0, y1 - y0, z1 - z0)).translate((x0, y0, z0))


def cyl(x, y, z0, h, d, d_top=None) -> Manifold:
    r_top = -1.0 if d_top is None else d_top / 2
    return Manifold.cylinder(h, d / 2, r_top, SEG).translate((x, y, z0))


def interior(x, y, z) -> tuple[float, float, float]:
    """Interior coordinates -> world coordinates."""
    return x + WALL, y + WALL, z + FLOOR


def rounded_rect_xz(w, h, r) -> CrossSection:
    """Rounded rectangle centred at the origin, for panel cut-outs."""
    return CrossSection.square((w - 2 * r, h - 2 * r), center=True).offset(r, quality=SEG)


def text_2d(s: str, size: float) -> CrossSection:
    path = TextPath((0, 0), s, size=size, prop=FONT)
    polys = [np.asarray(p, dtype=float) for p in path.to_polygons() if len(p) >= 3]
    cs = CrossSection.even_odd(polys)
    (x0, y0, x1, y1) = cs.bounds()
    return cs.translate((-(x0 + x1) / 2, -(y0 + y1) / 2))


def front_cut(shape2d: CrossSection, cx, cz, depth) -> Manifold:
    """Cut into the front wall (Y=0), seen from the front: u -> +X, v -> +Z."""
    m = shape2d.extrude(depth + 0.2).rotate((90, 0, 0))  # extrusion now along -Y
    return m.translate((cx, depth + 0.1, cz))


def back_cut(shape2d: CrossSection, cx, cz, depth) -> Manifold:
    """Cut into the back wall, seen from behind: u -> -X, v -> +Z."""
    m = shape2d.extrude(depth + 0.2).rotate((90, 0, 0)).rotate((0, 0, 180))
    return m.translate((cx, OUT_Y - depth - 0.1, cz))


def port_cut(cx, cz) -> Manifold:
    """USB-C port in the back wall: slot through the wall plus an overmold recess outside."""
    slot = back_cut(rounded_rect_xz(*PORT_SLOT, 1.5), cx, cz, WALL)
    recess = back_cut(rounded_rect_xz(*PORT_RECESS, 2.5), cx, cz, PORT_RECESS_DEPTH)
    return slot + recess


def tower_centers():
    a = TOWER_OFFSET
    x0, y0 = WALL - a, WALL - a
    x1, y1 = WALL + INNER_X + a, WALL + INNER_Y + a
    return [(x0, y0), (x1, y0), (x0, y1), (x1, y1)]


def outline(h) -> Manifold:
    """Outer footprint (box plus corner towers), extruded to height h."""
    body = box(0, 0, 0, OUT_X, OUT_Y, h)
    towers = [cyl(cx, cy, 0, h, 2 * TOWER_R) for cx, cy in tower_centers()]
    return Manifold.batch_boolean([body, *towers], OpType.Add)


def standoffs(board, height, od, hole_d, hole_depth) -> tuple[list[Manifold], list[Manifold]]:
    """Posts under a board's four corner holes, and the insert holes to cut afterwards
    (separately, so a hole deeper than the post also goes into the floor)."""
    posts, holes = [], []
    i = board["hole_inset"]
    c = INSERT_CHAMFER
    for hx in (board["x"] + i, board["x"] + board["w"] - i):
        for hy in (board["y"] + i, board["y"] + board["d"] - i):
            x, y, z = interior(hx, hy, 0)
            top = z + height
            posts.append(cyl(x, y, z - 0.01, height + 0.01, od))
            holes.append(cyl(x, y, top - hole_depth, hole_depth + 1, hole_d))
            holes.append(cyl(x, y, top - c, c + 0.01, hole_d, hole_d + 2 * c))
    return posts, holes


# ================================================================= base
def build_base() -> Manifold:
    assert DEVKIT_X + DEVKIT_W <= CARRIER["w"], "devkit does not fit on the carrier (X)"
    assert DEVKIT_L <= CARRIER["d"], "devkit is longer than the carrier (Y)"
    shell = outline(BASE_H)
    cavity = box(WALL, WALL, FLOOR, WALL + INNER_X, WALL + INNER_Y, BASE_H + 1)
    base = shell - cavity
    # the towers reach into the interior corners
    base = Manifold.batch_boolean(
        [base, *[cyl(cx, cy, 0, BASE_H, 2 * TOWER_R) for cx, cy in tower_centers()]], OpType.Add
    )

    # through holes for heat-set inserts in the towers, chamfered at both ends
    c = SCREW_HOLE_CHAMFER
    for cx, cy in tower_centers():
        base -= cyl(cx, cy, -1, BASE_H + 2, SCREW_HOLE_D)
        base -= cyl(cx, cy, BASE_H - c, c + 0.01, SCREW_HOLE_D, SCREW_HOLE_D + 2 * c)
        base -= cyl(cx, cy, -0.01, c + 0.01, SCREW_HOLE_D + 2 * c, SCREW_HOLE_D)

    # standoffs
    adds, insert_holes = standoffs(
        CARRIER, CARRIER_STANDOFF_H, CARRIER_STANDOFF_OD, CARRIER_INSERT_D, CARRIER_INSERT_DEPTH
    )
    posts, holes = standoffs(
        RELAY, RELAY_STANDOFF_H, RELAY_STANDOFF_OD, RELAY_INSERT_D, RELAY_INSERT_DEPTH
    )
    adds += posts
    insert_holes += holes

    # 18650 holder bay: rail on the left plus end stops (the right wall is the other rail)
    b = BATT
    bx0, by0, z = interior(b["x"], b["y"], 0)
    bx1, by1 = bx0 + b["w"], by0 + b["d"]
    adds.append(box(bx0 - 1.6, by0 - 1.6, z - 0.01, bx0, by1 + 1.6, z + BATT_RAIL_H))
    adds.append(box(bx0, by0 - 1.6, z - 0.01, bx1, by0, z + BATT_RAIL_H))
    adds.append(box(bx0, by1, z - 0.01, bx1, min(by1 + 1.6, WALL + INNER_Y), z + BATT_RAIL_H))

    # TP4056 pocket behind the relay module, USB towards the back wall
    t = TP4056
    tcx = RELAY["x"] + RELAY["w"] / 2
    tx0, ty0, z = interior(tcx - t["w"] / 2, INNER_Y - t["d"], 0)
    tx1, ty1 = tx0 + t["w"], WALL + INNER_Y
    rail = 1.2
    adds.append(box(tx0 - rail, ty0 - rail, z - 0.01, tx0, ty1, z + 2.0))
    adds.append(box(tx1, ty0 - rail, z - 0.01, tx1 + rail, ty1, z + 2.0))
    adds.append(box(tx0, ty0 - rail, z - 0.01, tx1, ty0, z + 2.0))

    base = Manifold.batch_boolean([base, *adds], OpType.Add)
    base = base - Manifold.batch_boolean(insert_holes, OpType.Add)

    # ---- front panel
    carrier_top = CARRIER_STANDOFF_H + PCB_T
    idc_x = WALL + CARRIER["x"] + IDC_CENTER_X
    w, h = IDC_WIN
    base -= front_cut(rounded_rect_xz(w, h, 1.0), idc_x, FLOOR + carrier_top - 0.3 + h / 2, WALL)
    base -= front_cut(text_2d("DUT", 5.0), idc_x, FLOOR + carrier_top + h + 4.0, TEXT_DEPTH)
    win_z0 = FLOOR + carrier_top - 0.3
    m = PIN_MARK_SIZE
    base -= front_cut(text_2d("1", m), idc_x - w / 2 - 2.5, win_z0 + m / 2, TEXT_DEPTH)
    base -= front_cut(text_2d("14", m), idc_x + w / 2 + 3.5, win_z0 + h - m / 2, TEXT_DEPTH)

    relay_top = RELAY_STANDOFF_H + PCB_T
    relay_cx = WALL + RELAY["x"] + RELAY["w"] / 2
    rw, rh = RELAY["w"] - 2.0, RELAY_TERM_WIN_H
    base -= front_cut(rounded_rect_xz(rw, rh, 1.0), relay_cx, FLOOR + relay_top + rh / 2, WALL)
    base -= front_cut(text_2d("RELAYS", 4.5), relay_cx, FLOOR + relay_top + rh + 4.0, TEXT_DEPTH)

    # ---- back panel
    devkit_x0 = WALL + CARRIER["x"] + DEVKIT_X
    port_face = CARRIER["y"] + CARRIER["d"] + DEVKIT_USB_PROTRUDE
    assert port_face <= INNER_Y - 0.2, "devkit USB ports touch the back wall"
    devkit_pcb_top = carrier_top + DEVKIT_HEADER_H + DEVKIT_PIN_SPACER + PCB_T
    assert devkit_pcb_top + DEVKIT_PARTS_H + 1.0 <= INNER_H - LID_LIP_H, "devkit hits the lid lip"
    usb_cz = FLOOR + devkit_pcb_top + 1.6  # USB-C centre, connector on top of the PCB
    assert usb_cz - FLOOR + PORT_RECESS[1] / 2 <= INNER_H - 1.5, "USB recess too close to the rim"
    for px in DEVKIT_USB_X:
        base -= port_cut(devkit_x0 + px, usb_cz)
    # no room above the ports: label beside them, away from the corner tower
    label_x = devkit_x0 + max(DEVKIT_USB_X) + PORT_RECESS[0] / 2 + 7.0
    base -= back_cut(text_2d("USB", 4.0), label_x, usb_cz, TEXT_DEPTH)

    chg_cz = FLOOR + TP4056_PCB_T + 1.6
    base -= port_cut(WALL + tcx, chg_cz)
    base -= back_cut(text_2d("CHG", 4.0), WALL + tcx, chg_cz + PORT_RECESS[1] / 2 + 3.5, TEXT_DEPTH)

    # ---- side vents (left wall, next to the ESP32-S3)
    for i in range(3):
        z = FLOOR + 12 + i * 4.5
        base -= box(-0.1, WALL + 20, z, WALL + 0.1, WALL + 62, z + 2.0)
    # right wall (battery side)
    for i in range(3):
        z = FLOOR + 12 + i * 4.5
        base -= box(OUT_X - WALL - 0.1, WALL + 25, z, OUT_X + 0.1, WALL + 57, z + 2.0)

    return base


# ================================================================= lid
def build_lid() -> Manifold:
    plate = outline(LID_T)

    # lip that drops into the box
    x0, y0 = WALL + LID_FIT, WALL + LID_FIT
    x1, y1 = WALL + INNER_X - LID_FIT, WALL + INNER_Y - LID_FIT
    lip = box(x0, y0, -LID_LIP_H, x1, y1, 0.01) - box(
        x0 + LID_LIP_T, y0 + LID_LIP_T, -LID_LIP_H - 1, x1 - LID_LIP_T, y1 - LID_LIP_T, 1
    )
    # clear the towers in the interior corners
    for cx, cy in tower_centers():
        lip -= cyl(cx, cy, -LID_LIP_H - 1, LID_LIP_H + 2, 2 * (TOWER_R + LID_FIT))
    lid = plate + lip

    # screw holes, optionally countersunk
    csk_h = (LID_CSK_D - LID_SCREW_D) / 2
    for cx, cy in tower_centers():
        lid -= cyl(cx, cy, -1, LID_T + 2, LID_SCREW_D)
        if csk_h > 0:
            lid -= cyl(cx, cy, LID_T - csk_h, csk_h + 0.01, LID_SCREW_D, LID_CSK_D)

    # vent slots over the ESP32-S3 (devkit's USB end is flush with the carrier's back edge)
    n, pitch, slot = 7, 5.5, 2.2
    devkit_cx = WALL + CARRIER["x"] + DEVKIT_X + DEVKIT_W / 2
    dev_y1 = WALL + CARRIER["y"] + CARRIER["d"]
    dev_y0 = dev_y1 - DEVKIT_L
    vx0 = devkit_cx - ((n - 1) * pitch + slot) / 2
    for i in range(n):
        x = vx0 + i * pitch
        lid -= box(x, dev_y0 + 3, -1, x + slot, dev_y1 - 6, LID_T + 1)

    # label
    label = text_2d("FIXTURE  ESP32-S3", 5.0)
    lx = WALL + (RELAY["x"] + BATT["x"] + BATT["w"]) / 2
    lid -= label.extrude(TEXT_DEPTH + 0.1).translate((lx, WALL + INNER_Y / 2 + 6, LID_T - TEXT_DEPTH))
    sub = text_2d("fixture-mcp", 4.0)
    lid -= sub.extrude(TEXT_DEPTH + 0.1).translate((lx, WALL + INNER_Y / 2 - 6, LID_T - TEXT_DEPTH))

    return lid


# ================================================================= export
def save(m: Manifold, path: Path) -> None:
    mesh = m.to_mesh()
    verts = np.asarray(mesh.vert_properties)[:, :3]
    tm = trimesh.Trimesh(vertices=verts, faces=np.asarray(mesh.tri_verts), process=True)
    if not tm.is_watertight:
        raise RuntimeError(f"{path.name}: mesh is not watertight")
    tm.export(path)
    ext = tm.bounds[1] - tm.bounds[0]
    print(f"{path}: {ext[0]:.1f} x {ext[1]:.1f} x {ext[2]:.1f} mm, {len(tm.faces)} triangles")


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2] / "drawings"
    base = build_base()
    lid = build_lid()
    # print the lid with its top face on the bed
    lid_print = lid.rotate((180, 0, 0))
    lo = lid_print.bounding_box()
    lid_print = lid_print.translate((0, -lo[1], -lo[2]))
    save(base, out / "enclosure_base.stl")
    save(lid_print, out / "enclosure_lid.stl")


if __name__ == "__main__":
    main()
