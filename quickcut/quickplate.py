"""quickcut.quickplate -- lay parts out on stock, then cut them through quickcut.gcode.

A PART FILE holds one shape: a GeoJSON Feature (or bare geometry) whose geometry is a Polygon (holes allowed) or a
MultiPolygon, in mm. Optional properties:
    "name"  label for the part (defaults to the file stem)
    "etch"  list of polylines [[x, y], ...] to score on the part (they move and rotate with it)
    "validate"  false: a one-off part (a jig, a test coupon) that needs no assembly check
Write them with save_part(); any script can hand its shapely geometry over this way.

Assembly validation gate: if a file named .quickplate_validated.json sits in a part file's folder or any folder above
it (scads writes one with marbles/validate/run.py), plate() looks up each part file's SHA-256 there. A part with no
PASSING assembly report is listed in one warning line; require_validated=True (--require-validated) refuses to plate
it instead. Parts with "validate": false, and parts with no registry above them, are not checked.

plate() takes the stock size and a list of part files (duplicates allowed: list a file twice to cut it twice),
nests them, and writes one G-code file per plate through gcode.write() (frame, park, line / name length, validation):
  * every part is tried at every ROT_STEP rotation and every GRID-mm position (inside other parts' holes too) and goes
    where the plate's bounding box, measured from the stock's (0, 0) corner, grows least (then lowest, then leftmost).
    The free positions come from one FFT correlation per rotation of the part's cell mask with the plate's keep-out
    (placed parts grown by GAP, on a GRID-mm lattice); the pick is then checked on the exact geometry, so parts keep at
    least GAP between cut edges (exactly GAP is fine) and stay inside the stock.
  * a part goes on the first plate it fits on; one that fits on none starts a new plate.
  * TRIES layouts are built: biggest part first, then a local search over the part order (swap two parts or move one,
    keep it if no worse; the shared order prefix is not re-placed). Best = fewest plates, then the least on the last
    plate, then the smallest total bounding box. On the spiral rib jig (8 ribs + comb, 62 % of a 300 x 290 sheet) this
    finds one plate where the old one-order-at-a-time greedy on a 3 mm grid needed two.
Kerf: parts grow kerf/2 and holes shrink kerf/2 (the material's fit block), as every script here does.

    import sys; sys.path.insert(0, "<cnc_vibes>/quickcut")
    import quickplate
    quickplate.save_part("parts/ring.json", ring_polygon, name="top ring")
    quickplate.plate(["parts/ring.json", "parts/floor.json", "parts/floor.json"], stock=(300, 300),
                     material="ply3", out_dir="gcode", stem="cone_stage")

    python3 quickcut/quickplate.py --stock 300x300 --material ply3 --stem cone_stage --out gcode a.json b.json b.json
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, MultiPolygon, Polygon, mapping, shape
from shapely.ops import unary_union

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gcode  # noqa: E402

GAP = 1.0              # mm between neighbouring parts' cut edges (1 mm is plenty in ply3)
GRID = 1.0             # mm position step (the lattice the candidate positions are scored on)
ROT_STEP = 10          # deg rotation step
TRIES = 60             # layouts built (biggest first, then a local search over the part order)
MANY_ETCHES = 800      # past this, etch strokes skip gcode.order()'s or-opt (cubic: ~750 strokes already take minutes)
MAX_FEED = 3000        # mm/min XY cap (gcode_validate's max_feed); a faster etch recipe runs here at power scaled by
                       # time per mm (as bend_jig.py: ply3's 100 % F5000 -> 60 % F3000)


# ---------------------------------------------------------------- part files
@dataclass
class Part:
    name: str
    geom: Polygon | MultiPolygon
    etch: list = field(default_factory=list)          # list of LineStrings, same frame as geom
    src: str = ""


def save_part(path, geom, name: str | None = None, etch=(), validate: bool = True) -> Path:
    """write one shape (shapely Polygon / MultiPolygon, mm) as a part file; etch = polylines [[x, y], ...];
    validate=False marks a one-off part (jig, coupon) that the assembly gate skips"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    props = {"name": name or path.stem}
    if not validate:
        props["validate"] = False
    if etch:
        props["etch"] = [[list(map(float, p)) for p in (e.coords if hasattr(e, "coords") else e)] for e in etch]
    path.write_text(json.dumps({"type": "Feature", "properties": props, "geometry": mapping(geom)}))
    return path


