"""quickcut.gcode / order / frame: the single laser G-code core."""
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gcode  # noqa: E402
import order  # noqa: E402
from gcode import Polyline  # noqa: E402


def square(x, y, s):
    return Polyline([(x, y), (x + s, y), (x + s, y + s), (x, y + s), (x, y)], True)


def test_job_reads_the_profile():
    j = gcode.job("mdf3")
    m = gcode.material("mdf3")["laser"]
    assert (j.feed_mm_per_min, j.passes, j.power_percent) == (m["feed_mm_per_min"], m["passes"], m["power_percent"])
    with pytest.raises(gcode.GcodeError):
        gcode.job("no_such_material")


def test_cut_is_static_m3_with_warmup_passes_and_overlap():
    j = gcode.job("mdf3")
    g = gcode.cut(square(10, 10, 20), j, 1, 1)
    assert g[1].startswith("G0 ") and g[2] == f"M3 S{j.power_s}" and g[-2] == "M5"
    assert any(l.startswith("; warmup wiggle") for l in g)
    assert sum(l.startswith("; pass ") for l in g) == (j.passes if j.passes > 1 else 0)
    assert any(l.startswith("; overlap") for l in g)
    assert not any(l.startswith("M4") for l in g)


def test_open_path_pingpongs():
    j = gcode.job("mdf3", passes=2)
    g = gcode.cut(Polyline([(0, 0), (50, 0)], False), j)
    assert "; pass 2/2 (reverse)" in g


def test_middle_out_holds_and_travel_shrinks():
    # two parts far apart, each with holes; the area sort cuts all holes then all outlines
    cuts = []
    for ox in (0, 200):
        cuts += [square(ox + 5, 5, 5), square(ox + 15, 5, 5), square(ox, 0, 30)]
    by_area = order.order_by_area(cuts)
    best = order.order_middle_out(cuts)
    before = order.precedence(best)
    seen = set()
    for i in range(len(best)):
        assert before[i] <= seen, "a cut came after the loop that contains it"
        seen.add(i)
    assert order.travel(best) < order.travel(by_area)


def test_hole_never_after_its_outline():
    outer, hole = square(0, 0, 100), square(40, 40, 10)
    out = order.order_middle_out([outer, hole], start=(39, 39))    # the hole is nearer the outline's start? still first
    assert out[0].points[0][0] >= 40 and out[-1].points[0][0] in (0, 100)


def test_bridged_leaves_gaps():
    pieces = gcode.bridged(square(0, 0, 20).points, [(10, 0), (10, 20)], width=2, kerf=0.1)
    assert len(pieces) == 2 and not any(p.closed for p in pieces)
    total = sum(math.dist(a, b) for p in pieces for a, b in zip(p.points, p.points[1:]))
    assert total == pytest.approx(80 - 2 * 2.1, abs=1e-6)


def test_render_adds_frame_and_park_and_validates(tmp_path):
    j = gcode.job("mdf3")
    lines = gcode.preamble(j, title="t") + gcode.cut(square(10, 10, 20), j)
    text = gcode.render(lines)
    assert text.index("; frame:") < text.index("M3 S")
    assert "; park:" in text
    p = gcode.write(tmp_path / "x.gcode", lines)
    body = [ln for ln in p.read_text().split("\n") if not ln.startswith(("; file: ", "; estimated time: "))]
    assert body == text.split("\n")


def test_write_warns_on_long_file_names(tmp_path):
    j = gcode.job("mdf3")
    lines = gcode.preamble(j, title="t") + gcode.cut(square(10, 10, 20), j)
    with pytest.warns(UserWarning):
        gcode.write(tmp_path / f"{'n' * gcode.NAME_GUIDE}_1x1_mdf3.nc", lines)


def test_write_file_ids(tmp_path):
    j = gcode.job("mdf3")
    a = gcode.preamble(j, title="t") + gcode.cut(square(10, 10, 20), j)
    b = gcode.preamble(j, title="t") + gcode.cut(square(10, 10, 25), j)
    p1 = gcode.write(tmp_path / "part_1x1_mdf3.gcode", a)
    assert p1.name == "f1_part_30x30_mdf3.nc" and "; file: f1_part_30x30_mdf3.nc" in p1.read_text()
    assert gcode.write(tmp_path / "part_1x1_mdf3.nc", a) == p1          # same content: same id, no new ledger row
    p2 = gcode.write(tmp_path / "part_1x1_mdf3.nc", b)                  # revision: next id, old revision removed
    assert p2.name == "f2_part_35x35_mdf3.nc" and not p1.exists()
    p3 = gcode.write(tmp_path / "other_1x1_mdf3.nc", a)                 # other part: next id, part's file kept
    assert p3.name == "f3_other_30x30_mdf3.nc" and p2.exists()
    assert [r.split("\t")[0] for r in gcode.LEDGER.read_text().splitlines()[1:]] == ["1", "2", "3"]
    (tmp_path / "f2_part_35x35_mdf3.png").write_text("")
    (tmp_path / "part_p9_2x2_mdf3.gcode").write_text("")
    assert len(gcode.clear(tmp_path, "part")) == 3                       # f2 .nc + .png + a legacy plate


