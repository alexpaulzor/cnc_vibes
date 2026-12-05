# Handoff: ring jigsaw puzzles (laser-cut), branch `claude/funny-mccarthy-gh3t8s`

Read this first, then `CLAUDE.md` (stated-figure accuracy rule) and
`RING_SPEC.md` (§13.14–13.18, §15, §16, §16.2, §16.3 are the recent work).
Repo: `alexpaulzor/cnc_vibes`, code in `jigsawzall/`. Always develop, commit
and push on `claude/funny-mccarthy-gh3t8s`. Outputs Alex cuts go in
`jigsawzall/out/final/` (git-ignored: use `git add -f`).

## How Alex works (process rules)

- **Do only what he asked.** When he says STOP, stop: no more tool calls.
  When he shows an image and says "only look at X", look only at X.
- **Look critically at your own renders before sending them.** He has had to
  point out asymmetric lobes, notches, stubs, lumps, missing tails. Zoom in
  (render letters large) and check symmetry and consistency yourself first.
  When you can measure something (symmetry, areas), measure it.
- **Don't plow on with a choice he hasn't approved.** For design questions
  (letter shapes, serif style), render options or a specimen and let him
  pick. Never default to an option he called bad.
- **Don't run full puzzle searches** (`ring_prototype.py` without
  `--variants 1`, ~15–25 min each) while he's still iterating on letters or
  layout. Use `--variants 1` quick renders or specimen sheets. Run the
  4-seed search only once he OKs the design, then let him pick the seed.
- **Show several seeds** (comparison grid) and let him choose before G-code.
- Every figure you state must be copied from a source in the same turn
  (CLAUDE.md). For anything you can't re-check, say it's an unverified
  estimate.
- Commit and push after each meaningful step (a stop hook enforces it).

## Standing design rules (puzzle)

**Pieces**
- QA score `(QA defects, thin, oversized, sliver, nub, dropped)` must read
  `(0, 0, 0, 0, 0, *)`. `dropped` (seams cut plain because no tab fit) is
  fine with `--keep-seams`.
- Oversized (`oversized_oriented` in `ring_prototype.py`): area > 2500 mm²
  (50² mm) AND (rotated-bbox short side > 34 mm OR long side > 64 mm).
- Sliver (`_vg_sliver` in `geometry.py`): area < 256 mm² (16²), or no part
  of it is 14 mm thick (erodes away at 7 mm). Slivers get absorbed into a
  neighbour, which can silently MERGE pieces.
- Thin bridge floor 4 mm (`_vg_thin_bridge`).
- No long thin planks: Alex rejected 70 × 26 mm pieces. Keep pieces
  roughly as wide as tall.
- **No single piece for a whole half of the centre disc**, or any huge piece.
- Every piece must interlock (have a tab somewhere). **QA enforces it**
  (`tabless_pieces`, Dec 2026): a piece with no tab and no socket is a QA
  defect, in the variant search and the final report. Before that, plain
  seams only counted as "dropped" and a layout with ~19 gripless pieces
  passed (Alex: "no tabs on so many parts and still passing QA"). Never call
  a file clean without zero tabless pieces.
- Tabs need room: ~24 mm of seam between junctions (`center_arc_min_mm`).

**Letters / layout**
- Centre and ring letters must be **the same cap height** (interchangeable,
  easier to assemble): `center_match_ring_cap = True` (the default).
- Hearts are as tall as the letters they separate (`HEART_CAP_FRAC = 1.0`).
- Family surnames in the centre: drop "THE" and the plural s (PARKER, not
  THE PARKERS).
- Two surnames in the centre must be **equal**: half-turn copies of each
  other (both feet-to-centre, reading clockwise), with a tabbed divider
  between them, so neither is "up". Done with `--center-split`, ring style.
- The centre text must be **integrated with the seams the way the ring
  letters are** (seams run from letter to letter and out to the rim). A
  plain grid with the word sitting on top was rejected as boring.
- The disc is round: never rotate the puzzle in G-code to suit the stand.

