"""Topology optimisation of the enclosure: where its ribs go.

The enclosure (enclosure.py) is thin skins - floor, lid and side walls - plus ribs: on the
floor, under the lid, and pilasters in the inner half of the walls. This script decides where
the ribs go and writes them to ribs.json, which enclosure.py builds.

Problem. Minimise the volume of rib material subject to: in every load case of LOAD_CASES the
assembled box (base + lid, on rubber feet) is at least as stiff as the old enclosure, which
had a solid 2.4 mm floor, lid and walls. Stiffness is measured by compliance (the work of the
load), each case divided by the old enclosure's compliance in the same case. The exception is
twisting the whole box: there the solid 2.4 mm floor and lid were far stiffer than needed and
ribs are a poor way to match them (in-plane shear wants a solid plate), so the limit is 1.5x.

Method. Density-based topology optimisation (SIMP, p = 3) on a voxel model of the base and
the lid together, linear elastic PETG, 8-node hexahedra with incompatible modes (they bend
well with two elements through a skin). The voxels come from slicing the real geometry of
enclosure.py, so cut-outs, towers, standoffs and bays are all in the model. There is one
design variable per column of voxels, so every rib comes out as a vertical prism and both
parts still print without supports. Density filter, Heaviside projection with continuation,
MMA (Svanberg) for the update. One MKL PARDISO factorisation per support set per iteration
serves all load cases of that set. The optimisation runs on a 2 mm mesh; --verify analyses the
built parts (ribs smoothed, clipped to their zones) on a 1.5 mm mesh.

Run:
  python hardware/enclosure/topopt.py            # optimise -> ribs.json, drawings/topopt.png
  python hardware/enclosure/topopt.py --verify   # FE check of the built parts vs the old ones
Requires: pip install numpy scipy manifold3d trimesh matplotlib pypardiso
(~15 min on 8 cores; without pypardiso it falls back to SciPy and is far slower)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import scipy.sparse as sp
from manifold3d import CrossSection, JoinType, Manifold
from matplotlib.path import Path as MplPath
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import enclosure as enc  # noqa: E402

DRAWINGS = HERE.parents[1] / "drawings"

# ---------------------------------------------------------------- material and mesh
E_PETG = 2000.0     # MPa, printed PETG
NU_PETG = 0.38
DENSITY = 1.27      # g/cm3
H_XY = 1.5          # in-plane voxel size for the check, mm
H_XY_OPT = 2.0      # and for the optimisation
H_Z_SKIN = 0.6      # voxel height in the skins
H_Z_RIB = 1.0       # in the rib zones
H_Z_WALL = 2.0      # elsewhere (only walls, towers and standoffs there)
FOOT_R = 5.0        # rubber feet under the corner towers

# ---------------------------------------------------------------- optimisation
PENAL = 3.0
E_MIN = 1e-6
R_FILTER = 3.0      # mm: ribs come out at least ~3 mm wide
ETA = 0.5
BETAS = ((1, 25), (2, 10), (4, 10), (8, 10), (16, 10))  # (beta, iterations)
MOVE = 0.1
R_MAX = 0.97        # compliance limit relative to the old enclosure; 3 % margin for smoothing
MIN_RIB_W = 1.6     # mm, 4 lines of a 0.4 mm nozzle; thinner bits of the layout are dropped
# Density at which the result is cut into ribs. Below 0.5 on purpose: a thin member that ended
# up half dense still carries load in the model, so it becomes a full rib rather than a sliver
# that MIN_RIB_W would drop.
CUT_LEVEL = 0.4

# The old enclosure, the reference every load case is compared with.
BASELINE = dict(FLOOR=2.4, LID_T=2.4, WALL_SKIN=2.4, BATT_PAD_H=0.0, LOUVRE_H=0.0)


# ================================================================= load cases
@dataclass
class LoadCase:
    name: str
    support: str       # "feet": on four feet; "cantilever": left feet held, right end free
    limit: float       # compliance allowed, relative to the old enclosure
    what: str


LOAD_CASES = [
    LoadCase("lid_center", "feet", 1.0, "50 N down on a 20 mm pad, middle of the lid"),
    LoadCase("lid_left", "feet", 1.0, "50 N down on a 20 mm pad, lid over the ESP32-S3 vents"),
    LoadCase("lid_right", "feet", 1.0, "50 N down on a 20 mm pad, lid over the 18650"),
    LoadCase("lid_pressure", "feet", 1.0, "100 N spread over the whole lid"),
    LoadCase("relay_screwdriver", "feet", 1.0, "40 N down on the relay terminals (front standoffs)"),
    LoadCase("plug_dut", "feet", 1.0, "30 N backwards on the carrier: plugging the DUT ribbon"),
    LoadCase("wall_left", "feet", 1.0, "30 N spread over the left wall"),
    LoadCase("wall_right", "feet", 1.0, "30 N spread over the right wall"),
    LoadCase("wall_front", "feet", 1.0, "30 N spread over the front wall"),
    LoadCase("wall_back", "feet", 1.0, "30 N spread over the back wall"),
    LoadCase("twist", "cantilever", 1.5, "left feet held, 10 N up/down at the right feet"),
]
LIMITS = np.array([lc.limit for lc in LOAD_CASES])


@contextmanager
def constants(**values):
    """Temporarily change enclosure.py constants (for the old design)."""
    old = {k: getattr(enc, k) for k in values}
    enc.configure(**values)
    try:
        yield
    finally:
        enc.configure(**old)


# ================================================================= element
def hex_ke(a: float, b: float, c: float) -> np.ndarray:
    """Stiffness of an a x b x c brick (E = 1): 8 nodes plus Wilson's incompatible modes,
    condensed out. Nodes: (-,-,-) (+,-,-) (+,+,-) (-,+,-) then the same at +z."""
    nu = NU_PETG
    lam = nu / ((1 + nu) * (1 - 2 * nu))
    mu = 1 / (2 * (1 + nu))
    D = np.zeros((6, 6))
    D[:3, :3] = lam
    D[np.arange(3), np.arange(3)] += 2 * mu
    D[3:, 3:] = np.eye(3) * mu
    sx = np.array([-1, 1, 1, -1, -1, 1, 1, -1])
    sy = np.array([-1, -1, 1, 1, -1, -1, 1, 1])
    sz = np.array([-1, -1, -1, -1, 1, 1, 1, 1])
    g = 1 / np.sqrt(3)
    K = np.zeros((33, 33))
    for xi in (-g, g):
        for eta in (-g, g):
            for zeta in (-g, g):
                gx = np.r_[sx * (1 + eta * sy) * (1 + zeta * sz) / 8 * 2 / a, -2 * xi * 2 / a, 0, 0]
                gy = np.r_[sy * (1 + xi * sx) * (1 + zeta * sz) / 8 * 2 / b, 0, -2 * eta * 2 / b, 0]
                gz = np.r_[sz * (1 + xi * sx) * (1 + eta * sy) / 8 * 2 / c, 0, 0, -2 * zeta * 2 / c]
                B = np.zeros((6, 33))
                B[0, 0::3] = gx
                B[1, 1::3] = gy
                B[2, 2::3] = gz
                B[3, 0::3], B[3, 1::3] = gy, gx
                B[4, 1::3], B[4, 2::3] = gz, gy
                B[5, 0::3], B[5, 2::3] = gz, gx
                K += B.T @ D @ B * (a * b * c / 8)
    Kci = K[:24, 24:]
    return K[:24, :24] - Kci @ np.linalg.solve(K[24:, 24:], Kci.T)


# ================================================================= voxel grid
def axis(keys, lo: float, hi: float, hmax, merge: float = 0.25) -> np.ndarray:
    """Node coordinates on [lo, hi]: every key (closer ones merged), gaps split to <= hmax(mid)."""
    pts = [lo]
    for v in np.unique(np.round(np.asarray(keys, float), 3)):
        if lo + merge <= v <= hi - merge and v - pts[-1] >= merge:
            pts.append(float(v))
    pts.append(hi)
    out = [lo]
    for a, b in zip(pts[:-1], pts[1:]):
        n = max(1, int(np.ceil((b - a) / hmax(0.5 * (a + b)) - 1e-9)))
        out.extend(a + (b - a) * np.arange(1, n + 1) / n)
    return np.asarray(out)


def face_levels(m: Manifold, dim: int, min_area: float) -> list[float]:
    """Coordinates along `dim` of the faces facing along it, with enough area: feature edges."""
    mesh = m.to_mesh()
    v = np.asarray(mesh.vert_properties)[:, :3]
    t = np.asarray(mesh.tri_verts)
    n = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
    area = np.linalg.norm(n, axis=1) / 2
    ok = np.abs(n[:, dim]) > 0.999 * np.linalg.norm(n, axis=1)
    lv = np.round(v[t[ok, 0], dim], 2)
    levels, inv = np.unique(lv, return_inverse=True)
    tot = np.bincount(inv, weights=area[ok])
    return list(levels[tot >= min_area])


def inside(m: Manifold, xc, yc, zc) -> np.ndarray:
    """Which voxel centres are inside m: slice per layer, point-in-polygon (even-odd)."""
    X, Y = np.meshgrid(xc, yc, indexing="ij")
    P = np.column_stack([X.ravel(), Y.ravel()])
    out = np.zeros((len(xc), len(yc), len(zc)), bool)
    lo, hi = m.bounding_box()[2], m.bounding_box()[5]
    for k, z in enumerate(zc):
        if not lo < z < hi:
            continue
        hit = np.zeros(len(P), bool)
        for poly in m.slice(z).to_polygons():
            poly = np.asarray(poly)
            (x0, y0), (x1, y1) = poly.min(0), poly.max(0)
            sel = (P[:, 0] > x0) & (P[:, 0] < x1) & (P[:, 1] > y0) & (P[:, 1] < y1)
            if sel.any():
                hit[sel] ^= MplPath(poly).contains_points(P[sel])
        out[:, :, k] = hit.reshape(len(xc), len(yc))
    return out


@dataclass
class Voxels:
    x: np.ndarray       # node lines
    y: np.ndarray
    z: np.ndarray
    solid: np.ndarray   # (nx, ny, nz): material that is always there
    var: np.ndarray     # (nx, ny, nz): design variable of the voxel, -1 if none
    field: list[str]    # per design variable: "floor", "wall" or "lid"
    col: np.ndarray     # per design variable: (i, j) of its column


def voxelize(base: Manifold, lid: Manifold, base_max: Manifold | None = None,
             lid_max: Manifold | None = None, h_xy: float = H_XY) -> Voxels:
    """Voxel model of the assembled box; with *_max, the difference becomes the design zone."""
    lid_at = lid.translate((0, 0, enc.BASE_H))
    big = [base, lid_at] + ([base_max, lid_max.translate((0, 0, enc.BASE_H))] if base_max else [])
    xk, yk, zk = [], [], []
    for m in big:
        xk += face_levels(m, 0, 20.0)
        yk += face_levels(m, 1, 20.0)
        zk += face_levels(m, 2, 5.0)
    for w in (enc.WALL_SKIN, enc.WALL, enc.WALL + enc.LID_FIT, enc.WALL + enc.LID_FIT + enc.LID_LIP_T):
        xk += [w, enc.OUT_X - w]
        yk += [w, enc.OUT_Y - w]
    B = enc.BASE_H
    zk += [enc.FLOOR, enc.FLOOR + enc.FLOOR_RIB_H, B - enc.LID_LIP_H - enc.RIM_CHAMFER,
           B - enc.LID_RIB_H, B, B + enc.LID_T]
    t = enc.TOWER_R + enc.TOWER_OFFSET - enc.WALL

    def hz(z):
        if z < enc.FLOOR or z > B:
            return H_Z_SKIN
        if z < enc.FLOOR + enc.FLOOR_RIB_H or z > B - enc.LID_RIB_H:
            return H_Z_RIB
        return H_Z_WALL

    x = axis(xk, -t, enc.OUT_X + t, lambda _: h_xy)
    y = axis(yk, -t, enc.OUT_Y + t, lambda _: h_xy)
    z = axis(zk, 0.0, B + enc.LID_T, hz, merge=0.2)
    xc, yc, zc = (x[1:] + x[:-1]) / 2, (y[1:] + y[:-1]) / 2, (z[1:] + z[:-1]) / 2
    solid = inside(base, xc, yc, zc) | inside(lid_at, xc, yc, zc)
    var = -np.ones(solid.shape, np.int64)
    fields: list[str] = []
    cols: list[tuple[int, int]] = []
    if base_max is not None:
        lid_max_at = lid_max.translate((0, 0, B))
        design = (inside(base_max, xc, yc, zc) | inside(lid_max_at, xc, yc, zc)) & ~solid
        X, Y = np.meshgrid(xc, yc, indexing="ij")
        interior = (X > enc.WALL) & (X < enc.OUT_X - enc.WALL) & (Y > enc.WALL) & (Y < enc.OUT_Y - enc.WALL)
        index: dict[tuple[str, int, int], int] = {}
        for i, j, k in zip(*np.nonzero(design)):
            if zc[k] > B - enc.LID_RIB_H:
                f = "lid"
            elif interior[i, j]:
                f = "floor"
                assert zc[k] < enc.FLOOR + enc.FLOOR_RIB_H, "design voxel outside the zones"
            else:
                f = "wall"
            key = (f, i, j)
            if key not in index:
                index[key] = len(fields)
                fields.append(f)
                cols.append((i, j))
            var[i, j, k] = index[key]
    return Voxels(x, y, z, solid, var, fields, np.asarray(cols, np.int64).reshape(-1, 2))


# ================================================================= finite elements
CORNERS = np.array([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)])


class FE:
    """Linear elastic voxel model; element stiffness scales with a per-element modulus."""

    def __init__(self, vox: Voxels):
        self.vox = vox
        nx, ny, nz = vox.solid.shape
        active = vox.solid | (vox.var >= 0)
        ijk = np.argwhere(active)
        self.ijk = ijk
        self.nel = len(ijk)
        self.is_design = vox.var[tuple(ijk.T)] >= 0
        self.evar = vox.var[tuple(ijk.T)]
        # nodes
        corner = ijk[:, None, :] + CORNERS[None, :, :]
        gid = (corner[..., 0] * (ny + 1) + corner[..., 1]) * (nz + 1) + corner[..., 2]
        used, enode = np.unique(gid, return_inverse=True)
        enode = enode.reshape(self.nel, 8)
        self.nnode = len(used)
        k = used % (nz + 1)
        j = (used // (nz + 1)) % (ny + 1)
        i = used // ((nz + 1) * (ny + 1))
        self.nijk = np.column_stack([i, j, k])
        self.xyz = np.column_stack([vox.x[i], vox.y[j], vox.z[k]])
        self.ndof = 3 * self.nnode
        self.edof = (3 * enode[:, :, None] + np.arange(3)).reshape(self.nel, 24)
        # element types by size
        dims = np.column_stack([
            np.diff(vox.x)[ijk[:, 0]], np.diff(vox.y)[ijk[:, 1]], np.diff(vox.z)[ijk[:, 2]]
        ])
        self.vol = dims.prod(1)
        udims, self.etype = np.unique(np.round(dims, 6), axis=0, return_inverse=True)
        self.etype = self.etype.ravel()
        self.KE = np.stack([hex_ke(*d) for d in udims]) * E_PETG
        # sparsity: upper triangle, one entry per (element, local i, local j) with gi <= gj
        r = np.repeat(self.edof, 24, axis=1)
        c = np.tile(self.edof, (1, 24))
        keep = r <= c
        self.ent_e = np.nonzero(keep)[0].astype(np.int32)
        loc = np.nonzero(keep)[1]
        self.ent_val = self.KE[self.etype[self.ent_e], loc // 24, loc % 24]
        key = r[keep].astype(np.int64) * self.ndof + c[keep]
        del r, c, keep, loc
        ukey, self.ent_pos = np.unique(key, return_inverse=True)
        del key
        rows = ukey // self.ndof
        self.cols = (ukey % self.ndof).astype(np.int32)
        self.indptr = np.searchsorted(rows, np.arange(self.ndof + 1)).astype(np.int32)
        self.diag = self.indptr[:-1]  # first entry of every upper-triangle row is the diagonal
        self.nnz = len(ukey)
        self.by_type = [np.nonzero(self.etype == t)[0] for t in range(len(udims))]

    def matrix(self, scale: np.ndarray, fixed: np.ndarray) -> sp.csr_matrix:
        data = np.bincount(self.ent_pos, weights=scale[self.ent_e] * self.ent_val, minlength=self.nnz)
        data[self.diag[fixed]] += 1e6 * data[self.diag].max()   # penalty supports
        return sp.csr_matrix((data, self.cols, self.indptr), shape=(self.ndof, self.ndof))

    def energy(self, u: np.ndarray, elems: np.ndarray | None = None) -> np.ndarray:
        """u_e^T K_e u_e per element (unit modulus scale), for every column of u."""
        nrhs = u.shape[1]
        out = np.zeros((self.nel, nrhs))
        for t, idx in enumerate(self.by_type):
            if elems is not None:
                idx = idx[elems[idx]]
            if len(idx) == 0:
                continue
            ue = u[self.edof[idx]]                       # (n, 24, nrhs)
            out[idx] = np.einsum("nir,ij,njr->nr", ue, self.KE[t], ue)
        return out

    # ---------------------------------------------------------------- supports and loads
    def nodes_at(self, mask) -> np.ndarray:
        return np.nonzero(mask)[0]

    def tributary(self, nodes: np.ndarray, normal: int) -> np.ndarray:
        """Area around each node on a face normal to `normal` (grid spacing)."""
        lines = (self.vox.x, self.vox.y, self.vox.z)
        area = np.ones(len(nodes))
        for d in range(3):
            if d == normal:
                continue
            g = lines[d]
            idx = self.nijk[nodes, d]
            left = np.where(idx > 0, g[np.maximum(idx, 1)] - g[np.maximum(idx - 1, 0)], 0)
            right = np.where(idx < len(g) - 1, g[np.minimum(idx + 1, len(g) - 1)] - g[idx], 0)
            area *= (left + right) / 2
        return area

    def force(self, nodes: np.ndarray, total: tuple[float, float, float], normal: int) -> np.ndarray:
        assert len(nodes), "load applied to no nodes"
        w = self.tributary(nodes, normal)
        w = w / w.sum()
        f = np.zeros(self.ndof)
        for d in range(3):
            np.add.at(f, 3 * nodes + d, total[d] * w)
        return f


def feet(fe: FE) -> list[np.ndarray]:
    X, Y, Z = fe.xyz.T
    return [
        fe.nodes_at((Z < 1e-6) & (np.hypot(X - cx, Y - cy) <= FOOT_R))
        for cx, cy in enc.tower_centers()
    ]


def loads(fe: FE) -> tuple[dict[str, np.ndarray], np.ndarray]:
    """Supports per support set (fixed DOFs) and the force matrix (ndof x load cases)."""
    X, Y, Z = fe.xyz.T
    tol = 1e-6
    B = enc.BASE_H
    top = Z > B + enc.LID_T - tol
    W, IX, IY = enc.WALL, enc.INNER_X, enc.INNER_Y
    fl, fr, bl, br = feet(fe)                  # tower_centers(): (x0,y0) (x1,y0) (x0,y1) (x1,y1)
    dofs = lambda n: (3 * n[:, None] + np.arange(3)).ravel()  # noqa: E731
    support = {
        "feet": np.concatenate([dofs(n) for n in (fl, fr, bl, br)]),
        "cantilever": np.concatenate([dofs(fl), dofs(bl)]),
    }

    def pad(cx, cy):
        return fe.nodes_at(top & (np.hypot(X - cx, Y - cy) <= 10.0))

    def standoff_tops(board, height, od, which):
        z = enc.FLOOR + height
        holes = enc.board_holes(board)
        sel = np.zeros(fe.nnode, bool)
        for n in which:
            hx, hy, _ = enc.interior(*holes[n], 0)
            sel |= (np.abs(Z - z) < tol) & (np.hypot(X - hx, Y - hy) <= od / 2) \
                & (X > W) & (X < enc.OUT_X - W) & (Y > W) & (Y < enc.OUT_Y - W)
        return fe.nodes_at(sel)

    walls = (Z > enc.FLOOR) & (Z < B)
    cases = {
        "lid_center": (pad(W + IX / 2, W + IY / 2), (0, 0, -50), 2),
        "lid_left": (pad(W + IX / 4, W + IY / 2), (0, 0, -50), 2),
        "lid_right": (pad(W + 3 * IX / 4, W + IY / 2), (0, 0, -50), 2),
        "lid_pressure": (fe.nodes_at(top), (0, 0, -100), 2),
        "relay_screwdriver": (standoff_tops(enc.RELAY, enc.RELAY_STANDOFF_H, enc.RELAY_STANDOFF_OD, (0, 2)), (0, 0, -40), 2),
        "plug_dut": (standoff_tops(enc.CARRIER, enc.CARRIER_STANDOFF_H, enc.CARRIER_STANDOFF_OD, (0, 1, 2, 3)), (0, 30, 0), 2),
        "wall_left": (fe.nodes_at(walls & (np.abs(X) < tol)), (30, 0, 0), 0),
        "wall_right": (fe.nodes_at(walls & (np.abs(X - enc.OUT_X) < tol)), (-30, 0, 0), 0),
        "wall_front": (fe.nodes_at(walls & (np.abs(Y) < tol)), (0, 30, 0), 1),
        "wall_back": (fe.nodes_at(walls & (np.abs(Y - enc.OUT_Y) < tol)), (0, -30, 0), 1),
    }
    F = np.zeros((fe.ndof, len(LOAD_CASES)))
    for n, lc in enumerate(LOAD_CASES):
        if lc.name == "twist":
            F[:, n] = fe.force(fr, (0, 0, 10), 2) + fe.force(br, (0, 0, -10), 2)
        else:
            nodes, total, normal = cases[lc.name]
            F[:, n] = fe.force(nodes, total, normal)
    return support, F


class Solver:
    """K u = F for every support set; one factorisation per set serves all its load cases.
    MKL PARDISO (pypardiso) if installed, else SciPy's SuperLU (much slower, coarse meshes only)."""

    def __init__(self, fe: FE):
        self.fe = fe
        self.support, self.F = loads(fe)
        self.sets = sorted(self.support)
        self.cols = {s: [n for n, lc in enumerate(LOAD_CASES) if lc.support == s] for s in self.sets}
        try:
            import pypardiso
        except ImportError:
            self.pardiso = None
        else:
            self.pardiso = pypardiso.PyPardisoSolver(mtype=2)   # symmetric positive definite

    def solve(self, scale: np.ndarray) -> np.ndarray:
        U = np.zeros_like(self.F)
        for s in self.sets:
            K = self.fe.matrix(scale, self.support[s])        # upper triangle
            cols = self.cols[s]
            if self.pardiso is not None:
                self.pardiso.factorize(K)
                u = self.pardiso.solve(K, self.F[:, cols])
                self.pardiso.free_memory()
            else:
                import scipy.sparse.linalg as spla

                full = (K + sp.triu(K, 1).T).tocsc()
                u = spla.splu(full, permc_spec="MMD_AT_PLUS_A").solve(self.F[:, cols])
            U[:, cols] = np.asarray(u).reshape(-1, len(cols))
        return U


