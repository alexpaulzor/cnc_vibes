"""quickcut.quickplate -- lay parts out on stock, then cut them through quickcut.gcode.

A PART FILE holds one shape: a GeoJSON Feature (or bare geometry) whose geometry is a Polygon (holes allowed) or a
MultiPolygon, in mm. Optional properties:
    "name"  label for the part (defaults to the file stem)
    "etch"  list of polylines [[x, y], ...] to score on the part (they move and rotate with it)
Write them with save_part(); any script can hand its shapely geometry over this way.

plate() takes the stock size and a list of part files (duplicates allowed: list a file twice to cut it twice),
nests them, and writes one G-code file per plate through gcode.write() (frame, park, line / name length, validation):
  * every part is tried at every ROT_STEP rotation and, for each, at the grid position (inside other parts' holes too)
    that grows the plate's bounding box least; the best rotation wins. Parts keep GAP between cut edges.
  * several part orders are tried (biggest first, then shuffles); the layout with the fewest plates and the smallest
    total bounding box wins.
  * a part that does not fit on the current plate starts the next one.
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

from shapely import affinity, prepared
from shapely.geometry import LineString, MultiPolygon, Polygon, box, mapping, shape
from shapely.ops import unary_union

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gcode  # noqa: E402

GAP = 3.0              # mm between neighbouring parts' cut edges
GRID = 3.0             # mm position step
ROT_STEP = 10          # deg rotation step
TRIES = 4              # part orders tried (biggest first + shuffles)
MAX_FEED = 3000        # mm/min XY cap (gcode_validate's max_feed); a faster etch recipe runs here at power scaled by
                       # time per mm (as bend_jig.py: ply3's 100 % F5000 -> 60 % F3000)


# ---------------------------------------------------------------- part files
@dataclass
class Part:
    name: str
    geom: Polygon | MultiPolygon
    etch: list = field(default_factory=list)          # list of LineStrings, same frame as geom
    src: str = ""


def save_part(path, geom, name: str | None = None, etch=()) -> Path:
    """write one shape (shapely Polygon / MultiPolygon, mm) as a part file; etch = polylines [[x, y], ...]"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    props = {"name": name or path.stem}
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


def _place_one(part, used, ub, stock, gap, grid, rot_step):
    """best (score, angle, dx, dy) for part on a plate whose parts' union is `used` (None if empty), or None"""
    W, H = stock
    # exactly GAP apart is fine (a hair less than GAP in the keep-out)
    keep_out = prepared.prep(used.buffer(gap - 1e-6, join_style=2)) if used is not None else None
    best = None
    for a in range(0, 360, rot_step):
        r = affinity.rotate(part.geom, a, origin=(0, 0))
        b = r.bounds
        w, h = b[2] - b[0], b[3] - b[1]
        if w > W + 1e-9 or h > H + 1e-9:
            continue
        cands = []
        nx = int((W - w) / grid) + 1
        ny = int((H - h) / grid) + 1
        for i in range(nx):
            x = i * grid
            for j in range(ny):
                y = j * grid
                if ub is None:
                    x1, y1 = x + w, y + h
                else:
                    x1, y1 = max(ub[2], x + w), max(ub[3], y + h)
                cands.append((x1 * y1, y1, x1, x, y))       # the plate grows from its (0, 0) corner
        cands.sort()
        for score, y1, x1, x, y in cands:
            if best is not None and (score, y1, x1) >= best[0]:
                break
            q = affinity.translate(r, x - b[0], y - b[1])
            if keep_out is not None and keep_out.intersects(q):
                continue
            best = ((score, y1, x1), a, x - b[0], y - b[1])
            break
    return best