def load_part(path) -> Part:
    d = json.loads(Path(path).read_text())
    geom = shape(d["geometry"] if d.get("type") == "Feature" else d)
    if not isinstance(geom, (Polygon, MultiPolygon)) or geom.is_empty:
        raise ValueError(f"{path}: a part file must hold one Polygon or MultiPolygon")
    props = d.get("properties", {}) if d.get("type") == "Feature" else {}
    etch = [LineString(e) for e in props.get("etch", []) if len(e) > 1]
    return Part(props.get("name", Path(path).stem), geom, etch, str(path))


# ---------------------------------------------------------------- assembly validation gate
VALIDATION_FILE = ".quickplate_validated.json"


def validation_status(files):
    """{file: (status, detail)} with status pass / fail / unvalidated (a registry exists above the file but has no
    record of this exact content) / skip (no registry above it, or the part says "validate": false)"""
    import hashlib
    out, regs = {}, {}
    for f in dict.fromkeys(map(str, files)):
        p = Path(f).resolve()
        d = json.loads(p.read_text())
        if d.get("type") == "Feature" and d.get("properties", {}).get("validate") is False:
            out[f] = ("skip", "one-off part")
            continue
        reg = next((q / VALIDATION_FILE for q in p.parents if (q / VALIDATION_FILE).exists()), None)
        if reg is None:
            out[f] = ("skip", "no registry")
            continue
        if reg not in regs:
            regs[reg] = json.loads(reg.read_text())
        e = regs[reg].get(hashlib.sha256(p.read_bytes()).hexdigest())
        if not e:
            out[f] = ("unvalidated", "no assembly report for this version of the file")
            continue
        passed = [a for a, v in e["assemblies"].items() if v["status"] == "PASS"]
        out[f] = ("pass", ", ".join(passed)) if passed else \
            ("fail", "; ".join(f"{a}: {v['report']}" for a, v in e["assemblies"].items()))
    return out


def check_validated(files, require=False, verbose=True):
    """warn (or, with require, raise) when part files lack a passing assembly report; returns the status map"""
    st = validation_status(files)
    bad = {f: s for f, s in st.items() if s[0] in ("fail", "unvalidated")}
    if bad:
        names = ", ".join(f"{Path(f).stem} ({s[0]})" for f, s in list(bad.items())[:6]) + (" ..." if len(bad) > 6 else "")
        msg = f"{len(bad)} part file(s) without a passing assembly check: {names}"
        if require:
            raise SystemExit(f"quickplate: refusing to plate. {msg}. Run the assembly check (scads: marbles/validate/run.py) "
                             "or mark one-off parts with save_part(..., validate=False).")
        if verbose:
            print(f"  warning: {msg} (marbles/validate/run.py; --require-validated refuses)")
    return st


# ---------------------------------------------------------------- nesting
@dataclass
class Placed:
    part: Part
    angle: float
    dx: float
    dy: float

    def geom(self):
        return affinity.translate(affinity.rotate(self.part.geom, self.angle, origin=(0, 0)), self.dx, self.dy)

    def etch(self):
        return [affinity.translate(affinity.rotate(e, self.angle, origin=(0, 0)), self.dx, self.dy) for e in self.part.etch]


def _fft_len(n):
    """smallest n' >= n with only factors 2, 3, 5 (fast FFT sizes)"""
    while True:
        m = n
        for f in (2, 3, 5):
            while m % f == 0:
                m //= f
        if m == 1:
            return n
        n += 1


def _raster(g, nx, ny, cell, x0=0.0, y0=0.0):
    """bool (ny, nx) array: which cell centres of the `cell`-mm lattice starting at (x0, y0) lie inside g"""
    X, Y = np.meshgrid(x0 + (np.arange(nx) + .5) * cell, y0 + (np.arange(ny) + .5) * cell)
    shapely.prepare(g)
    return shapely.contains_xy(g, X, Y)