# ================================================================= optimisation
def density_filter(fe: FE) -> sp.csr_matrix:
    """Column-to-column filter within each field (floor, wall, lid), weights by distance."""
    vox = fe.vox
    xc, yc = (vox.x[1:] + vox.x[:-1]) / 2, (vox.y[1:] + vox.y[:-1]) / 2
    pts = np.column_stack([xc[vox.col[:, 0]], yc[vox.col[:, 1]]])
    area = np.diff(vox.x)[vox.col[:, 0]] * np.diff(vox.y)[vox.col[:, 1]]
    fields = np.asarray(vox.field)
    rows, cols, vals = [], [], []
    for f in np.unique(fields):
        idx = np.nonzero(fields == f)[0]
        tree = cKDTree(pts[idx])
        D = tree.sparse_distance_matrix(tree, R_FILTER, output_type="coo_matrix")
        rows.append(idx[D.row])
        cols.append(idx[D.col])
        vals.append((R_FILTER - D.data) * area[idx[D.col]])
        rows.append(idx)          # the diagonal (distance 0 is not stored)
        cols.append(idx)
        vals.append(R_FILTER * area[idx])
    H = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))))
    return sp.diags(1 / np.asarray(H.sum(1)).ravel()) @ H


def project(xt, beta):
    a, b = np.tanh(beta * ETA), np.tanh(beta * (1 - ETA))
    xp = (a + np.tanh(beta * (xt - ETA))) / (a + b)
    dxp = beta * (1 - np.tanh(beta * (xt - ETA)) ** 2) / (a + b)
    return xp, dxp


