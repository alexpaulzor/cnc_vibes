import sys
from pathlib import Path

import pytest
from shapely.geometry import LineString, Point, Polygon, box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import quickplate  # noqa: E402

FAST = dict(gap=3.0, grid=5.0, rot_step=90, tries=2, verbose=False)


def _check(plates, stock, gap):
    for plate in plates:
        gs = [pl.geom() for pl in plate]
        for g in gs:
            b = g.bounds
            assert b[0] >= -1e-6 and b[1] >= -1e-6 and b[2] <= stock[0] + 1e-6 and b[3] <= stock[1] + 1e-6
        for i in range(len(gs)):
            for j in range(i + 1, len(gs)):
                assert gs[i].distance(gs[j]) >= gap - 1e-6


def test_part_file_round_trip(tmp_path):
    g = box(0, 0, 40, 20).difference(Point(20, 10).buffer(5))
    p = quickplate.save_part(tmp_path / "a.json", g, name="plate a", etch=[[(1, 1), (10, 1)]])
    part = quickplate.load_part(p)
    assert part.name == "plate a" and part.geom.equals_exact(g, 1e-9) and len(part.etch) == 1


def test_duplicates_all_placed_in_stock_and_apart():
    sq = quickplate.Part("sq", box(0, 0, 100, 100))
    plates = quickplate.nest([sq] * 4, (220, 220), **FAST)
    assert len(plates) == 1 and len(plates[0]) == 4
    _check(plates, (220, 220), 3.0)


def test_small_part_goes_inside_a_hole():
    ring = quickplate.Part("ring", Point(0, 0).buffer(80, 64).difference(Point(0, 0).buffer(60, 64)))
    disc = quickplate.Part("disc", Point(0, 0).buffer(40, 64))
    plates = quickplate.nest([ring, disc], (300, 300), **FAST)
    assert len(plates) == 1
    _check(plates, (300, 300), 3.0)
    ring_g = next(pl.geom() for pl in plates[0] if pl.part.name == "ring")
    disc_g = next(pl.geom() for pl in plates[0] if pl.part.name == "disc")
    assert ring_g.convex_hull.contains(disc_g)                 # nested in the ring's opening, not beside it


def test_overflow_starts_another_plate_and_too_big_raises():
    sq = quickplate.Part("sq", box(0, 0, 100, 100))
    plates = quickplate.nest([sq] * 5, (220, 220), **FAST)
    assert [len(p) for p in plates] == [4, 1] or sorted(len(p) for p in plates) == [1, 4]
    with pytest.raises(ValueError):
        quickplate.nest([quickplate.Part("big", box(0, 0, 400, 10))], (300, 300), **FAST)


def test_plate_writes_through_quickcut(tmp_path):
    a = quickplate.save_part(tmp_path / "a.json", box(0, 0, 60, 30), name="a")
    b = quickplate.save_part(tmp_path / "b.json", Point(0, 0).buffer(15, 32), name="b")
    out = quickplate.plate([a, b, b], (200, 150), "mdf3", tmp_path, "test_plate", preview=False, **FAST)
    assert len(out) == 1 and out[0].name.startswith("f1_test_plate_") and out[0].name.endswith("_mdf3.nc")
    text = out[0].read_text()
    assert "; frame:" in text and "; park:" in text and "a, b x2" in text


def test_etch_is_kept_under_the_feed_cap(tmp_path):
    a = quickplate.save_part(tmp_path / "a.json", box(0, 0, 60, 30), name="a", etch=[[(5, 5), (40, 5)]])
    out = quickplate.plate([a], (200, 150), "ply3", tmp_path, "etch_plate", preview=False, **FAST)
    assert "; etch:" in out[0].read_text()


def _tight_four():
    """4 parts, 46 % of a 100 x 100 sheet: the old greedy (bbox growth on a grid, 50 shuffled orders) needed 2 plates"""
    return [quickplate.Part("R1", box(0, 0, 90, 50)), quickplate.Part("R2", box(0, 0, 40, 20)),
            quickplate.Part("L", Polygon([(0, 0), (60, 0), (60, 10), (10, 10), (10, 40), (0, 40)])),
            quickplate.Part("T", Polygon([(0, 0), (100, 0), (0, 20)]))]


def test_order_search_packs_a_tight_set_on_one_plate():
    kw = dict(gap=3.0, grid=1.0, rot_step=90, verbose=False)
    assert len(quickplate.nest(_tight_four(), (100, 100), tries=1, **kw)) == 2       # biggest-first alone: 2 plates
    plates = quickplate.nest(_tight_four(), (100, 100), tries=60, **kw)
    assert len(plates) == 1 and len(plates[0]) == 4
    _check(plates, (100, 100), 3.0)


