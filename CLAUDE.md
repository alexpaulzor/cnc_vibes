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

## Laser G-code goes through quickcut only (non-negotiable)

`quickcut/gcode.py` is the single point of entry for laser G-code in this repo and in
scads/marbles. Every file is finished by `gcode.render()` / written by `gcode.write()`,
which add the frame pass (rapid laser-off trace of the job's full X/Y extent before the
first move, so a job that won't fit hits an endstop before the laser marks anything) and
the park (laser off, X0 at the highest cut Y), refuse lines of 255+ characters (they end a
Grbl_ESP32 SD job silently) and file names over 57 characters (a 77-character name crashed the
controller mid-job), and run `gcode_validate`. Standard cuts use `gcode.cut()`
(static M3, warmup wiggle on every path, recipe passes, loop overlap) and `gcode.order()`
(middle-out: contents before their container, with short travel). Etches use `gcode.etch()`: every
stroke traced twice (open strokes out and back, loops round twice), no warmup wiggle, decimated to the
recipe's min segment; an etch recipe's power is set for those two traces. Materials: `gcode.job()`
/ `gcode.fit()` with the short ids (mdf3, ply3, birch3 ...). `gcode.job()` holds a recipe under the machine
profile's XY feed cap (power scaled by time per mm). New rules go in quickcut,
once. `quickcut/tests/test_single_entry.py` fails any emitter that bypasses it.

Layouts go through `quickcut/quickplate.py`: a script saves each shape as a part file
(`quickplate.save_part()`, GeoJSON, one shape per file, optional etch lines), then
`quickplate.plate(files, stock, material, out_dir, stem)` rotates and nests them on the stock
(duplicates = more copies, parts inside other parts' holes, spill to more plates) and writes each
plate through `gcode.write()`. So: geometry -> part files -> quickplate -> quickcut.
Nesting scores every rotation x 1 mm position at once (FFT of part mask vs keep-out), checks the
pick on exact geometry (>= gap, inside stock), and runs a local search over part order (`tries`
layouts); raise `tries` for a tighter layout, lower it (or raise `grid`) for speed.