def test_render_refuses_long_lines_and_violations():
    j = gcode.job("mdf3")
    with pytest.raises(gcode.GcodeError):
        gcode.render(gcode.preamble(j, title="x" * 300) + gcode.cut(square(0, 0, 5), j))
    with pytest.raises(gcode.GcodeError):
        gcode.render(gcode.preamble(j) + ["G0 X10 Y10", "M3 S1000", "F99999", "G1 X20 Y10", "M5"])


# ---------------------------------------------------------------- ported from jigsawzall/emitter.py
import paths  # noqa: E402
from motion import follow_through  # noqa: E402


def test_trim_recut_ends_strips_dead_end_recut_only():
    """Re-cut line at a path's start/end connects to nothing and is dropped;
    a re-cut stretch BETWEEN two new cuts (a useful backtrack) is kept."""
    cut = paths.CutIndex()
    cut.add([(0.0, 0.0), (10.0, 0.0)])
    assert paths.trim_recut_ends([(0.0, 0.0), (5.0, 0.0), (5.0, 5.0)], cut) == [(5.0, 0.0), (5.0, 5.0)]
    assert paths.trim_recut_ends([(5.0, 5.0), (5.0, 0.0), (0.0, 0.0)], cut) == [(5.0, 5.0), (5.0, 0.0)]
    p = [(2.0, 5.0), (2.0, 0.0), (8.0, 0.0), (8.0, 5.0)]
    assert paths.trim_recut_ends(p, cut) == p
    assert len(paths.trim_recut_ends([(0.0, 0.0), (10.0, 0.0)], cut)) < 2


def test_follow_through_laps_until_lead_covered():
    sq = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0), (0.0, 0.0)]  # 40mm loop
    tail = follow_through(sq, 15.0, laps=True)
    assert tail[-1] == pytest.approx((10.0, 5.0))
    long_tail = follow_through(sq, 100.0, laps=True)   # 2.5 laps
    walked = sum(math.dist(a, b) for a, b in zip([sq[0]] + long_tail, long_tail))
    assert walked == pytest.approx(100.0)
    one = follow_through(sq, 100.0)                     # cut overlap: one lap at most
    assert sum(math.dist(a, b) for a, b in zip([sq[0]] + one, one)) == pytest.approx(40.0)


def test_bridge_chains_gaps_closed_loop_once():
    sq = [(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)]
    out = paths.bridge_chains([sq], [(5.0, 0.0)], 0.5)
    assert len(out) == 1  # loop opened at the gap, not split in two
    assert abs(sum(math.dist(a, b) for a, b in zip(out[0], out[0][1:])) - 39.5) < 1e-6
    assert math.dist(out[0][0], (5.25, 0)) < 1e-6 and math.dist(out[0][-1], (4.75, 0)) < 1e-6


def test_bridge_chains_three_faces_and_untouched_chain():
    tri = [(0, 0), (10, 0), (5, 8), (0, 0)]
    other = [(20, 0), (30, 0)]
    out = paths.bridge_chains([tri, other], [(5, 0), (7.5, 4), (2.5, 4)], 0.5)
    assert other in [list(map(tuple, c)) for c in out]
    tri_parts = [c for c in out if c != other]
    assert len(tri_parts) == 3
    total = sum(math.dist(a, b) for c in tri_parts for a, b in zip(c, c[1:]))
    assert abs(total - (10 + 2 * math.dist((0, 0), (5, 8)) - 3 * 0.5)) < 1e-6


def test_bridged_loop_leaves_the_bridges():
    sq = [(0, 0), (10, 0), (10, 10), (0, 10)]
    out = gcode.bridged(sq, [(5, 0.3), (5, 10)], 2.0, kerf=0.1)   # first point off the line: projected
    assert len(out) == 2 and all(not pl.closed for pl in out)
    cut_len = sum(math.dist(a, b) for pl in out for a, b in zip(pl.points, pl.points[1:]))
    assert abs(cut_len - (40 - 2 * 2.1)) < 1e-6          # each bridge leaves width + kerf uncut


def test_etch_linear_warmup_and_loop_laps():
    j = gcode.CutJob(feed_mm_per_min=6000, power_percent=25, passes=1)
    assert j.etch_lead_mm == pytest.approx(1000 * 0.25 / 60000 * 6000)        # 25 mm
    loop = Polyline([(0, 0), (5, 0), (5, 5), (0, 5), (0, 0)], True)            # 20 mm loop: laps
    g = gcode.etch(loop, j)
    assert g[2] == "M3 S250" and g[-2] == "M5"
    tick = gcode.etch(Polyline([(0, 0), (2, 0)], False), j)                    # short tick: one out-and-back
    assert sum(l.startswith("G1") for l in tick) == 3
    assert gcode.etch(Polyline([(0, 0), (2, 0)], False), gcode.CutJob(1000, 50, 1, mode="dynamic"))[2] == "M4 S500"


