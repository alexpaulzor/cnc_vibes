#!/usr/bin/env python3
"""Circle-of-fifths strap pin: a leather disc with a spinning plywood dial.

    leather back (leather2, D = 2 * LEATHER_R)   the 12 major keys etched round the rim (C at the top,
                                                  sharps clockwise), the relative minors on an inner ring
    plywood dial (ply3, D = 2 * DIAL_R)          spins on a Chicago screw through both centres. Its rim
                                                  is etched IV  I  V under three neighbouring majors; a
                                                  window shows the four minors next to them, etched
                                                  ii  vi  iii  vii° below the window.

Turn the dial's I to your key and read every diatonic chord of it: I, IV, V (major) on the rim,
ii, iii, vi (minor) and vii° (diminished) in the window. Key of C: C F G / Dm Em Am / B°.

Pivot: a Chicago screw (binding post) through PIVOT_D holes; tighten it until the dial turns with a
little friction. Strap: glue or stitch a pin back (bar brooch pin) to the leather, above the screw cap.

geometry -> part files (quickplate.save_part) -> quickplate.plate -> quickcut.gcode.write

    uv run --with shapely,numpy,matplotlib,pyyaml python fifths_pin/fifths_pin.py
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

from shapely import affinity
from shapely.geometry import LineString, Point, Polygon

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "quickcut"))
import quickplate  # noqa: E402

# ---------------------------------------------------------------- sizes (mm)
LEATHER_R = 27.0        # 54 mm leather disc (2.13 in)
BORDER_R = 26.2         # etched border ring on the leather
MAJOR_R = 24.2          # centre radius of the major-key labels
MAJOR_H = 3.0           # cap height of the major-key labels
DIAL_R = 22.0           # 44 mm plywood dial; its edge sits 0.7 mm inside the major labels' inner edge
RIM_IN_R = 18.5         # window's outer edge: leaves a 3.5 mm rim (ply3 min_feature_mm is 3.0)
RIM_TEXT_R = 20.25      # IV I V on the rim
RIM_H = 2.0
WIN_IN_R = 13.5         # window's inner edge
MINOR_R = 16.0          # centre radius of the minor-key labels (on the leather, seen through the window)
MINOR_H = 3.0           # ascender height of the lowercase minor labels
NUM_R = 11.2            # ii vi iii vii° below the window
NUM_H = 2.0
PIVOT_D = 5.0           # Chicago-screw post: measure yours (common posts are 4.5-5 mm)
STEP = 30.0             # degrees per key

MAJORS = ["C", "G", "D", "A", "E", "B", "F#", "Db", "Ab", "Eb", "Bb", "F"]
MINORS = ["a", "e", "b", "f#", "c#", "g#", "d#", "bb", "f", "c", "g", "d"]
RIM = {-1: "IV", 0: "I", 1: "V"}
NUMS = {-1: "ii", 0: "vi", 1: "iii", 2: "vii*"}     # * = degree sign

# ---------------------------------------------------------------- single-stroke font
# glyph: (advance width, [polyline, ...]) in cap-height units, baseline y = 0, x from 0


def _ell(cx, cy, rx, ry, a0, a1, n=24):
    return [(cx + rx * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
             cy + ry * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]


X = 0.62  # x-height
_BOWL = (0.27, X / 2, 0.27, X / 2)
GLYPHS = {
    "A": (0.62, [[(0, 0), (0.31, 1), (0.62, 0)], [(0.11, 0.35), (0.51, 0.35)]]),
    "B": (0.58, [[(0, 0.52), (0, 1), (0.30, 1)] + _ell(0.30, 0.76, 0.22, 0.24, 90, -90, 12)[1:] + [(0, 0.52)],
                 [(0, 0.52), (0, 0), (0.32, 0)] + _ell(0.32, 0.26, 0.26, 0.26, -90, 90, 12)[1:] + [(0.30, 0.52)]]),
    "C": (0.62, [_ell(0.33, 0.5, 0.33, 0.5, 45, 315)]),
    "D": (0.62, [[(0.24, 0), (0, 0), (0, 1), (0.24, 1)] + _ell(0.24, 0.5, 0.38, 0.5, 90, -90, 16)[1:-1] + [(0.24, 0)]]),
    "E": (0.52, [[(0.52, 1), (0, 1), (0, 0), (0.52, 0)], [(0, 0.52), (0.42, 0.52)]]),
    "F": (0.50, [[(0.52, 1), (0, 1), (0, 0)], [(0, 0.52), (0.42, 0.52)]]),
    "G": (0.66, [_ell(0.33, 0.5, 0.33, 0.5, 45, 360) + [(0.66, 0.45), (0.38, 0.45)]]),
    "I": (0.24, [[(0.12, 0), (0.12, 1)], [(0, 1), (0.24, 1)], [(0, 0), (0.24, 0)]]),
    "V": (0.62, [[(0, 1), (0.31, 0), (0.62, 1)]]),
    "a": (0.54, [_ell(*_BOWL, 0, 360), [(0.54, X), (0.54, 0)]]),
    "b": (0.54, [[(0, 1), (0, 0)], _ell(*_BOWL, 0, 360)]),
    "c": (0.52, [_ell(*_BOWL, 40, 320)]),
    "d": (0.54, [_ell(*_BOWL, 0, 360), [(0.54, 1), (0.54, 0)]]),
    "e": (0.54, [[(0, X / 2), (0.54, X / 2)] + _ell(*_BOWL, 0, 320)[1:]]),
    "f": (0.40, [[(0.12, 0)] + _ell(0.32, 0.80, 0.20, 0.20, 180, 40, 10), [(0, X), (0.34, X)]]),
    "g": (0.54, [_ell(*_BOWL, 0, 360), [(0.54, X), (0.54, -0.10)] + _ell(0.27, -0.10, 0.27, 0.22, 0, -160, 12)[1:]]),
    "i": (0.14, [[(0.07, 0), (0.07, X)], [(0.07, 0.84), (0.07, 0.88)]]),
    "v": (0.48, [[(0, X), (0.24, 0), (0.48, X)]]),
    "*": (0.24, [_ell(0.12, 0.86, 0.12, 0.12, 0, 360, 16)]),                                    # degree sign
    "#": (0.50, [[(0.16, 0.05), (0.20, 0.95)], [(0.32, 0.05), (0.36, 0.95)],
                 [(0, 0.32), (0.52, 0.40)], [(0, 0.60), (0.52, 0.68)]]),                        # sharp
    "_": (0.34, [[(0, 1.0), (0, 0)] + [(0.0, 0.0), (0.20, 0.14), (0.32, 0.30), (0.30, 0.45), (0.18, 0.50),
                                       (0.06, 0.45), (0, 0.38)]]),                               # flat
}
TRACK = 0.16          # letter spacing (cap heights)
ACC = 0.80            # accidentals' scale; they sit raised a little after the note letter


def text(s: str, h: float, centre: str = "cap") -> list[list[tuple]]:
    """single-stroke polylines for s at cap height h, centred on (0, 0): horizontally, and vertically on
    the cap height (centre="cap") or the x-height ("x"); "b" after a letter is a flat, "#" a sharp"""
    glyphs, x = [], 0.0
    for i, ch in enumerate(s):
        acc = i > 0 and ch in "b#" and s[i - 1].isalpha() and s[i - 1] != "*"
        key = "_" if acc and ch == "b" else ch
        w, strokes = GLYPHS[key]
        k, dy = (ACC, 0.22) if acc else (1.0, 0.0)
        glyphs.append([[(x + px * k, dy + py * k) for px, py in st] for st in strokes])
        x += w * k + TRACK
    width = x - TRACK
    cy = 0.5 if centre == "cap" else X / 2
    return [[((px - width / 2) * h, (py - cy) * h) for px, py in st] for g in glyphs for st in g]


def at(strokes, r, pos, tangent: bool):
    """strokes placed at key position `pos` (0 = top, clockwise) on radius r: upright, or turned so their
    baseline is tangent to the circle with the tops outward (the dial's labels turn with it)"""
    a = math.radians(90 - pos * STEP)
    cx, cy = r * math.cos(a), r * math.sin(a)
    out = []
    for st in strokes:
        ls = LineString(st)
        if tangent:
            ls = affinity.rotate(ls, -pos * STEP, origin=(0, 0))
        out.append(affinity.translate(ls, cx, cy))
    return out


def circle(r, n=180):
    return LineString([(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n)) for i in range(n + 1)])