@dataclass
class Result:
    x: np.ndarray           # projected column densities
    ratios: np.ndarray      # compliance / old compliance per load case
    volfrac: float          # rib material / all rib zones
    history: list


def mma(x, xmin, xmax, xold1, xold2, low, upp, it, df0, fval, dfdx, move):
    """One step of Svanberg's MMA for: min f0 + z + sum(c y + y^2/2) s.t. f_i - y_i <= 0
    (a0 = 1, a_i = 0, c_i = 1000, d_i = 1). Returns the new x and asymptotes."""
    m, n = dfdx.shape
    span = xmax - xmin
    if it <= 2:
        low, upp = x - 0.5 * span, x + 0.5 * span
    else:
        sign = (x - xold1) * (xold1 - xold2)
        f = np.where(sign > 0, 1.2, np.where(sign < 0, 0.7, 1.0))
        low = np.clip(x - f * (xold1 - low), x - 10 * span, x - 0.01 * span)
        upp = np.clip(x + f * (upp - xold1), x + 0.01 * span, x + 10 * span)
    alfa = np.maximum.reduce([low + 0.1 * (x - low), x - move * span, xmin])
    beta = np.minimum.reduce([upp - 0.1 * (upp - x), x + move * span, xmax])
    ux2, xl2 = (upp - x) ** 2, (x - low) ** 2
    inv = 1e-5 / np.maximum(span, 1e-5)
    p0 = (np.maximum(df0, 0) + 0.001 * np.abs(df0) + inv) * ux2
    q0 = (np.maximum(-df0, 0) + 0.001 * np.abs(df0) + inv) * xl2
    P = (np.maximum(dfdx, 0) + 0.001 * np.abs(dfdx) + inv) * ux2
    Q = (np.maximum(-dfdx, 0) + 0.001 * np.abs(dfdx) + inv) * xl2
    b = P @ (1 / (upp - x)) + Q @ (1 / (x - low)) - fval
    c, d = np.full(m, 1000.0), np.ones(m)
    return _subsolv(m, n, low, upp, alfa, beta, p0, q0, P, Q, b, c, d), low, upp