def test_combine_one_preamble_frame_and_park():
    j = gcode.job("mdf3")
    a = gcode.render(gcode.preamble(j, "a") + gcode.cut(square(0, 0, 10), j))
    b = gcode.render(gcode.preamble(j, "b") + gcode.cut(square(100, 50, 10), j))
    t = gcode.combine(a, b).split("\n")
    assert sum(l.startswith("$32=") for l in t) == 1
    assert sum(l.startswith(gcode.FRAME_MARK) for l in t) == 1
    assert sum(l.startswith(gcode.PARK_MARK) for l in t) == 1
    assert sum(l.startswith(";HEAD:") for l in t) == 1
    frame = next(l for l in t if l.startswith(gcode.FRAME_MARK))
    assert "x 0.000 to 110.000" in frame and "to 60.000" in frame


def test_raster_s0_on_every_travel():
    from PIL import Image
    img = Image.new("L", (4, 2), 255)
    img.putpixel((1, 0), 0)
    img.putpixel((2, 1), 128)
    g = gcode.raster(img, 0.5, 50, 3000, "grayscale")
    assert all(l.endswith(" S0") for l in g if l.startswith("G0"))
    assert [l for l in g if l.startswith("G1")] == ["G1 X0.750 Y0.750 S500", "G1 X1.250 Y0.250 S249"]


def test_frame_arc_extent_is_the_sweep_not_the_circle():
    import frame
    # a quarter arc CCW from (10,0) to (0,10) about (0,0): reaches x 0..10, y 0..10, not -10
    assert frame.job_extent(["G0 X10 Y0", "G3 X0 Y10 I-10 J0"]) == (0.0, 0.0, 10.0, 10.0)
    # the same ends CW: three quarters round, through (0,-10) and (-10,0)
    assert frame.job_extent(["G0 X10 Y0", "G2 X0 Y10 I-10 J0"]) == (-10.0, -10.0, 10.0, 10.0)
    # a near-straight huge-radius arc stays near its chord
    ext = frame.job_extent(["G0 X0 Y0", "G2 X10 Y0 I5 J-1000"])
    assert ext[0] >= 0 and ext[2] <= 10 and -0.1 < ext[1] and ext[3] < 0.1
    # a full circle (same start and end)
    assert frame.job_extent(["G0 X10 Y0", "G2 X10 Y0 I-10 J0"]) == (-10.0, -10.0, 10.0, 10.0)


def test_frame_ends_with_origin_dot_then_pause():
    import frame
    t = frame.add_frame(["$32=1", "G21", "G90", "M5", "G0 X10 Y10", "M3 S800", "F400", "G1 X20 Y10", "M5"])
    i = t.index("G0 X0.000 Y10.000") + 2          # past the trace's last corner (back at the origin)
    assert t[i].startswith("; origin dot:")
    assert t[i + 1:i + 8] == ["G0 X0 Y0", "G1 F600", "M3 S800", "G4 P0.5", "M5", "G4 P1", ""]
    assert t.index("G4 P1") < t.index("G0 X10 Y10")            # dot and pause come before the job
    assert frame.strip_frame(t) == ["$32=1", "G21", "G90", "M5", "G0 X10 Y10", "M3 S800", "F400", "G1 X20 Y10", "M5"]
    assert not any("origin dot" in l for l in frame.add_frame(["G21", "G0 X5 Y5"]))   # never fires: no dot


def test_estimate_uses_the_machine_dump_and_lands_in_the_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("QUICKCUT_NO_ID", "1")
    m = gcode.machine_profile()
    assert {"accel_x", "accel_y", "max_rate_x", "max_rate_y"} <= m.verified
    j = gcode.job("ply3")
    lines = gcode.preamble(j, title="t") + gcode.cut(gcode.Polyline([(0, 0), (20, 0), (20, 20), (0, 20), (0, 0)], True), j, 1, 1)
    p = gcode.write(tmp_path / "t.nc", lines)
    assert "; estimated time: " in p.read_text() and "estimated time" in capsys.readouterr().out


@pytest.mark.parametrize("d", [0.3, 0.9, 2.0])
def test_small_holes_keep_their_size(d):
    j = gcode.job("ply3")
    ring = [(d / 2 * math.cos(2 * math.pi * k / 256), d / 2 * math.sin(2 * math.pi * k / 256)) for k in range(257)]
    g = [ln.split() for ln in gcode.cut(gcode.Polyline(ring, True), j) if ln.startswith("G1")]
    xs, ys = [float(q[1][1:]) for q in g], [float(q[2][1:]) for q in g]
    assert len(set(zip(xs, ys))) >= 14
    assert max(xs) - min(xs) == pytest.approx(d, abs=.015) and max(ys) - min(ys) == pytest.approx(d, abs=.015)
