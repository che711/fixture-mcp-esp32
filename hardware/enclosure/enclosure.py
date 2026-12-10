"""Parametric 3D-printed enclosure for the fixture board.

Builds two parts and writes them as STL:
  enclosure_base.stl  - box with standoffs, panel cut-outs, battery bay
  enclosure_lid.stl   - lid with vents and screw holes (exported upside down, ready to print)

The floor, the lid and the side walls are thin skins with ribs. This file sets the skins and
the zones where ribs may go; where the ribs actually go comes from the topology optimisation
in topopt.py, saved in ribs.json next to this file. Every rib is a vertical prism, so both
parts still print without supports.

Requires: pip install manifold3d trimesh matplotlib
Run:      python hardware/enclosure/enclosure.py [output_dir]   (default: drawings/)

Coordinates: X = width (left to right, seen from the front), Y = depth (front wall at
Y=0, back wall at max Y), Z = up. Board positions below are in interior coordinates:
(0, 0, 0) is the front-left corner of the floor's top face.

Everything that depends on real parts is a constant here. Measure your boards and
change the numbers before printing. After changing a constant, rerun topopt.py and then
this script.
"""

from __future__ import annotations

import hashlib
import json
import sys
import warnings
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import trimesh
from manifold3d import CrossSection, Manifold, OpType
from matplotlib.font_manager import FontProperties
from matplotlib.textpath import TextPath

SEG = 48  # circle segments
RIBS_JSON = Path(__file__).resolve().parent / "ribs.json"

# ---------------------------------------------------------------- shell
# Skins are the minimum; topopt.py adds ribs on the floor, under the lid and as pilasters in
# the inner half of the walls. FDM: 1.2 mm is 3 perimeters of a 0.4 mm nozzle, 6 layers of 0.2.
WALL = 2.4          # side walls at full thickness: rim band, pilasters, around the bays
WALL_SKIN = 1.2     # outer skin of the side walls, everywhere
FLOOR = 1.2         # floor skin
FLOOR_RIB_H = 3.0   # ribs on the floor; the PCBs sit 6 mm up, leaving room for leads under them
LEAD_CLEARANCE = 2.5  # through-hole leads and solder joints under the carrier and the relay board
INNER_X = 128.5     # interior width: carrier 60 + relay 38.5 + 18650 bay 21.5 + gaps
INNER_Y = 82.0      # interior depth: set by the 60x80 carrier and the 77 mm 18650 holder
INNER_H = 28.0      # interior height (floor top to rim); relays are ~23 mm tall, lid lip 3 mm
# The top of the walls (where the lid lip sits) is full thickness all round; below it a 45°
# chamfer goes down to the skin, so the band prints without supports.
RIM_CHAMFER = WALL - WALL_SKIN

# Corner screw towers. The axis is TOWER_OFFSET outside the interior corner (in the middle of
# a 2.4 mm wall): the towers stick out 2.3 mm outside and round the interior corners by ~2 mm
# inside, clear of the carrier, relay and 18650 holder.
TOWER_OFFSET = 1.2  # tower axis distance from the interior corner, along X and Y
TOWER_R = 3.5
# Through holes in the corner towers for M3 heat-set brass inserts (OD ~4.5 mm, hole 4.0).
# Through, so an insert can be set from either end; the lid screws into the top ones.
SCREW_HOLE_D = 4.0
SCREW_HOLE_CHAMFER = 0.6  # lead-in at both ends so the insert starts straight

# ---------------------------------------------------------------- lid
LID_T = 1.2         # lid skin
LID_LIP_H = 3.0
LID_LIP_T = 1.6
LID_FIT = 0.3       # gap between the lip and the walls
LID_RIB_H = LID_LIP_H  # ribs under the lid end level with the lip
LOUVRE_H = LID_RIB_H   # depth of the grille round the vent slots (0: no grille)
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

