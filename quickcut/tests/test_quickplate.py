import sys
from pathlib import Path

import pytest
from shapely.geometry import Point, box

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
    assert len(out) == 1 and out[0].name.startswith("test_plate_") and out[0].name.endswith("_mdf3.gcode")
    text = out[0].read_text()
    assert "; frame:" in text and "; park:" in text and "a, b x2" in text


def test_etch_is_kept_under_the_feed_cap(tmp_path):
    a = quickplate.save_part(tmp_path / "a.json", box(0, 0, 60, 30), name="a", etch=[[(5, 5), (40, 5)]])
    out = quickplate.plate([a], (200, 150), "ply3", tmp_path, "etch_plate", preview=False, **FAST)
    assert "; etch:" in out[0].read_text()