def test_parts_exactly_gap_apart_fill_the_stock():
    sq = quickplate.Part("sq", box(0, 0, 100, 100))
    plates = quickplate.nest([sq] * 4, (203, 203), gap=3.0, grid=1.0, rot_step=90, tries=1, verbose=False)
    assert len(plates) == 1 and len(plates[0]) == 4
    _check(plates, (203, 203), 3.0)


def test_reused_prefix_gives_the_same_layout_as_a_fresh_one():
    L = quickplate._Lattice((100, 100), 3.0, 2.0, 90)
    a = _tight_four()
    first, steps = quickplate._lay_out(a, L)
    b = [a[0], a[1], a[3], a[2]]
    reused, _ = quickplate._lay_out(b, L, (a, steps))
    fresh, _ = quickplate._lay_out(b, L)
    assert [[(p.part.name, p.angle, p.dx, p.dy) for p in pt.placed] for pt in reused] == \
           [[(p.part.name, p.angle, p.dx, p.dy) for p in pt.placed] for pt in fresh]


def test_output_lists_parts_in_input_order():
    a, b = quickplate.Part("a", box(0, 0, 20, 20)), quickplate.Part("b", box(0, 0, 60, 30))
    plates = quickplate.nest([a, b, a], (200, 150), **FAST)
    assert [pl.part.name for pl in plates[0]] == ["a", "a", "b"]


def test_validation_gate(tmp_path):
    import hashlib
    import json
    a = quickplate.save_part(tmp_path / "parts" / "a.json", box(0, 0, 10, 10))
    b = quickplate.save_part(tmp_path / "parts" / "b.json", box(0, 0, 20, 10))
    jig = quickplate.save_part(tmp_path / "parts" / "jig.json", box(0, 0, 5, 5), validate=False)
    # no registry anywhere above: nothing is checked
    assert {s[0] for s in quickplate.validation_status([a, b, jig]).values()} == {"skip"}
    h = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
    reg = {h(a): {"file": "parts/a.json", "assemblies": {"rig": {"status": "PASS", "report": "r.md", "date": ""}}},
           h(b): {"file": "parts/b.json", "assemblies": {"rig": {"status": "FAIL", "report": "r.md", "date": ""}}}}
    (tmp_path / quickplate.VALIDATION_FILE).write_text(json.dumps(reg))
    st = quickplate.validation_status([a, b, jig])
    assert st[str(a)][0] == "pass" and st[str(b)][0] == "fail" and st[str(jig)][0] == "skip"
    quickplate.check_validated([a, jig], require=True)            # all fine
    quickplate.check_validated([b], require=False, verbose=False)  # warns only
    with pytest.raises(SystemExit):
        quickplate.check_validated([b], require=True)
    b.write_text(b.read_text().replace("20.0", "21.0"))              # an edited part is no longer covered
    assert quickplate.validation_status([b])[str(b)][0] == "unvalidated"


def test_many_etches_all_emitted_once(monkeypatch):
    """past MANY_ETCHES the etch strokes take the plain nearest-next order; none is lost or doubled"""
    monkeypatch.setattr(quickplate, "MANY_ETCHES", 3)
    etch = [LineString([(5 + 3 * k, 5), (5 + 3 * k, 9)]) for k in (4, 0, 3, 1, 2)]
    pl = [quickplate.Placed(quickplate.Part("p", box(0, 0, 30, 20), etch), 0, 0, 0)]
    lines = quickplate.plate_lines(pl, "ply3")
    starts = [b for a, b in zip(lines, lines[1:]) if a.startswith("; --- etch")]
    assert sorted(float(s.split()[1][1:]) for s in starts) == [5, 8, 11, 14, 17]


def test_etch_twice_no_warmup_and_rings_are_loops():
    ring = LineString(Point(50, 50).buffer(10).exterior.coords)
    pl = [quickplate.Placed(quickplate.Part("p", box(0, 0, 100, 100), [LineString([(5, 5), (95, 5)]), ring]), 0, 0, 0)]
    lines = quickplate.plate_lines(pl, "ply3", etch_twice=True)
    etch = "\n".join(lines).split("; --- cut")[0]
    assert "(loop)" in etch and "(open)" in etch
    straight = etch.split("(open) ---")[1].split("M5")[0]
    xs = [float(ln.split()[1][1:]) for ln in straight.splitlines() if ln.startswith(("G0", "G1"))]
    assert sorted(set(xs)) == [5, 95] and len(xs) == 3         # out and back, nothing else