def _subsolv(m, n, low, upp, alfa, beta, p0, q0, P, Q, b, c, d):
    """Primal-dual interior point solution of the MMA subproblem (Svanberg's subsolv)."""
    a0, a = 1.0, np.zeros(m)
    een, eem = np.ones(n), np.ones(m)
    epsi = 1.0
    x = 0.5 * (alfa + beta)
    y, z, lam = eem.copy(), 1.0, eem.copy()
    xsi = np.maximum(een / (x - alfa), een)
    eta = np.maximum(een / (beta - x), een)
    mu = np.maximum(eem, 0.5 * c)
    zet, s = 1.0, eem.copy()

    def residual(x, y, z, lam, xsi, eta, mu, zet, s, epsi):
        ux1, xl1 = upp - x, x - low
        plam, qlam = p0 + P.T @ lam, q0 + Q.T @ lam
        gvec = P @ (1 / ux1) + Q @ (1 / xl1)
        return np.concatenate([
            plam / ux1 ** 2 - qlam / xl1 ** 2 - xsi + eta, c + d * y - mu - lam, [a0 - zet - a @ lam],
            gvec - a * z - y + s - b, xsi * (x - alfa) - epsi, eta * (beta - x) - epsi,
            mu * y - epsi, [zet * z - epsi], lam * s - epsi,
        ])

    while epsi > 1e-7:
        res = residual(x, y, z, lam, xsi, eta, mu, zet, s, epsi)
        norm, rmax = np.linalg.norm(res), np.abs(res).max()
        it = 0
        while rmax > 0.9 * epsi and it < 200:
            it += 1
            ux1, xl1 = upp - x, x - low
            plam, qlam = p0 + P.T @ lam, q0 + Q.T @ lam
            gvec = P @ (1 / ux1) + Q @ (1 / xl1)
            GG = P / ux1 ** 2 - Q / xl1 ** 2
            delx = plam / ux1 ** 2 - qlam / xl1 ** 2 - epsi / (x - alfa) + epsi / (beta - x)
            dely = c + d * y - lam - epsi / y
            delz = a0 - a @ lam - epsi / z
            dellam = gvec - a * z - y - b + epsi / lam
            diagx = 2 * (plam / ux1 ** 3 + qlam / xl1 ** 3) + xsi / (x - alfa) + eta / (beta - x)
            diagy = d + mu / y
            blam = dellam + dely / diagy - GG @ (delx / diagx)
            Alam = np.diag(s / lam + 1 / diagy) + (GG / diagx) @ GG.T
            AA = np.block([[Alam, a[:, None]], [a[None, :], np.array([[-zet / z]])]])
            sol = np.linalg.solve(AA, np.r_[blam, delz])
            dlam, dz = sol[:m], sol[m]
            dx = -delx / diagx - (GG.T @ dlam) / diagx
            dy = -dely / diagy + dlam / diagy
            dxsi = -xsi + epsi / (x - alfa) - xsi * dx / (x - alfa)
            deta = -eta + epsi / (beta - x) + eta * dx / (beta - x)
            dmu = -mu + epsi / y - mu * dy / y
            dzet = -zet + epsi / z - zet * dz / z
            ds = -s + epsi / lam - s * dlam / lam
            xx = np.r_[y, z, lam, xsi, eta, mu, zet, s]
            dxx = np.r_[dy, dz, dlam, dxsi, deta, dmu, dzet, ds]
            stm = max(np.max(-1.01 * dxx / xx), np.max(-1.01 * dx / (x - alfa)),
                      np.max(1.01 * dx / (beta - x)), 1.0)
            step = 1.0 / stm
            old = (x, y, z, lam, xsi, eta, mu, zet, s)
            for _ in range(50):
                x, y, z, lam, xsi, eta, mu, zet, s = (
                    o + step * dd for o, dd in zip(old, (dx, dy, dz, dlam, dxsi, deta, dmu, dzet, ds))
                )
                res = residual(x, y, z, lam, xsi, eta, mu, zet, s, epsi)
                if np.linalg.norm(res) <= norm:
                    break
                step /= 2
            norm, rmax = np.linalg.norm(res), np.abs(res).max()
        epsi *= 0.1
    return x