def nest(parts, stock, gap=GAP, grid=GRID, rot_step=ROT_STEP, tries=TRIES, seed=1, verbose=True):
    """lay `parts` (list of Part, duplicates allowed) out on plates of `stock` (W, H); returns a list of plates, each a
    list of Placed. Raises ValueError if a part is bigger than the stock at every rotation."""
    rng = random.Random(seed)
    orders = [sorted(parts, key=lambda p: -p.geom.area)]
    for _ in range(max(0, tries - 1)):
        o = list(parts); rng.shuffle(o); orders.append(o)
    best = None
    for k, order_ in enumerate(orders):
        t0 = time.time()
        plates, used, ub = [[]], None, None
        for p in order_:
            res = _place_one(p, used, ub, stock, gap, grid, rot_step)
            if res is None:
                if not plates[-1]:
                    raise ValueError(f"part {p.name!r} ({p.src}) does not fit on {stock[0]:g} x {stock[1]:g} stock")
                plates.append([]); used, ub = None, None
                res = _place_one(p, None, None, stock, gap, grid, rot_step)
            _, a, dx, dy = res
            pl = Placed(p, a, dx, dy)
            plates[-1].append(pl)
            g = pl.geom()
            used = g if used is None else unary_union([used, g])
            ub = used.bounds
        area = sum(_bbox_area(pp) for pp in plates)
        if verbose:
            print(f"  order {k + 1}/{len(orders)}: {len(plates)} plate(s), bounding area {area:.0f} mm2 ({time.time() - t0:.0f} s)")
        if best is None or (len(plates), area) < best[0]:
            best = ((len(plates), area), plates)
    return best[1]


def _bbox_area(plate):
    b = unary_union([pl.geom() for pl in plate]).bounds
    return (b[2] - b[0]) * (b[3] - b[1])


# ---------------------------------------------------------------- G-code (through quickcut.gcode)
def plate_lines(plate, material, title="", notes=()):
    """G-code lines for one plate: kerf-compensated cut loops (holes before outlines, middle-out) + etches"""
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
        etches = gcode.order(etches)
    names = {}
    for pl in plate:
        names[pl.part.name] = names.get(pl.part.name, 0) + 1
    lines = gcode.preamble(job, title=title, etch=ejob,
                           notes=list(notes) + ["parts: " + ", ".join(f"{n} x{c}" if c > 1 else n for n, c in names.items()),
                                                f"{material}: T {T}, kerf {kerf}; X0 Y0 = the stock's bottom-left corner"])
    for i, e in enumerate(etches, 1):
        lines += gcode.etch(e, ejob, i, len(etches))
    for i, c in enumerate(cuts, 1):
        lines += gcode.cut(c, job, i, len(cuts))
    return lines


def plate(files, stock, material, out_dir, stem, gap=GAP, grid=GRID, rot_step=ROT_STEP, tries=TRIES, preview=True,
          verbose=True):
    """nest the part files (paths, duplicates allowed) on `stock` (W, H) and write one G-code file per plate through
    gcode.write(); returns the written paths. Plate k of n is named <stem>[_pk]_<W>x<H>_<material>.gcode."""
    parts = [load_part(f) for f in files]
    plates = nest(parts, stock, gap, grid, rot_step, tries, verbose=verbose)
    out = []
    for k, pl in enumerate(plates, 1):
        base = stem if len(plates) == 1 else f"{stem}_p{k}"
        w, h = (lambda b: (b[2], b[3]))(unary_union([p.geom() for p in pl]).bounds)
        lines = plate_lines(pl, material, title=f"{base} -- quickplate ({len(pl)} parts, plate {k}/{len(plates)})",
                            notes=[f"stock {stock[0]:g} x {stock[1]:g}"])
        p = gcode.write(Path(out_dir) / f"{gcode.name(base, w, h, material)}.gcode", lines)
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
    a = ap.parse_args(argv)
    W, H = (float(v) for v in a.stock.lower().split("x"))
    plate(a.files, (W, H), a.material, a.out, a.stem, a.gap, a.grid, a.rot_step, a.tries, not a.no_preview)


if __name__ == "__main__":
    main()