# USB-C, standard sizes (USB Type-C spec R2.0, fig. 3-3): plug shell 8.25 x 2.40 mm, overmold
# at most 12.35 x 6.5 mm, shell 6.65 mm out of the overmold. Fully mated, the overmold stops
# only 0.15-0.45 mm in front of the receptacle (§3.8.1.7, fig. 3-80), so it has to reach the
# receptacle: the opening goes through the whole wall. Openings closer than USB_MIN_WEB to
# each other merge into one.
USB_OVERMOLD = (12.35, 6.5)
USB_CLEARANCE = 0.3       # per side, around the largest overmold
USB_OPENING_R = 2.0       # corner radius
USB_MIN_WEB = 2.0
USB_CENTER_ABOVE_PCB = 1.6  # receptacle on top of the PCB, 3.2 mm tall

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
RELAY_PARTS_H = 15.5      # relay body above the module PCB
# Blind holes for M3 heat-set brass inserts (OD ~4.5 mm, length up to 5.7 mm). Deeper than
# the standoff: the hole goes into the floor and leaves RELAY_INSERT_FLOOR below it.
RELAY_INSERT_D = 4.0
RELAY_INSERT_FLOOR = 0.8
RELAY_INSERT_DEPTH = RELAY_STANDOFF_H + FLOOR - RELAY_INSERT_FLOOR
RELAY_STANDOFF_OD = 8.0
INSERT_CHAMFER = 0.5      # lead-in at the top of every standoff hole
RELAY_TERM_WIN_H = 7.0    # slot at the height of the terminals' wire entries

# ---------------------------------------------------------------- power module bay (future)
BATT = dict(x=106.5, y=2.0, w=21.5, d=78.0)   # single 18650 holder, ~77 x 21 mm
BATT_PAD_H = 1.2                              # the holder lies on a solid pad: 2.4 mm of floor there
BATT_RAIL_H = 4.0                             # rails and end stops, above the pad
BATT_H = 21.0                                 # holder with the cell
TP4056 = dict(w=17.5, d=27.5)                 # 26 mm module + room for its USB port sticking out
TP4056_PCB_T = 1.0                            # USB-C on top of the module
# The module lies on a pad, so the opening for a full-size overmold stays above the floor.
TP4056_PAD_H = 1.4
TP4056_RAIL_H = 2.0                           # rails around the module, above the pad

# ---------------------------------------------------------------- vents and text
TEXT_DEPTH = 0.5
FONT = FontProperties(family="DejaVu Sans", weight="bold")

OUT_X = INNER_X + 2 * WALL
OUT_Y = INNER_Y + 2 * WALL
BASE_H = FLOOR + INNER_H


def configure(**constants) -> None:
    """Change module constants and recompute the sizes derived from them.

    Used by topopt.py to build the old solid design for comparison.
    """
    g = globals()
    for name, value in constants.items():
        if name not in g or not name.isupper():
            raise KeyError(f"no constant {name}")
        g[name] = value
    g["OUT_X"] = INNER_X + 2 * WALL
    g["OUT_Y"] = INNER_Y + 2 * WALL
    g["BASE_H"] = FLOOR + INNER_H
    g["RIM_CHAMFER"] = WALL - WALL_SKIN
    g["RELAY_INSERT_DEPTH"] = RELAY_STANDOFF_H + FLOOR - RELAY_INSERT_FLOOR