def optimise(fe: FE, c_ref: np.ndarray, log=print) -> Result:
    """Least rib volume such that every compliance ratio stays below R_MAX."""
    vox = fe.vox
    nvar = len(vox.field)
    solver = Solver(fe)
    H = density_filter(fe)
    colvol = np.bincount(fe.evar[fe.is_design], weights=fe.vol[fe.is_design], minlength=nvar)
    vmax = colvol.sum()
    design = np.nonzero(fe.is_design)[0]
    dv = fe.evar[design]
    x = np.full(nvar, 0.7)
    xmin, xmax = np.zeros(nvar), np.ones(nvar)
    history = []
    it = 0
    for beta, n_iter in BETAS:
        xold1 = xold2 = x.copy()
        low = upp = None
        for k in range(1, n_iter + 1):
            it += 1
            t0 = time.time()
            xp, dxp = project(H @ x, beta)
            scale = np.ones(fe.nel)
            scale[design] = E_MIN + (1 - E_MIN) * xp[dv] ** PENAL
            U = solver.solve(scale)
            ce = fe.energy(U, fe.is_design)[design]           # (n_design, n_lc)
            r = (solver.F * U).sum(0) / c_ref
            # d ratio_k / d x: through SIMP, the column sum, the projection and the filter
            ds_dxp = PENAL * (1 - E_MIN) * xp[dv] ** (PENAL - 1)
            dr = np.stack([
                H.T @ (np.bincount(dv, weights=-ce[:, n] * ds_dxp, minlength=nvar) * dxp) / c_ref[n]
                for n in range(len(LOAD_CASES))
            ])
            vf = colvol @ xp / vmax
            dvf = H.T @ (colvol * dxp) / vmax
            lim = LIMITS[:, None] * R_MAX
            xnew, low, upp = mma(x, xmin, xmax, xold1, xold2, low, upp, k, 10 * dvf,
                                 r / lim[:, 0] - 1, dr / lim, MOVE)
            xold2, xold1 = xold1, x
            change = np.abs(xnew - x).max()
            x = xnew
            grey = 4 * (xp * (1 - xp)).mean()
            history.append(dict(it=it, beta=beta, volfrac=vf, ratios=r.tolist(), change=change, grey=grey))
            w = np.argmax(r / LIMITS)
            log(f"{it:3d} beta {beta:2d}  rib volume {vf:5.3f}  worst {LOAD_CASES[w].name:17s} "
                f"{r[w] / LIMITS[w]:5.3f} of limit  change {change:5.3f}  grey {grey:4.2f}  {time.time() - t0:4.1f}s")
    xp = project(H @ x, BETAS[-1][0])[0]
    return Result(xp, r, colvol @ xp / vmax, history)