def sector(r0, r1, p0, p1, n=48):
    """annular sector between key positions p0 and p1 (clockwise from the top)"""
    angs = [math.radians(90 - (p0 + (p1 - p0) * i / n) * STEP) for i in range(n + 1)]
    return Polygon([(r1 * math.cos(a), r1 * math.sin(a)) for a in angs] +
                   [(r0 * math.cos(a), r0 * math.sin(a)) for a in angs[::-1]])


# ---------------------------------------------------------------- the two parts
def leather():
    disc = Point(0, 0).buffer(LEATHER_R, 256).difference(Point(0, 0).buffer(PIVOT_D / 2, 64))
    etch = [circle(BORDER_R, 240)]
    for p, (M, m) in enumerate(zip(MAJORS, MINORS)):
        etch += at(text(M, MAJOR_H), MAJOR_R, p, tangent=False)
        etch += at(text(m, MINOR_H, centre="x"), MINOR_R, p, tangent=False)
    return disc, etch


def dial():
    window = sector(WIN_IN_R, RIM_IN_R, -1.5, 2.5).buffer(-1.0, 32).buffer(1.0, 32)   # 1 mm corner radius
    disc = Point(0, 0).buffer(DIAL_R, 256).difference(Point(0, 0).buffer(PIVOT_D / 2, 64)).difference(window)
    etch = []
    for p, s in RIM.items():
        etch += at(text(s, RIM_H), RIM_TEXT_R, p, tangent=True)
    for p, s in NUMS.items():
        etch += at(text(s, NUM_H, centre="x"), NUM_R, p, tangent=True)
    return disc, etch