**Geometric letter font** (`scripts/geo_font.py`, `--font geo`)
- Letters are built from geometry: straight strokes and circular arcs. No
  TrueType outlines.
- Symmetric letters must be exactly symmetric: mirror (A H I M O T U V W X
  Y), half-turn (N S Z), top/bottom (H I O X). The H crossbar is centred.
- **Serif "lobes" on the I only** (`LOBE_LETTERS = {"I"}`; Alex: "the
  rest of the letters were fine with rounded stroke ends"). The I's lobes:
  2 mm (`SERIF_MM`) circles on each side edge one radius back from each
  end, mirrored about the stroke, so each end is a puzzle-tab bulb.
- **Every other free stroke end is a plain round end** (round-pen model):
  trimmed half a stroke width ALONG the stroke (on curves too, or the end
  kinks) and capped with a half-stroke circle; ends on the baseline/cap
  line are pulled back so the round end just touches the line. No balls.
- **Round every corner**, inside and out (`FILLET_MM = 0.75`).
- (Lobe machinery for other letters still exists if LOBE_LETTERS grows:
  both-or-neither, dropped when a stroke is < 3 mm ahead, balanced by
  visible area on curves.)
- Q tail: radial, square across the ring at 45°, from inside the bowl to the
  baseline.
- Specimen: `PYTHONPATH=. python3 scripts/geo_font.py OUT.png`. The current
  sheet is `out/final/geo_font_specimen.png` (2 mm). `glyph_units(ch,
  log=[])` logs every lobe decision.

## Machine / G-code rules

- LaserTree 10 W diode on a CNC. **M3 only** (static power), **exactly one
  `$32=1`** (`quickcut gcode.combine` handles it).
- **Origin: X0 Y0 = the material's actual bottom-left corner** (Alex, Nov
  2026, after dialing the origin in; no more 5mm inset). Files span the
  stock 0..300; the 290mm disc sits at 5..295. The code still lays out in
  the old disc frame (disc 0..290) and `ring_prototype` moves every pass by
  `stand_feet_sheet.STOCK_ORIGIN_SHIFT_MM` (5) with `quickcut gcode.translate`
  before combining, so the frame trace and park are in the stock frame.
- Reach, in the file's (stock) frame: X −5 .. 300.5, **Y ≤ 297.5**
  (`reach_in_stock_frame()`; = the old disc-frame −10 .. 295.5, Y ≤ 292.5).
  The Y switch tripped at the old disc-frame 294.45, and again on the
  HARVEY top foot at 293.5. `_check_xy_envelope` takes a separate Y max.
- Every file starts with quickcut's frame pass (rapid laser-off trace of
  the job's whole extent) and ends with its park (X0 at the max cut Y).
- The laser sits ~80 mm −Y and ~20 mm −X from the spindle, so cut stand
  notches on the **left (−X) edge**.
- Material: `ply3`, cut F350 × 1 pass at 100% (S1000).
- Letter outline etch: `--outline-etch-mm 1.0 --etch-smooth-mm 0.10
  --etch-feed 2000 --etch-power 60` (Alex: "more like 60% at F2000";
  it was 40).
- Job order: etch → puzzle cut → frame notches **LAST**.
- Frame notches (`--frame-notches --notch-edge left`): 3.2 mm wide, 12 mm
  deep, 200 mm apart. Each slot is ONE U, from X −1 (1 mm past the stock
  edge, `NOTCH_OVERRUN_MM`) to the slot end and back. No more 2 mm slices
  (Alex, Nov 2026: X −1 is well inside the machine's X travel from the
  work zero).