# ================================================================= layout from the result
def field_layer(vox: Voxels, values: np.ndarray, field: str, z: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """2D density on the column grid at height z: design columns of `field`, 1 where the
    model is solid at z (walls, standoffs, lip), so ribs reach what they join."""
    zc = (vox.z[1:] + vox.z[:-1]) / 2
    k = int(np.argmin(np.abs(zc - z)))
    grid = vox.solid[:, :, k].astype(float)
    sel = np.asarray(vox.field) == field
    i, j = vox.col[sel].T
    grid[i, j] = values[sel]
    xc, yc = (vox.x[1:] + vox.x[:-1]) / 2, (vox.y[1:] + vox.y[:-1]) / 2
    return xc, yc, grid


def contour(xc, yc, grid) -> CrossSection:
    import contourpy

    padded = np.pad(grid, 1)   # closed contours at the border
    dx, dy = np.diff(xc).mean(), np.diff(yc).mean()
    gx = np.r_[xc[0] - dx, xc, xc[-1] + dx]
    gy = np.r_[yc[0] - dy, yc, yc[-1] + dy]
    gen = contourpy.contour_generator(gx, gy, padded.T, fill_type=contourpy.FillType.OuterOffset)
    polys, offsets = gen.filled(CUT_LEVEL, 2.0)
    rings = []
    for pts, off in zip(polys, offsets):
        for a, b in zip(off[:-1], off[1:]):
            if b - a >= 3:
                rings.append(pts[a:b])
    return CrossSection.even_odd(rings)


def clean(cs: CrossSection) -> CrossSection:
    """Close gaps and drop slivers narrower than MIN_RIB_W; round the corners."""
    r = MIN_RIB_W / 2
    cs = cs.offset(r, JoinType.Round, quality=24).offset(-r, JoinType.Round, quality=24)
    cs = cs.offset(-r, JoinType.Round, quality=24).offset(r, JoinType.Round, quality=24)
    return cs.simplify(0.02)


def wall_pilasters(vox: Voxels, values: np.ndarray) -> CrossSection:
    """Wall band columns above CUT_LEVEL as pilasters across the whole band depth. Along each wall:
    gaps shorter than MIN_RIB_W are closed, pilasters shorter than 2 * MIN_RIB_W dropped."""
    s, w = enc.WALL_SKIN, enc.WALL
    sides = {
        "left": (lambda a, b: enc.rect(s, a, w, b)),
        "right": (lambda a, b: enc.rect(enc.OUT_X - w, a, enc.OUT_X - s, b)),
        "front": (lambda a, b: enc.rect(a, s, b, w)),
        "back": (lambda a, b: enc.rect(a, enc.OUT_Y - w, b, enc.OUT_Y - s)),
    }
    spans: dict[str, list[tuple[float, float, bool]]] = {k: [] for k in sides}
    for n in np.nonzero(np.asarray(vox.field) == "wall")[0]:
        i, j = vox.col[n]
        xm, ym = (vox.x[i] + vox.x[i + 1]) / 2, (vox.y[j] + vox.y[j + 1]) / 2
        if xm < w or xm > enc.OUT_X - w:
            side, a, b = ("left" if xm < w else "right"), vox.y[j], vox.y[j + 1]
        else:
            side, a, b = ("front" if ym < w else "back"), vox.x[i], vox.x[i + 1]
        spans[side].append((a, b, values[n] > CUT_LEVEL))
    rects = []
    for side, cells in spans.items():
        runs: list[list[float]] = []
        for a, b, on in sorted(cells):
            if not on:
                continue
            if runs and a - runs[-1][1] < MIN_RIB_W:
                runs[-1][1] = max(runs[-1][1], b)
            else:
                runs.append([a, b])
        rects += [sides[side](a - 0.01, b + 0.01) for a, b in runs if b - a >= 2 * MIN_RIB_W]
    if not rects:
        return CrossSection()
    return CrossSection.batch_boolean(rects, enc.OpType.Add) ^ enc.wall_band_zone()


def layout_from(vox: Voxels, values: np.ndarray) -> enc.Layout:
    floor = clean(contour(*field_layer(vox, values, "floor", enc.FLOOR + enc.FLOOR_RIB_H / 2)))
    lid = clean(contour(*field_layer(vox, values, "lid", enc.BASE_H - enc.LID_RIB_H / 2)))
    return enc.Layout(floor=floor ^ enc.floor_rib_zone(), wall=wall_pilasters(vox, values),
                      lid=lid ^ enc.lid_rib_zone())


def save_layout(layout: enc.Layout, info: dict, path: Path = enc.RIBS_JSON) -> None:
    def polys(cs):
        return [np.round(np.asarray(p), 3).tolist() for p in cs.to_polygons()]

    data = dict(
        info=info,
        geometry_key=enc.geometry_key(),
        floor=polys(layout.floor),
        wall=polys(layout.wall),
        lid=polys(layout.lid),
    )
    path.write_text(json.dumps(data, separators=(",", ":")) + "\n")
    print(f"{path}: {sum(len(v) for k, v in data.items() if k in ('floor', 'wall', 'lid'))} polygons")


# ================================================================= analysis
def analyse(base: Manifold, lid: Manifold, label: str, h_xy: float = H_XY) -> dict:
    """Static analysis of a built design: compliance and largest displacement per case."""
    t0 = time.time()
    vox = voxelize(base, lid, h_xy=h_xy)
    fe = FE(vox)
    solver = Solver(fe)
    U = solver.solve(np.ones(fe.nel))
    comp = (solver.F * U).sum(0)
    umax = np.linalg.norm(U.reshape(fe.nnode, 3, -1), axis=1).max(0)
    mass = (base.volume() + lid.volume()) / 1000 * DENSITY
    print(f"{label}: {fe.nel} elements, {fe.ndof} DOF, {time.time() - t0:.0f} s")
    return dict(compliance=comp, umax=umax, mass=mass,
                base_cm3=base.volume() / 1000, lid_cm3=lid.volume() / 1000)


def baseline(h_xy: float = H_XY) -> dict:
    with constants(**BASELINE):
        return analyse(enc.build_base(None), enc.build_lid(None), "old enclosure (solid 2.4 mm)", h_xy)


def report(old: dict, new: dict) -> str:
    lines = [
        "| Load case | What | Old: max. displacement | New | Stiffness new/old | Required |",
        "|---|---|---|---|---|---|",
    ]
    for n, lc in enumerate(LOAD_CASES):
        lines.append(
            f"| `{lc.name}` | {lc.what} | {old['umax'][n] * 1000:.0f} µm | {new['umax'][n] * 1000:.0f} µm "
            f"| {old['compliance'][n] / new['compliance'][n]:.2f} | ≥ {1 / lc.limit:.2f} |"
        )
    lines.append(
        f"\nPlastic: base {old['base_cm3']:.1f} -> {new['base_cm3']:.1f} cm3, lid {old['lid_cm3']:.1f} -> "
        f"{new['lid_cm3']:.1f} cm3, total {old['mass']:.0f} -> {new['mass']:.0f} g of PETG "
        f"({100 * (new['mass'] / old['mass'] - 1):+.0f} %)"
    )
    return "\n".join(lines)


# ================================================================= picture
def plot(vox: Voxels, values: np.ndarray, layout: enc.Layout, history: list, path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(2, 2, figsize=(13, 9))
    for ax, field, z, cs, title in (
        (axes[0, 0], "floor", enc.FLOOR + enc.FLOOR_RIB_H / 2, layout.floor, "Floor ribs (base, from above)"),
        (axes[0, 1], "lid", enc.BASE_H - enc.LID_RIB_H / 2, layout.lid, "Lid ribs (lid, from above)"),
    ):
        xc, yc, grid = field_layer(vox, values, field, z)
        ax.pcolormesh(vox.x, vox.y, grid.T, cmap="Greys", vmin=0, vmax=1.4, shading="flat")
        for p in cs.to_polygons():
            p = np.vstack([p, p[:1]])
            ax.plot(p[:, 0], p[:, 1], color="#c0392b", lw=0.8)
        ax.set_title(title)
        ax.set_aspect("equal")
        ax.set_xlabel("X, mm")
        ax.set_ylabel("Y, mm")
    ax = axes[1, 0]
    ax.pcolormesh(vox.x, vox.y, np.zeros((len(vox.x) - 1, len(vox.y) - 1)).T, cmap="Greys", vmin=0, vmax=1)
    for p in enc.wall_band_zone().to_polygons():
        p = np.vstack([p, p[:1]])
        ax.plot(p[:, 0], p[:, 1], color="0.6", lw=0.5)
    for p in layout.wall.to_polygons():
        p = np.vstack([p, p[:1]])
        ax.fill(p[:, 0], p[:, 1], color="#c0392b")
    ax.set_title("Wall pilasters (red), full height of the wall")
    ax.set_aspect("equal")
    ax = axes[1, 1]
    its = [h["it"] for h in history]
    R = np.array([h["ratios"] for h in history]) / LIMITS
    for n, lc in enumerate(LOAD_CASES):
        ax.plot(its, R[:, n], lw=0.8, label=lc.name)
    ax.plot(its, [h["volfrac"] for h in history], color="k", lw=1.6, label="rib volume / max")
    ax.axhline(1.0, color="k", lw=0.8, ls="--")
    ax.set_ylim(0, 1.6)
    ax.set_xlabel("iteration")
    ax.set_ylabel("compliance / allowed")
    ax.legend(fontsize=7, ncol=2)
    ax.set_title("Convergence")
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    print(f"{path}")


# ================================================================= main
def run(c_ref: np.ndarray, raw: Path | None = None, write: bool = True) -> tuple[enc.Layout, Result, Voxels]:
    """Optimise and write the layout. With `raw`, the densities are saved there, or, if the
    file exists, loaded from it instead of optimising (to redo only the interpretation)."""
    t0 = time.time()
    vox = voxelize(enc.build_base(None), enc.build_lid(None), enc.build_base(enc.FULL),
                   enc.build_lid(enc.FULL), h_xy=H_XY_OPT)
    fe = FE(vox)
    print(f"model: {vox.solid.shape} voxels, {fe.nel} elements ({fe.is_design.sum()} design), "
          f"{len(vox.field)} design columns, {fe.ndof} DOF, setup {time.time() - t0:.0f} s")
    if raw is not None and raw.exists():
        d = np.load(raw, allow_pickle=True)
        res = Result(d["x"], d["ratios"], float(d["volfrac"]), list(d["history"]))
    else:
        res = optimise(fe, c_ref)
        if raw is not None:
            np.savez(raw, x=res.x, ratios=res.ratios, volfrac=res.volfrac,
                     history=np.array(res.history, dtype=object))
    layout = layout_from(vox, res.x)
    if write:
        info = dict(
            rib_volume_fraction=round(float(res.volfrac), 3),
            compliance_ratios={lc.name: round(float(r), 3) for lc, r in zip(LOAD_CASES, res.ratios)},
        )
        save_layout(layout, info)
        plot(vox, res.x, layout, res.history, DRAWINGS / "topopt.png")
    return layout, res, vox


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--verify", action="store_true", help="compare the built parts with the old enclosure")
    ap.add_argument("--raw", type=Path, help="save the densities here; reuse them if the file exists")
    args = ap.parse_args()

    if not args.verify:
        run(baseline(H_XY_OPT)["compliance"], args.raw)
    old = baseline(H_XY)
    layout = enc.load_layout()
    new = analyse(enc.build_base(layout), enc.build_lid(layout), "new enclosure (ribs.json)", H_XY)
    print(report(old, new))


if __name__ == "__main__":
    main()