# ---------------------------------------------------------------- preview of the assembled pin
def assembled_png(path, dial_turn=0):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    (lg, le), (dg, de) = leather(), dial()
    dg = affinity.rotate(dg, -dial_turn * STEP, origin=(0, 0))
    de = [affinity.rotate(e, -dial_turn * STEP, origin=(0, 0)) for e in de]
    fig, ax = plt.subplots(figsize=(5, 5))
    ax.fill(*lg.exterior.xy, fc="#9a6a3a", ec="#4a2f15", lw=1)
    for e in le:
        ax.plot(*e.xy, color="#2b1606", lw=1.1, solid_capstyle="round")
    ax.fill(*dg.exterior.xy, fc="#e6c896", ec="#5a4020", lw=1, zorder=3)
    for r in dg.interiors:   # holes in the dial show the leather below (already drawn), so only outline them
        ax.plot(*r.xy, color="#5a4020", lw=1, zorder=3)
    # leather etches seen through the window go back on top of the dial fill
    win = [Polygon(r) for r in dg.interiors if Polygon(r).area > 10]
    for e in le:
        for w in win:
            seen = e.intersection(w)
            for g in getattr(seen, "geoms", [seen]):
                if not g.is_empty and g.geom_type == "LineString":
                    ax.plot(*g.xy, color="#2b1606", lw=1.1, zorder=4)
    for w in win:
        ax.fill(*w.exterior.xy, fc="#9a6a3a", ec="#5a4020", lw=1, zorder=3.5)
    for e in de:
        ax.plot(*e.xy, color="#6b3b12", lw=1.0, zorder=5)
    ax.add_patch(plt.Circle((0, 0), 4.8, fc="#b8b8b8", ec="#666", zorder=6))
    ax.set_aspect("equal"); ax.axis("off")
    ax.set_xlim(-28, 28); ax.set_ylim(-28, 28)
    ax.set_title(f"dial on {MAJORS[dial_turn % 12]}" + "  (screw cap grey)", fontsize=9)
    fig.savefig(path, dpi=200, bbox_inches="tight")
    plt.close(fig)


def main():
    parts = HERE / "parts"
    (lg, le), (dg, de) = leather(), dial()
    lp = quickplate.save_part(parts / "fifths_leather.json", lg, name="leather back", etch=le)
    dp = quickplate.save_part(parts / "fifths_dial.json", dg, name="ply dial", etch=de)
    out = HERE / "gcode"
    quickplate.plate([lp], (60, 60), "leather2", out, "fifths_leather", rot_step=90, tries=1)
    quickplate.plate([dp], (50, 50), "ply3", out, "fifths_dial", rot_step=90, tries=1)
    assembled_png(HERE / "fifths_pin_C.png", 0)
    assembled_png(HERE / "fifths_pin_D.png", 2)


if __name__ == "__main__":
    main()