- **12" stock (Dec 2026 ply3 batch, 304.8 mm square) -- current settings:**
  `--stock-mm 304.8 --frame-notches --notch-edge right` and **no feet**.
  The disc stays centred: every pass moves (304.8 - 290) / 2 = 7.4 mm, so the
  puzzle spans 7.4..297.4 and the notches run X 292.8..305.8 (1 mm past the
  right edge). Frame trace X 0..305.8, Y 0..297.4. Cut OK (THE BEARS, Dec
  2026: "it turned out great").
  - It stands on the RIGHT edge (the notches), so that edge is the display
    bottom and the left edge the top. Lay text out for that:
    `--center-span FIRST,LAST --center-at-deg 270` centres the top names on
    the bed's left side; `--mirror-words` flips the words that sit along the
    bed's right side so they read upright along the display bottom (list
    them in reverse reading order: `...+BEARS+THE --mirror-words BEARS,THE`
    reads THE BEARS).
  - Feet from the sheet's corners (`--corner-feet --feet-edge left`, the
    top foot's outline last, started at its lowest point on the left edge
    and run inward then up) work, but Alex chose no feet on the sheet: the
    foot-shaped holes read as a chunk missing from the frame. Clean corner
    chamfers don't fit (the frame is only 7.4 mm wide mid-side); a foot that
    IS the corner is an open idea (stability needs modelling).
- **Feet are NOT part of the puzzle job any more** (Alex: a nicer product;
  the bottom corner foot sat right on the stock edge, not symmetric with
  the top one). Don't pass `--corner-feet` (the flag still works).
- Feet from scrap: `python3 scripts/stand_feet_sheet.py out/final --scrap`
  writes 1× and 2× (stacked head-to-tail): `out/final/stand_feet_2x_107x40_ply3.gcode`
  cuts both feet from a 109 × 41.3 mm scrap, X0 Y0 at the scrap's corner.
  `--scrap-upright` turns them long-side-along-Y
  (`stand_feet_2x_up_40x107_ply3.gcode`, scrap >= 41.3 × 109 mm): Alex cuts
  one, re-zeros Y at its top and cuts the next up a narrow strip.
- **File names: `<part>_<variant>_<W>x<H>_<material>.gcode`** (Alex: the
  convention every session uses; W x H = the cut moves' extent rounded up,
  set by quickcut). `ring_prototype --gcode` and `stand_feet_sheet --scrap`
  write through `quickcut gcode.write_std`, which adds the suffix and refuses
  names over 57 characters (a 77-character name crashed the controller).
- Check every file: extents, one `$32=1`, no M4, F/S values, cut-pass
  `ring_lint.lint_gcode` clean, `lint_motion` flagged count.

## Key code

- `scripts/ring_prototype.py`: generator. `build_ring` builds the seams;
  `generate` runs the variant search.
  - `_center_split_seams`: ring-style centre text (PARKER/MCGUIRE,
    CAVAGNOLO).
  - `_center_flat_spoke_seams`: flat centre text, the CURRENT one (spoked
    disc + one ring of pieces).
  - `_center_flat_letter_seams`: flat centre text, fan seams; Alex rejected
    its centre pieces as too tall. Unused.
  - `_center_flat_grid_seams`: the old grid, now unused.
  - `frame_notch_pass`, `corner_feet_pass`.
- `scripts/geo_font.py`: the geometric font.
- `scripts/stand_feet_sheet.py`: `foot`, `best_foot`, `pair_feet`,
  `compact_layout`, `corner_feet`, `frame_notch_sections`; the reach
  constants live here.
- `scripts/ring_lint.py`: G-code / piece lint.
- Gotcha: never `pkill -f`/`pgrep -f` with a pattern that also appears in
  the same shell command (it kills your own shell, exit 144). Write the PIDs
  to a file in one call and `kill` them in a second.

## Finished puzzles (in `out/final/`)

