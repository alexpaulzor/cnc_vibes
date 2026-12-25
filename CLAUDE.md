## Stated-figure accuracy (non-negotiable)

Any numeric value written in prose — a distance, duration, angle, percentage,
power/feed setting, count, etc. — that corresponds to a value computed,
printed, or emitted elsewhere in the same turn (a script's stdout, a
G-code comment, a lint report, a file's contents) MUST be copied or
re-derived directly from that source at the moment of writing the
sentence, never restated from memory of "what I calculated earlier."

Before sending any response containing such a figure:
- Locate the authoritative source value (the actual computed/printed number).
- Either quote it verbatim, or show the arithmetic inline so the reader
  can verify it themselves.
- If the number can't be re-checked against a concrete source in this
  turn, say so explicitly ("uncalculated/unverified estimate") rather
  than stating it as if confirmed.

This matters most for anything that drives a physical action (laser
power/feed/timing, cut depth, tolerances, dimensions) where a wrong
figure by even a small factor can produce a bad or unsafe cut.

## Machine area and stock (Alex, 2026-12-25)

- **Cutting area: the full 400 x 300 mm** (X x Y). This replaces the older "Y < 292", "Y <= 292.5" and
  "X <= 379" limits. A 290 or 292 sheet size in an older script is a safe margin; leave it.
- **Stock is only 12" or 300 mm square, so lay out for 300 x 300 by default.** Treat a sheet as 300 mm
  even when it is sold as 12" (304.8 mm). No single part may need more than 300 mm in either direction.
- **Work zero: the front button now sets it at machine X1 Y1** (Alex, 2026-12-25; it was X21 Y8). The laser is now
  mounted in the spindle cuff with a 3D-printed holder. By arithmetic, X0 Y0 then has 400 - 1 = 399 mm of X and
  300 - 1 = 299 mm of Y ahead of it, and only about 1 mm behind it: no negative coordinates from the button's zero.
- **Keep cuts within 290 mm in Y until the far end is re-tested.** With the old mount the Y limit switch tripped at
  machine Y 294.453 and 298.219 (jigsawzall notes); whether it still does is not known.

## Laser G-code goes through quickcut only (non-negotiable)

`quickcut/gcode.py` is the single point of entry for laser G-code in this repo and in
scads/marbles. Every file is finished by `gcode.render()` / written by `gcode.write()`,
which add the frame pass (rapid laser-off trace of the job's full X/Y extent before the
first move, so a job that won't fit hits an endstop before the laser marks anything; then a
0.5 s static dot at X0 Y0 and a 1 s laser-off pause, so a bad zero can be killed after one dot) and
the park (laser off, X0 at the highest cut Y), refuse lines of 255+ characters (they end a
Grbl_ESP32 SD job silently), warn on file names over 40 characters (long names have crashed the
controller mid-job; the limit seems to count the SD folders too), and run `gcode_validate`. Standard cuts use `gcode.cut()`
(static M3, warmup wiggle on every path, recipe passes, loop overlap) and `gcode.order()`
(middle-out: contents before their container, with short travel). Materials: `gcode.job()`
/ `gcode.fit()` with the short ids (mdf3, ply3, birch3 ...). New rules go in quickcut,
once. `quickcut/tests/test_single_entry.py` fails any emitter that bypasses it.

File ids (Alex, 2026-12-16): `gcode.write()` names every file `f<N>_<stem>_<W>x<H>_<material>.nc`.
N comes from `gcode_ids.tsv` at this repo's root, one running number for every G-code file from
any repo, because the machine's file list has no timestamps. Identical content under the same stem
keeps its id; any change gets the next one; earlier revisions of that part in the output folder are
deleted. The ledger is shared state:
- **Before generating:** pull this repo's `main`.
- **After generating:** commit and push `gcode_ids.tsv`, even from a scads session, so no two
  sessions hand out the same id.
- **Tests:** `QUICKCUT_LEDGER` points them at a temp ledger; `QUICKCUT_NO_ID=1` skips ids.

Layouts go through `quickcut/quickplate.py`: a script saves each shape as a part file
(`quickplate.save_part()`, GeoJSON, one shape per file, optional etch lines), then
`quickplate.plate(files, stock, material, out_dir, stem)` rotates and nests them on the stock
(duplicates = more copies, parts inside other parts' holes, spill to more plates) and writes each
plate through `gcode.write()`. So: geometry -> part files -> quickplate -> quickcut.
Nesting scores every rotation x 1 mm position at once (FFT of part mask vs keep-out), checks the
pick on exact geometry (>= gap, inside stock), and runs a local search over part order (`tries`
layouts); raise `tries` for a tighter layout, lower it (or raise `grid`) for speed.