class _Lattice:
    """the stock as a lattice of `grid`-mm cells. For each part shape (duplicates share it) and rotation: the rotated
    geometry and the FFT of its cell mask, so one FFT correlation per rotation counts, for every grid position at
    once, the part's cells that land on the plate's keep-out (placed parts grown by `gap`)."""
    CACHE_BYTES = 400e6

    def __init__(self, stock, gap, grid, rot_step):
        self.W, self.H = map(float, stock)
        self.gap, self.cell, self.rot_step = float(gap), float(grid), int(rot_step)
        self.nx, self.ny = int(math.ceil(self.W / self.cell)), int(math.ceil(self.H / self.cell))
        self.F = (_fft_len(self.ny + 2), _fft_len(self.nx + 2))
        self.keys, self.shapes, self.grown, self.bytes = {}, {}, {}, 0

    def key(self, part):
        k = self.keys.get(id(part.geom))
        if k is None:
            k = self.keys[id(part.geom)] = part.geom.wkb
        return k

    def rotations(self, part):
        """[(angle, rotated geom, its bounds, mask FFT (conjugated) or None if not cached)] for rotations that fit"""
        k = self.key(part)
        if k in self.shapes:
            return self.shapes[k]
        out = []
        for a in range(0, 360, self.rot_step):
            g = affinity.rotate(part.geom, a, origin=(0, 0))
            b = g.bounds
            if b[2] - b[0] > self.W + 1e-9 or b[3] - b[1] > self.H + 1e-9:
                continue
            out.append([a, g, b, None])
        self.shapes[k] = out
        return out

    def mask_fft(self, rot):
        a, g, b, f = rot
        if f is not None:
            return f
        c = self.cell
        mx, my = max(1, int(math.ceil((b[2] - b[0]) / c))), max(1, int(math.ceil((b[3] - b[1]) / c)))
        g0 = affinity.translate(g, -b[0], -b[1])
        m = _raster(g0, mx, my, c)
        if not m.any():                                           # thinner than a cell: take every cell it touches
            m = _raster(g0.buffer(c * .71), mx, my, c)
        f = np.conj(np.fft.rfft2(m.astype(np.float32), s=self.F))
        if self.bytes + f.nbytes <= self.CACHE_BYTES:
            rot[3] = f
            self.bytes += f.nbytes
        return f

    def grown_geom(self, pl):
        """pl's geometry grown by gap (round: the true keep-out), placed"""
        k = self.key(pl.part)
        if k not in self.grown:
            self.grown[k] = pl.part.geom.buffer(self.gap)
        return affinity.translate(affinity.rotate(self.grown[k], pl.angle, origin=(0, 0)), pl.dx, pl.dy)


