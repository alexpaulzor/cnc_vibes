"""Cut ordering: middle-out, with as little laser-off travel as possible.

Middle-out (non-negotiable): a cut must come before every closed loop that contains it -- holes and
inner details before the outline around them -- so a part never comes loose while it still has cuts
to go (it would shift, and the rest of its cuts would land in the wrong place).

Within that rule, cuts are chained to keep travel short:
  1. a precedence graph from a containment test (shapely, STRtree-accelerated);
  2. greedy nearest-next among the cuts whose containers' contents are all done, entering each
     closed loop at its vertex nearest the head and each open path from its nearer end;
  3. a precedence-safe improvement pass (or-opt: move a cut elsewhere if that shortens the tour and
     no containment rule breaks).

    from order import order_middle_out
    cuts = order_middle_out(cuts, start=(0, 0))       # list[Polyline] -> list[Polyline]

`order_by_area` keeps the old rule (smallest area first): also middle-out, but travel-blind.
`nearest_chains` / `nearest_safe` order open point-list chains (jigsawzall edge routes, etch strokes).
"""
from __future__ import annotations

import math

from shapely.geometry import LineString, Point, Polygon
from shapely.strtree import STRtree

from motion import signed_area


def _closed(pl) -> bool:
    return pl.closed and len(pl.points) >= 4


def order_by_area(polylines):
    """the old rule: open paths, then loops smallest first (stable)"""
    def area(pl):
        return abs(signed_area(pl.points)) if _closed(pl) else 0.0
    return sorted(polylines, key=area)


def precedence(polylines):
    """before[i] = set of cut indices that must come before cut i (i.e. that i contains)"""
    n = len(polylines)
    polys = {i: Polygon(pl.points).buffer(0) for i, pl in enumerate(polylines) if _closed(pl)}
    geoms = [LineString(pl.points) if len(pl.points) > 1 else Point(pl.points[0]) for pl in polylines]
    before = [set() for _ in range(n)]
    if not polys:
        return before
    keys = list(polys)
    tree = STRtree([polys[k] for k in keys])
    for i, g in enumerate(geoms):
        for hit in tree.query(g):
            j = keys[int(hit)]
            if j == i:
                continue
            pj = polys[j]
            if pj.area <= (polys[i].area if i in polys else 0.0):
                continue                       # a loop can't be inside a smaller one
            if pj.buffer(1e-6).contains(g):
                before[j].add(i)               # i lies inside loop j: i first
    return before


def _entry(pl, pos):
    """(distance to start, oriented points) for entering `pl` from `pos`"""
    pts = pl.points
    if _closed(pl):
        ring = pts[:-1] if pts[0] == pts[-1] else pts
        k = min(range(len(ring)), key=lambda t: math.dist(ring[t], pos))
        rot = ring[k:] + ring[:k]
        return math.dist(ring[k], pos), rot + [rot[0]]
    a, b = math.dist(pts[0], pos), math.dist(pts[-1], pos)
    return (a, pts) if a <= b else (b, pts[::-1])


def travel(polylines, start=(0.0, 0.0)):
    """laser-off travel of cutting them in this order, as given (mm)"""
    pos, total = start, 0.0
    for pl in polylines:
        total += math.dist(pos, pl.points[0])
        pos = pl.points[-1]
    return total


def order_middle_out(polylines, start=(0.0, 0.0), improve=True, rotate=True):
    """middle-out order with short travel; returns new Polyline objects (same class)"""
    cls = type(polylines[0]) if polylines else None
    n = len(polylines)
    if n < 2:
        return list(polylines)
    before = precedence(polylines)
    done, out, pos = set(), [], start
    while len(done) < n:
        ready = [i for i in range(n) if i not in done and before[i] <= done]
        best = None
        for i in ready:
            d, pts = _entry(polylines[i], pos) if rotate else (math.dist(polylines[i].points[0], pos), polylines[i].points)
            if best is None or d < best[0]:
                best = (d, i, pts)
        _, i, pts = best
        done.add(i)
        out.append((i, pts))
        pos = pts[-1]
    if improve:
        out = _or_opt(out, before, start)
    return [cls(pts, polylines[i].closed) for i, pts in out]


def _tour(seq, start):
    pos, total = start, 0.0
    for _, pts in seq:
        total += math.dist(pos, pts[0])
        pos = pts[-1]
    return total


def _valid(seq, before):
    seen = set()
    for i, _ in seq:
        if not before[i] <= seen:
            return False
        seen.add(i)
    return True


def _or_opt(seq, before, start, rounds=3):
    """move single cuts to a better slot while it shortens the tour and keeps middle-out. Each candidate is scored
    by the three links it changes (not by re-walking the tour), so a plate with 1000+ etch strokes stays quick."""
    for _ in range(rounds):
        improved = False
        for a in range(len(seq)):
            item = seq[a]
            i, (p0, p1) = item[0], (item[1][0], item[1][-1])
            rest = seq[:a] + seq[a + 1:]
            prev = seq[a - 1][1][-1] if a else start
            nxt = seq[a + 1][1][0] if a + 1 < len(seq) else None
            gain = math.dist(prev, p0) + (math.dist(p1, nxt) - math.dist(prev, nxt) if nxt else 0.0)
            # slots that keep middle-out: after everything i contains, before everything that contains i
            lo = max((k + 1 for k, (j, _) in enumerate(rest) if j in before[i]), default=0)
            hi = min((k for k, (j, _) in enumerate(rest) if i in before[j]), default=len(rest))
            pos = start if lo == 0 else rest[lo - 1][1][-1]
            for b in range(lo, hi + 1):
                to = rest[b][1] if b < len(rest) else None
                if b != a:
                    cost = math.dist(pos, p0) + (math.dist(p1, to[0]) - math.dist(pos, to[0]) if to else 0.0)
                    if cost + 1e-6 < gain:
                        seq, improved = rest[:b] + [item] + rest[b:], True
                        break
                if to:
                    pos = to[-1]
        if not improved:
            break
    return seq


# ---------------------------------------------------------------- open chains (point lists)
class _Chain:
    def __init__(self, points, closed=False):
        self.points, self.closed = list(points), closed


def nearest_chains(chains, start=(0.0, 0.0)):
    """greedy nearest-next order of open chains (lists of points), each entered from its nearer end
    (reversed if needed): the greedy step of order_middle_out, with no containment and no or-opt"""
    if not chains:
        return []
    return [pl.points for pl in order_middle_out([_Chain(c) for c in chains], start, improve=False)]


def nearest_safe(chains, start, min_sep_of):
    """nearest-next order with a thermal floor: jump to the closest remaining chain whose entry is
    farther than min_sep_of(candidate) from the last chain's entry, so the heat of the laser-off/on
    event just finished has room to dissipate; once none clears the floor, plain closest. Chains
    keep their direction (entry = first point)."""
    remaining, out, cur = list(chains), [], start
    while remaining:
        def dist2(ch):
            p = ch[0]
            return (p[0] - cur[0]) ** 2 + (p[1] - cur[1]) ** 2
        safe = [ch for ch in remaining if dist2(ch) > min_sep_of(ch) ** 2]
        best = min(safe or remaining, key=dist2)
        out.append(best)
        cur = best[0]
        remaining.remove(best)
    return out