def geometry_key() -> str:
    """Hash of the constants the rib layout depends on; stored in ribs.json."""
    names = sorted(
        n for n, v in globals().items()
        if n.isupper() and isinstance(v, (int, float, tuple, dict)) and n not in ("SEG",)
    )
    blob = json.dumps({n: globals()[n] for n in names}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


# ================================================================= helpers
def box(x0, y0, z0, x1, y1, z1) -> Manifold:
    return Manifold.cube((x1 - x0, y1 - y0, z1 - z0)).translate((x0, y0, z0))


def rect(x0, y0, x1, y1) -> CrossSection:
    return CrossSection.square((x1 - x0, y1 - y0)).translate((x0, y0))


def circle(x, y, d) -> CrossSection:
    return CrossSection.circle(d / 2, SEG).translate((x, y))


def cyl(x, y, z0, h, d, d_top=None) -> Manifold:
    r_top = -1.0 if d_top is None else d_top / 2
    return Manifold.cylinder(h, d / 2, r_top, SEG).translate((x, y, z0))


def prism(cs: CrossSection, z0, z1) -> Manifold:
    return cs.extrude(z1 - z0).translate((0, 0, z0))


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


def back_through(shape_xz: CrossSection) -> Manifold:
    """Opening through the whole back wall; shape in world (X, Z)."""
    return shape_xz.extrude(WALL + 0.2).rotate((90, 0, 0)).translate((0, OUT_Y + 0.1, 0))


def usb_opening(centres_xz: list[tuple[float, float]]) -> Manifold:
    """Through opening for standard USB-C plugs; ports closer than USB_MIN_WEB share one."""
    w = USB_OVERMOLD[0] + 2 * USB_CLEARANCE
    h = USB_OVERMOLD[1] + 2 * USB_CLEARANCE
    shapes = [rounded_rect_xz(w, h, USB_OPENING_R).translate((x, z)) for x, z in centres_xz]
    xs = sorted(x for x, _ in centres_xz)
    merge = any(b - a - w < USB_MIN_WEB for a, b in zip(xs, xs[1:]))
    cs = CrossSection.batch_hull(shapes) if merge else CrossSection.batch_boolean(shapes, OpType.Add)
    return back_through(cs)


def usb_opening_size() -> tuple[float, float]:
    return USB_OVERMOLD[0] + 2 * USB_CLEARANCE, USB_OVERMOLD[1] + 2 * USB_CLEARANCE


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
    c = INSERT_CHAMFER
    for hx, hy in board_holes(board):
        x, y, z = interior(hx, hy, 0)
        top = z + height
        posts.append(cyl(x, y, z - 0.01, height + 0.01, od))
        holes.append(cyl(x, y, top - hole_depth, hole_depth + 1, hole_d))
        holes.append(cyl(x, y, top - c, c + 0.01, hole_d, hole_d + 2 * c))
    return posts, holes


def board_holes(board) -> list[tuple[float, float]]:
    """Corner holes of a board, interior XY, front-left first, then back-left, front-right..."""
    i = board["hole_inset"]
    return [
        (hx, hy)
        for hx in (board["x"] + i, board["x"] + board["w"] - i)
        for hy in (board["y"] + i, board["y"] + board["d"] - i)
    ]


def batt_box():
    """18650 bay, world XY: (x0, y0, x1, y1) of the holder."""
    b = BATT
    x0, y0, _ = interior(b["x"], b["y"], 0)
    return x0, y0, x0 + b["w"], y0 + b["d"]


def tp4056_box():
    """TP4056 pocket behind the relay module, world XY, open towards the back wall."""
    t = TP4056
    tcx = RELAY["x"] + RELAY["w"] / 2
    x0, y0, _ = interior(tcx - t["w"] / 2, INNER_Y - t["d"], 0)
    return x0, y0, x0 + t["w"], WALL + INNER_Y


# ================================================================= rib zones
# Where topopt.py may put material, world XY. The ribs in ribs.json are clipped to these, so
# they never get into a board, the 18650 holder or a vent, whatever the layout.
def floor_rib_zone() -> CrossSection:
    """Interior floor minus what lies on the floor (18650 holder, TP4056 module)."""
    zone = rect(WALL, WALL, OUT_X - WALL, OUT_Y - WALL)
    bx0, by0, bx1, by1 = batt_box()
    tx0, ty0, tx1, ty1 = tp4056_box()
    return zone - rect(bx0, by0, bx1, by1) - rect(tx0, ty0, tx1, ty1)


def wall_band_zone() -> CrossSection:
    """Inner band of the side walls, between the skin and the full wall thickness."""
    outer = rect(WALL_SKIN, WALL_SKIN, OUT_X - WALL_SKIN, OUT_Y - WALL_SKIN)
    return outer - rect(WALL, WALL, OUT_X - WALL, OUT_Y - WALL)


def lid_vent_slots() -> list[tuple[float, float, float, float]]:
    """Vent slots over the ESP32-S3 (devkit's USB end is flush with the carrier's back edge)."""
    n, pitch, slot = 7, 5.5, 2.2
    devkit_cx = WALL + CARRIER["x"] + DEVKIT_X + DEVKIT_W / 2
    dev_y1 = WALL + CARRIER["y"] + CARRIER["d"]
    dev_y0 = dev_y1 - DEVKIT_L
    vx0 = devkit_cx - ((n - 1) * pitch + slot) / 2
    return [(vx0 + i * pitch, dev_y0 + 3, vx0 + i * pitch + slot, dev_y1 - 6) for i in range(n)]


LOUVRE_RIM = 1.6  # louvre frame around the vent slots


def lid_louvres() -> CrossSection:
    """Grille under the vents: the bars between the slots and a frame round them, as deep as
    the ribs. The 1.2 mm bars alone would be far weaker than the old 2.4 mm lid there."""
    slots = lid_vent_slots()
    x0 = min(s[0] for s in slots) - LOUVRE_RIM
    y0 = min(s[1] for s in slots) - LOUVRE_RIM
    x1 = max(s[2] for s in slots) + LOUVRE_RIM
    y1 = max(s[3] for s in slots) + LOUVRE_RIM
    grille = rect(x0, y0, x1, y1)
    for sx0, sy0, sx1, sy1 in slots:
        grille -= rect(sx0, sy0, sx1, sy1)
    return grille


def lid_rib_zone() -> CrossSection:
    """Under the lid, inside the lip, clear of the corner towers and the vent grille."""
    m = WALL + LID_FIT + LID_LIP_T
    zone = rect(m, m, OUT_X - m, OUT_Y - m)
    for cx, cy in tower_centers():
        zone -= circle(cx, cy, 2 * (TOWER_R + LID_FIT))
    (x0, y0, x1, y1) = lid_louvres().bounds()
    return zone - rect(x0, y0, x1, y1)


# ================================================================= rib layout
@dataclass
class Layout:
    """Rib footprints, world XY: floor ribs, wall pilasters, lid ribs."""
    floor: CrossSection
    wall: CrossSection
    lid: CrossSection


FULL = "full"  # every zone filled: the most material topopt.py may use


def load_layout(path: Path = RIBS_JSON) -> Layout:
    data = json.loads(path.read_text())
    if data.get("geometry_key") != geometry_key():
        warnings.warn(
            f"{path.name} was made for other constants; the ribs are still clipped to the "
            "zones, but rerun topopt.py for an optimal layout",
            stacklevel=2,
        )

    def cs(polys):
        return CrossSection.even_odd([np.asarray(p, dtype=float) for p in polys])

    return Layout(floor=cs(data["floor"]), wall=cs(data["wall"]), lid=cs(data["lid"]))


def resolve(layout) -> Layout | None:
    if layout == FULL:
        return Layout(floor=floor_rib_zone(), wall=wall_band_zone(), lid=lid_rib_zone())
    return layout


# ================================================================= base
def build_base(layout: Layout | str | None = None) -> Manifold:
    """Base with the ribs of `layout`; None builds only the skins, FULL fills every zone."""
    assert DEVKIT_X + DEVKIT_W <= CARRIER["w"], "devkit does not fit on the carrier (X)"
    assert DEVKIT_L <= CARRIER["d"], "devkit is longer than the carrier (Y)"
    assert FLOOR_RIB_H + LEAD_CLEARANCE <= min(CARRIER_STANDOFF_H, RELAY_STANDOFF_H), \
        "floor ribs reach the leads under the boards"
    assert RELAY_INSERT_DEPTH >= 5.7 + 0.5, "relay insert hole too short for a 5.7 mm insert"
    layout = resolve(layout)
    shell = outline(BASE_H)
    cavity = box(WALL_SKIN, WALL_SKIN, FLOOR, OUT_X - WALL_SKIN, OUT_Y - WALL_SKIN, BASE_H + 1)
    base = shell - cavity
    adds = [cyl(cx, cy, 0, BASE_H, 2 * TOWER_R) for cx, cy in tower_centers()]

    # full-thickness rim band where the lid lip sits, with a 45° chamfer under it
    z_rim = BASE_H - LID_LIP_H
    inner_skin = (WALL_SKIN, WALL_SKIN, OUT_X - WALL_SKIN, OUT_Y - WALL_SKIN)
    inner_wall = (WALL, WALL, OUT_X - WALL, OUT_Y - WALL)
    band = box(*inner_skin[:2], z_rim - RIM_CHAMFER, *inner_skin[2:], BASE_H)
    hole = Manifold.batch_hull([
        box(*inner_skin[:2], z_rim - RIM_CHAMFER - 0.01, *inner_skin[2:], z_rim - RIM_CHAMFER),
        box(*inner_wall[:2], z_rim, *inner_wall[2:], BASE_H + 1),
    ])
    adds.append(band - hole)

    # standoffs
    posts, insert_holes = standoffs(
        CARRIER, CARRIER_STANDOFF_H, CARRIER_STANDOFF_OD, CARRIER_INSERT_D, CARRIER_INSERT_DEPTH
    )
    adds += posts
    posts, holes = standoffs(
        RELAY, RELAY_STANDOFF_H, RELAY_STANDOFF_OD, RELAY_INSERT_D, RELAY_INSERT_DEPTH
    )
    adds += posts
    insert_holes += holes

    # 18650 holder bay: a pad, a rail on the left plus end stops; on the right the wall is the
    # rail, so the wall stays full thickness there up to the rail height
    bx0, by0, bx1, by1 = batt_box()
    z = FLOOR
    top = z + BATT_PAD_H + BATT_RAIL_H
    adds.append(box(bx0, by0, z - 0.01, bx1, by1, z + BATT_PAD_H))
    adds.append(box(bx0 - 1.6, by0 - 1.6, z - 0.01, bx0, by1 + 1.6, top))
    adds.append(box(bx0, by0 - 1.6, z - 0.01, bx1, by0, top))
    adds.append(box(bx0, by1, z - 0.01, bx1, min(by1 + 1.6, WALL + INNER_Y), top))
    adds.append(box(OUT_X - WALL - 0.01, by0 - 1.6, z - 0.01, OUT_X - WALL_SKIN + 0.01, by1 + 1.6, top))

    # TP4056 pocket behind the relay module, USB towards the back wall: a pad, rails on three
    # sides, and the wall behind it full thickness so the module cannot slide back
    tx0, ty0, tx1, ty1 = tp4056_box()
    rail = 1.2
    pad_top = z + TP4056_PAD_H
    rail_top = pad_top + TP4056_RAIL_H
    adds.append(box(tx0, ty0, z - 0.01, tx1, ty1, pad_top))
    adds.append(box(tx0 - rail, ty0 - rail, z - 0.01, tx0, ty1, rail_top))
    adds.append(box(tx1, ty0 - rail, z - 0.01, tx1 + rail, ty1, rail_top))
    adds.append(box(tx0, ty0 - rail, z - 0.01, tx1, ty0, rail_top))
    adds.append(box(tx0 - rail, OUT_Y - WALL - 0.01, z - 0.01, tx1 + rail, OUT_Y - WALL_SKIN + 0.01, rail_top))

    # ribs from the layout, clipped to their zones
    if layout is not None:
        floor_ribs = layout.floor ^ floor_rib_zone()
        if not floor_ribs.is_empty():
            adds.append(prism(floor_ribs, FLOOR - 0.01, FLOOR + FLOOR_RIB_H))
        pilasters = layout.wall ^ wall_band_zone()
        if not pilasters.is_empty():
            adds.append(prism(pilasters, FLOOR - 0.01, z_rim - RIM_CHAMFER + 0.01))

    base = Manifold.batch_boolean([base, *adds], OpType.Add)
    base = base - Manifold.batch_boolean(insert_holes, OpType.Add)

    # through holes for heat-set inserts in the towers, chamfered at both ends
    c = SCREW_HOLE_CHAMFER
    for cx, cy in tower_centers():
        base -= cyl(cx, cy, -1, BASE_H + 2, SCREW_HOLE_D)
        base -= cyl(cx, cy, BASE_H - c, c + 0.01, SCREW_HOLE_D, SCREW_HOLE_D + 2 * c)
        base -= cyl(cx, cy, -0.01, c + 0.01, SCREW_HOLE_D + 2 * c, SCREW_HOLE_D)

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
    assert relay_top + RELAY_PARTS_H + 1.0 <= INNER_H - LID_RIB_H, "relays hit the lid ribs"
    assert BATT_PAD_H + BATT_H + 1.0 <= INNER_H - LID_RIB_H, "18650 holder hits the lid ribs"
    relay_cx = WALL + RELAY["x"] + RELAY["w"] / 2
    rw, rh = RELAY["w"] - 2.0, RELAY_TERM_WIN_H
    base -= front_cut(rounded_rect_xz(rw, rh, 1.0), relay_cx, FLOOR + relay_top + rh / 2, WALL)
    base -= front_cut(text_2d("RELAYS", 4.5), relay_cx, FLOOR + relay_top + rh + 4.0, TEXT_DEPTH)

    # ---- back panel
    ow, oh = usb_opening_size()
    devkit_x0 = WALL + CARRIER["x"] + DEVKIT_X
    port_face = CARRIER["y"] + CARRIER["d"] + DEVKIT_USB_PROTRUDE
    assert port_face <= INNER_Y - 0.2, "devkit USB ports touch the back wall"
    devkit_pcb_top = carrier_top + DEVKIT_HEADER_H + DEVKIT_PIN_SPACER + PCB_T
    assert devkit_pcb_top + DEVKIT_PARTS_H + 1.0 <= INNER_H - LID_RIB_H, "devkit hits the lid ribs"
    usb_cz = FLOOR + devkit_pcb_top + USB_CENTER_ABOVE_PCB
    assert usb_cz - FLOOR + oh / 2 <= INNER_H - 1.5, "USB opening too close to the rim"
    base -= usb_opening([(devkit_x0 + px, usb_cz) for px in DEVKIT_USB_X])
    # no room above the ports: label beside them, away from the corner tower
    label_x = devkit_x0 + max(DEVKIT_USB_X) + ow / 2 + 6.0
    base -= back_cut(text_2d("USB", 4.0), label_x, usb_cz, TEXT_DEPTH)

    chg_x = (tx0 + tx1) / 2
    chg_cz = pad_top + TP4056_PCB_T + USB_CENTER_ABOVE_PCB
    assert chg_cz - oh / 2 >= FLOOR + 0.3, "charger USB opening cuts into the floor"
    base -= usb_opening([(chg_x, chg_cz)])
    base -= back_cut(text_2d("CHG", 4.0), chg_x, chg_cz + oh / 2 + 3.5, TEXT_DEPTH)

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
def build_lid(layout: Layout | str | None = None) -> Manifold:
    """Lid with its top face at z = LID_T, lip and ribs below z = 0."""
    layout = resolve(layout)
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
    parts = [plate, lip]
    if LOUVRE_H > 0:
        parts.append(prism(lid_louvres(), -LOUVRE_H, 0.01))
    if layout is not None:
        ribs = layout.lid ^ lid_rib_zone()
        if not ribs.is_empty():
            parts.append(prism(ribs, -LID_RIB_H, 0.01))
    lid = Manifold.batch_boolean(parts, OpType.Add)

    # screw holes, optionally countersunk
    csk_h = (LID_CSK_D - LID_SCREW_D) / 2
    for cx, cy in tower_centers():
        lid -= cyl(cx, cy, -1, LID_T + 2, LID_SCREW_D)
        if csk_h > 0:
            lid -= cyl(cx, cy, LID_T - csk_h, csk_h + 0.01, LID_SCREW_D, LID_CSK_D)

    for x0, y0, x1, y1 in lid_vent_slots():
        lid -= box(x0, y0, -LID_RIB_H - 1, x1, y1, LID_T + 1)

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
    print(
        f"{path}: {ext[0]:.1f} x {ext[1]:.1f} x {ext[2]:.1f} mm, "
        f"{tm.volume / 1000:.1f} cm3, {len(tm.faces)} triangles"
    )


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2] / "drawings"
    if not RIBS_JSON.exists():
        sys.exit(f"{RIBS_JSON} not found: run topopt.py first")
    layout = load_layout()
    base = build_base(layout)
    lid = build_lid(layout)
    # print the lid with its top face on the bed
    lid_print = lid.rotate((180, 0, 0))
    lo = lid_print.bounding_box()
    lid_print = lid_print.translate((0, -lo[1], -lo[2]))
    save(base, out / "enclosure_base.stl")
    save(lid_print, out / "enclosure_lid.stl")


if __name__ == "__main__":
    main()