class _Plate:
    """one plate's state (never changed once built, so search states can share it)"""

    def __init__(self, L, placed=(), geoms=(), keep=None, area=0.0):
        self.L, self.placed, self.geoms, self.area = L, placed, geoms, area
        self.keep = keep if keep is not None else np.zeros((L.ny, L.nx), bool)
        self.ub = None
        if geoms:
            bs = shapely.bounds(np.array(geoms, dtype=object))
            self.ub = (bs[:, 0].min(), bs[:, 1].min(), bs[:, 2].max(), bs[:, 3].max())
        self._fft = None

    def keep_fft(self):
        if self._fft is None:
            self._fft = np.fft.rfft2(self.keep.astype(np.float32), s=self.L.F)
        return self._fft

    def add(self, pl):
        L, c = self.L, self.L.cell
        g = pl.geom()
        b = L.grown_geom(pl).bounds
        i0, j0 = max(0, int(b[0] / c) - 1), max(0, int(b[1] / c) - 1)
        i1, j1 = min(L.nx, int(b[2] / c) + 2), min(L.ny, int(b[3] / c) + 2)
        keep = self.keep.copy()
        if i1 > i0 and j1 > j0:
            keep[j0:j1, i0:i1] |= _raster(L.grown_geom(pl), i1 - i0, j1 - j0, c, i0 * c, j0 * c)
        return _Plate(L, self.placed + (pl,), self.geoms + (g,), keep, self.area + pl.part.geom.area)

    def place(self, part, top=24):
        """best Placed for part on this plate, or None: at every rotation and grid position whose cells miss the
        keep-out, the one that grows the bounding box (from the stock's (0, 0) corner) least, then lowest, then
        leftmost; each pick is confirmed against the exact geometry (>= gap from every placed part, inside the stock)"""
        L, c = self.L, self.L.cell
        if self.area + part.geom.area > L.W * L.H:
            return None
        F = self.keep_fft() if self.geoms else None
        per_rot = []
        for rot in L.rotations(part):
            a, g, b, _ = rot
            w, h = b[2] - b[0], b[3] - b[1]
            ni, nj = int((L.W - w) / c + 1e-9) + 1, int((L.H - h) / c + 1e-9) + 1
            xt, yt = np.arange(ni) * c + w, np.arange(nj) * c + h            # the part's right / top edge
            x1, y1 = (xt, yt) if self.ub is None else (np.maximum(xt, self.ub[2]), np.maximum(yt, self.ub[3]))
            # bounding-box area (to 0.01 mm2), then lowest, then leftmost: one exact integer-valued key per position
            S = np.round(y1[:, None] * x1[None, :] * 100) * (ni * nj) + np.arange(nj * ni).reshape(nj, ni)
            idx = np.arange(S.size)
            if F is not None:
                idx = np.flatnonzero(np.fft.irfft2(F * L.mask_fft(rot), s=L.F)[:nj, :ni] < .5)
            if idx.size:
                per_rot.append((S.ravel()[idx], idx, ni * nj, ni, a, g, b))
        others = np.array(self.geoms, dtype=object)
        k, done = top, 0
        while per_rot:
            cands = []
            for S, idx, full, ni, a, g, b in per_rot:
                sel = np.argpartition(S, k - 1)[:k] if k < S.size else np.arange(S.size)
                sel = sel[np.argsort(S[sel])][done:]
                for i in sel:
                    jj, ii = divmod(int(idx[i]), ni)
                    dx, dy = ii * c - b[0], jj * c - b[1]
                    cands.append((S[i] // full, b[3] + dy, b[2] + dx, a, dx, dy, g, b))
            cands.sort(key=lambda t: t[:4])
            for _, _, _, a, dx, dy, g, b in cands:
                if b[2] + dx > L.W + 1e-6 or b[3] + dy > L.H + 1e-6:
                    continue
                if len(others):
                    q = affinity.translate(g, dx, dy)
                    if shapely.dwithin(q, others, L.gap - 1e-6).any():   # exactly gap apart is fine
                        continue
                return Placed(part, a, dx, dy)
            if all(k >= S.size for S, *_ in per_rot):
                return None
            done, k = k, k * 8                                   # every pick so far missed: look further down
        return None


def _lay_out(order, L, prev=None):
    """place `order` greedily (each part on the first plate it fits, else a new plate); returns (plates, steps) where
    steps[k] = plates before order[k] was placed. prev = an earlier (order, steps): its common prefix is reused."""
    k0, steps = 0, [(_Plate(L),)]
    if prev is not None:
        po, ps = prev
        while k0 < min(len(order), len(po)) and L.key(order[k0]) == L.key(po[k0]):
            k0 += 1
        steps = list(ps[:k0 + 1])
    plates = list(steps[k0])
    for p in order[k0:]:
        for n, pt in enumerate(plates + [_Plate(L)]):
            pl = pt.place(p)
            if pl is not None:
                break
        else:
            raise ValueError(f"part {p.name!r} ({p.src}) does not fit on {L.W:g} x {L.H:g} stock")
        if n == len(plates):
            plates.append(pt)
        plates[n] = plates[n].add(pl)
        steps.append(tuple(plates))
    return plates, steps


def _cost(plates):
    """fewer plates; then less on the last plate (the others fuller); then smaller total bounding box from (0, 0)"""
    last = round(plates[-1].area) if len(plates) > 1 else 0
    return len(plates), last, round(sum(p.ub[2] * p.ub[3] for p in plates), 1)


def nest(parts, stock, gap=GAP, grid=GRID, rot_step=ROT_STEP, tries=TRIES, seed=1, verbose=True):
    """lay `parts` (list of Part, duplicates allowed) out on plates of `stock` (W, H); returns a list of plates, each a
    list of Placed. Raises ValueError if a part is bigger than the stock at every rotation.

    `tries` layouts are built: biggest part first, then a local search over the order (swap two parts or move one,
    keep the result if it is no worse), each layout reusing the placements of the order prefix it shares."""
    t0 = time.time()
    L = _Lattice(stock, gap, grid, rot_step)
    for p in parts:
        if not L.rotations(p):
            raise ValueError(f"part {p.name!r} ({p.src}) does not fit on {stock[0]:g} x {stock[1]:g} stock")
    if not parts:
        return []
    rng = random.Random(seed)
    order = sorted(parts, key=lambda p: -p.geom.area)
    plates, steps = _lay_out(order, L)
    best = (_cost(plates), order, plates, steps)
    if verbose:
        print(f"  layout 1/{tries}: {len(plates)} plate(s), bounding area "
              f"{sum(_bbox_area(pt.placed) for pt in plates):.0f} mm2 ({time.time() - t0:.0f} s)")
    distinct = len({L.key(p) for p in parts})
    k, misses = 1, 0
    while k < max(1, tries) and distinct > 1 and misses < 1000:
        o = list(best[1])
        i, j = rng.sample(range(len(o)), 2)
        if rng.random() < .5:
            o[i], o[j] = o[j], o[i]
        else:
            o.insert(j, o.pop(i))
        if [L.key(p) for p in o] == [L.key(p) for p in best[1]]:
            misses += 1
            continue
        plates, steps = _lay_out(o, L, (best[1], best[3]))
        k += 1
        c = _cost(plates)
        if c <= best[0]:
            if verbose and c < best[0]:
                print(f"  layout {k}/{tries}: {len(plates)} plate(s), bounding area "
                      f"{sum(_bbox_area(pt.placed) for pt in plates):.0f} mm2 ({time.time() - t0:.0f} s)")
            best = (c, o, plates, steps)
    plates = best[2]
    if verbose:
        print(f"  {k} layout(s) tried in {time.time() - t0:.0f} s: {len(plates)} plate(s), bounding area "
              f"{sum(_bbox_area(pt.placed) for pt in plates):.0f} mm2")
    first = {}
    for n, p in enumerate(parts):
        first.setdefault(L.key(p), n)
    return [sorted(pt.placed, key=lambda pl: first[L.key(pl.part)]) for pt in plates]     # parts in input order


def _bbox_area(plate):
    b = unary_union([pl.geom() for pl in plate]).bounds
    return (b[2] - b[0]) * (b[3] - b[1])


# ---------------------------------------------------------------- G-code (through quickcut.gcode)
def plate_lines(plate, material, title="", notes=(), etch_twice=False):
    """G-code lines for one plate: kerf-compensated cut loops (holes before outlines, middle-out) + etches.
    etch_twice: long etch strokes and loops are traced twice instead of getting a warmup (see gcode.etch)"""
    T, kerf, _ = gcode.fit(material)
    job = gcode.job(material)
    cuts, etches = [], []
    for pl in plate:
        g = pl.geom().buffer(kerf / 2, join_style=2)
        for poly in getattr(g, "geoms", [g]):
            cuts += [gcode.Polyline(list(r.coords), True) for r in poly.interiors]
            cuts.append(gcode.Polyline(list(poly.exterior.coords), True))
        etches += [gcode.Polyline(list(e.coords), False) for e in pl.etch()]
    cuts = gcode.order(cuts)
    ejob = None
    if etches:
        ejob = gcode.job(material, recipe="etch")
        if ejob.feed_mm_per_min > MAX_FEED:
            ejob = gcode.job(material, recipe="etch", feed_mm_per_min=MAX_FEED,
                             power_percent=round(ejob.power_percent * MAX_FEED / ejob.feed_mm_per_min, 1))
        if len(etches) > MANY_ETCHES:                      # nothing comes loose while etching: plain nearest-next will do
            etches = [gcode.Polyline(p, False) for p in gcode.nearest_chains([e.points for e in etches])]
        else:
            etches = gcode.order(etches)
    names = {}
    for pl in plate:
        names[pl.part.name] = names.get(pl.part.name, 0) + 1
    lines = gcode.preamble(job, title=title, etch=ejob,
                           notes=list(notes) + ["parts: " + ", ".join(f"{n} x{c}" if c > 1 else n for n, c in names.items()),
                                                f"{material}: T {T}, kerf {kerf}; X0 Y0 = the stock's bottom-left corner"])
    for i, e in enumerate(etches, 1):
        # a ring longer than the warmup is one loop; smaller ones (the 0 of a label) stay out-and-back strokes
        e.closed = len(e.points) > 3 and math.dist(e.points[0], e.points[-1]) < 1e-6 and gcode.path_length(e.points) >= ejob.etch_lead_mm
        lines += gcode.etch(e, ejob, i, len(etches), twice=etch_twice)
    for i, c in enumerate(cuts, 1):
        lines += gcode.cut(c, job, i, len(cuts))
    return lines


def plate(files, stock, material, out_dir, stem, gap=GAP, grid=GRID, rot_step=ROT_STEP, tries=TRIES, preview=True,
          verbose=True, require_validated=False):
    """nest the part files (paths, duplicates allowed) on `stock` (W, H) and write one G-code file per plate through
    gcode.write(); returns the written paths. Plate k of n is named f<id>_<stem>[_pk]_<W>x<H>_<material>.nc (see gcode.write).
    Part files are first checked against the assembly validation registry (warn; require_validated=True refuses)."""
    check_validated(files, require=require_validated, verbose=verbose)
    parts = [load_part(f) for f in files]
    plates = nest(parts, stock, gap, grid, rot_step, tries, verbose=verbose)
    gcode.clear(out_dir, stem)   # earlier revisions, including plates this run no longer makes
    out = []
    for k, pl in enumerate(plates, 1):
        base = stem if len(plates) == 1 else f"{stem}_p{k}"
        w, h = (lambda b: (b[2], b[3]))(unary_union([p.geom() for p in pl]).bounds)
        lines = plate_lines(pl, material, title=f"{base} -- quickplate ({len(pl)} parts, plate {k}/{len(plates)})",
                            notes=[f"stock {stock[0]:g} x {stock[1]:g}"])
        p = gcode.write(Path(out_dir) / f"{gcode.name(base, w, h, material)}{gcode.EXT}", lines)
        out.append(p)
        if verbose:
            print(f"  {p.name}: {len(pl)} parts")
        if preview:
            _preview(pl, stock, p.with_suffix(".png"))
    return out


def _preview(plate_, stock, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    W, H = stock
    fig, ax = plt.subplots(figsize=(7, 7 * H / W + 0.4))
    ax.add_patch(plt.Rectangle((0, 0), W, H, fc="none", ec="0.6", ls="--"))
    for pl in sorted(plate_, key=lambda q: -q.part.geom.area):
        g = pl.geom()
        for poly in getattr(g, "geoms", [g]):
            ax.fill(*poly.exterior.xy, fc="burlywood", ec="k", lw=.6)
            for r in poly.interiors:
                ax.fill(*r.xy, fc="w", ec="k", lw=.6)
        for e in pl.etch():
            ax.plot(*e.xy, "r-", lw=.6)
    for pl in plate_:
        c = pl.geom().representative_point()
        ax.text(c.x, c.y, pl.part.name, fontsize=7, ha="center")
    ax.set_xlim(-5, W + 5); ax.set_ylim(-5, H + 5); ax.set_aspect("equal")
    ax.set_title(path.stem, fontsize=9)
    fig.savefig(path, dpi=80, bbox_inches="tight")
    plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("files", nargs="+", help="part files (repeat one to cut it more than once)")
    ap.add_argument("--stock", required=True, help="W x H in mm, e.g. 300x300")
    ap.add_argument("--material", required=True)
    ap.add_argument("--stem", required=True, help="output file stem")
    ap.add_argument("--out", default=".", help="output directory")
    ap.add_argument("--gap", type=float, default=GAP)
    ap.add_argument("--grid", type=float, default=GRID)
    ap.add_argument("--rot-step", type=int, default=ROT_STEP)
    ap.add_argument("--tries", type=int, default=TRIES)
    ap.add_argument("--no-preview", action="store_true")
    ap.add_argument("--require-validated", action="store_true",
                    help="refuse part files without a passing assembly report (see VALIDATION_FILE)")
    a = ap.parse_args(argv)
    W, H = (float(v) for v in a.stock.lower().split("x"))
    plate(a.files, (W, H), a.material, a.out, a.stem, a.gap, a.grid, a.rot_step, a.tries, not a.no_preview,
          require_validated=a.require_validated)


if __name__ == "__main__":
    main()