- `bears_nofeet_s3_306x298_ply3.gcode` (Dec 2026, cut, "turned out great"):
  JERRY / CLAIRE / THE BEARS outside, the whole "Happy Birthday" melody as
  an inner ring of chunky cut notes on an etched staff (`--inner-font music`,
  `scripts/music_font.py`), no centre text, 12" stock, display-oriented.
  Made with:
  `ring_prototype.py JERRY+CLAIRE+BEARS+THE --ornament heart,heart,none,heart
  --mirror-words BEARS,THE --center-span JERRY,CLAIRE --center-at-deg 270
  --inner-words WAGCB+WAGDC+WHECBA+XECDC --inner-font music --inner-ornament
  none --inner-rows 3 --inner-cap-mm 22 --inner-rim-mm 4 --hub-r-min-mm -1
  --rim-mm 24 --hub-ring-mm 20 --cap-max-mm 18 --cap-min-mm 18 --font geo
  --pack-words --keep-seams --material ply3 --outline-etch-mm 1.0
  --etch-smooth-mm 0.10 --etch-feed 2000 --etch-power 60 --stock-mm 304.8
  --frame-notches --notch-edge right --seed 3` (then feet stripped).
  Lessons: narrowing the rim / bands below ~24 / 20 mm to fit more text
  starves the caps of tab room (tabless pieces); squeeze the least important
  ring (here the notes) first; outer names >= centre text.
- Also cut since the BROWN notes below: BROWN (spoked flat centre), HARVEY,
  DEVOS (`--inner-words` second ring of names, no rotating hub), VALDEZ.

- `parker_mcguire_s1.gcode`: MELODY/SHANE/LUCA/AURELIA + PARKER/MCGUIRE,
  round font, left-edge notches last.
- `cavagnolo_s2.gcode`: BRIAN/GILLIAN/LUCY/MAIA + CAVAGNOLO round the hub
  with a heart, corner feet, notches last. It crashed at the Y limit on the
  top foot; `cavagnolo_s2_RESUME_feet_slots.gcode` cuts the rest, with the
  feet moved X −2 mm.

## In progress: BROWN family puzzle

Names: CHELSEA / KYLE / KARSON / KAIDEN outside, **BROWN** in the centre as
one straight upright line across the spinning disc, with `--font geo`.

Quick-test command (one variant, about 5 minutes):

```
cd jigsawzall && python3 scripts/ring_prototype.py CHELSEA+KYLE+KARSON+KAIDEN \
  --seed 1 --variants 1 --font geo --center-text BROWN --center-style flat \
  --center-split --pack-words --keep-seams --out /path/preview.png
```

Alex rejected the fan layout (`_center_flat_letter_seams`, centre pieces
too tall) and asked for: "the spoked center, only large enough so that the
center disc spans the center of the R to center of the W, and then one ring
of regular puzzle pieces before the rotating circle interface".

Current layout, `_center_flat_spoke_seams`:
- The disc is centred midway between the R and W centroids, not on the hub.
  Its radius starts at half their distance and may only grow, by up to 5mm,
  to cross R/W squarely. Shrinking it makes slivers: the band round the O
  is only ~15mm wide, and the sliver limit is 14mm.
- Three straight spokes out of the O: one to 12 or 6 o'clock, two at
  180 ± δ, δ in 45..70. Picked for clean crossings and the longest
  shortest spoke. The wedges interlock through the spokes, because the
  circle's arcs between ~10 ring radials are too short for tabs.
- The ring: radials bracket B and N; ring-style dividers run hub circle →
  B → R and W → N → hub circle at text height. The gaps are filled with
  radials so each piece is ~`center_ring_piece_mm2` (1800 mm²). A radial
  near a spoke end snaps onto it (no circle stubs).
- The inner-circle arcs are `keep=True`: cut even when short.

Seed-1 one-variant run: `(0,0,0,0,0,72)`, 100 pieces. Disc r 28.3mm (24.3mm
would be exactly R-centre to W-centre). Preview:
`out/final/brown_spoke_s1_preview.png`. **Awaiting Alex's OK**, then
seeds 1–4 and let him pick. G-code then uses `--material
ply3 --outline-etch-mm 1.0 --etch-smooth-mm 0.10
--etch-feed 2000 --etch-power 60 --frame-notches --notch-edge left`.

Open items:
- Some fan-to-fan pieces are long-ish, and the W–N column above the text has
  no arc (N's fan starts beyond the arc radius).
- 2 mm serifs widen letters a little; the ring's letter gap dropped to about
  9.6 mm.
- Watch the QA for thin wood around the serif necks.
