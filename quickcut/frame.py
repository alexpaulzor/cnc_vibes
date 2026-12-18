"""Frame pass for laser G-code: before anything else moves, rapid-trace the job's full extent with
the laser off.

If the job doesn't fit the machine (wrong zero, too big for the travel), the head hits an endstop
during this trace (hard limits: alarm), before the laser has ever fired, so the workpiece isn't
marked. It also shows you where the job will land.

    from gcode_frame import add_frame
    lines = add_frame(lines)          # list of G-code lines in, list out (unchanged if already framed)

The extent is every X/Y the file reaches (cuts, travel, park, arcs over their actual sweep),
in absolute coordinates. Files that switch to G91 (relative) are left alone, with a comment saying why.
The frame goes right before the first move, after the preamble's mode lines (G21/G90/M5...).

After the trace the head goes to the origin (X0 Y0) and fires a DOT_S-second static dot there at the
file's own first laser power, then waits PAUSE_S seconds with the laser off: if the dot isn't on
the stock's corner, kill the job then, before anything else is marked. (A file with no M3/M4 gets
no dot.)
Part of quickcut (the single laser G-code core). gcode.write() applies it to every file.
"""
import math
import re

MARK = "; frame:"
DOT_S = 0.5      # origin dot: beam on, standing still
PAUSE_S = 1.0    # then laser off: time to kill the job if the dot is off the stock's corner
_ON = re.compile(r"^\s*(M[34])\b[^;(]*?\bS\s*(\d+(?:\.\d+)?)", re.I)
_WORD = re.compile(r"([GMXYIJ])\s*(-?\d+(?:\.\d+)?)", re.I)


def _code(line):
    return line.split(";")[0].split("(")[0].strip().upper()


def job_extent(lines):
    """(x0, y0, x1, y1) of every absolute X/Y the file reaches, or None (no motion, or G91 in use)"""
    x = y = 0.0
    xs, ys = [], []
    motion = None
    for line in lines:
        c = _code(line)
        if not c:
            continue
        words = _WORD.findall(c)
        gs = [float(v) for k, v in words if k.upper() == "G"]
        if 91 in gs:
            return None
        for g in gs:
            if g in (0, 1, 2, 3):
                motion = int(g)
        vals = {k.upper(): float(v) for k, v in words if k.upper() in "XYIJ"}
        if "X" not in vals and "Y" not in vals:
            continue
        nx, ny = vals.get("X", x), vals.get("Y", y)
        if motion in (2, 3) and ("I" in vals or "J" in vals):
            ax, ay = _arc_extent(x, y, nx, ny, x + vals.get("I", 0.0), y + vals.get("J", 0.0), motion == 2)
            xs += ax
            ys += ay
        xs += [x, nx]
        ys += [y, ny]
        x, y = nx, ny
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _arc_extent(x0, y0, x1, y1, cx, cy, cw):
    """x and y values the arc actually reaches: its ends plus every axis crossing (0/90/180/270
    degrees) inside its sweep. (The whole circle would be wrong: a near-straight arc fitted to a
    gentle curve has a huge radius, and its circle runs far off the bed.)"""
    r = math.hypot(x0 - cx, y0 - cy)
    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)
    sweep = (a0 - a1) if cw else (a1 - a0)
    sweep %= 2 * math.pi
    if sweep < 1e-9:
        sweep = 2 * math.pi                     # same start and end: a full circle
    xs, ys = [x0, x1], [y0, y1]
    for k in range(4):
        q = k * math.pi / 2
        d = ((a0 - q) if cw else (q - a0)) % (2 * math.pi)
        if d <= sweep:
            xs.append(cx + r * math.cos(q))
            ys.append(cy + r * math.sin(q))
    return xs, ys


def first_power(lines):
    """the S of the file's first M3/M4 (with an S on the same line), or None"""
    for line in lines:
        m = _ON.match(line)
        if m and float(m.group(2)) > 0:
            return m.group(2)
    return None


def origin_dot(s):
    """G0 to X0 Y0, a static dot for DOT_S, laser off, PAUSE_S to abort. G1 mode first: Grbl's laser
    mode keeps the beam off while the motion mode is G0; M3 (constant power) stays on standing still."""
    return [f"; origin dot: {DOT_S:g}s at S{s} on X0 Y0, then {PAUSE_S:g}s laser off: not on the corner? kill it now",
            "G0 X0 Y0", "G1 F600", f"M3 S{s}", f"G4 P{DOT_S:g}", "M5", f"G4 P{PAUSE_S:g}"]


def frame_lines(ext, feed=None, dot_s=None):
    x0, y0, x1, y1 = ext
    out = [f"{MARK} rapid trace of the job's extent, laser OFF: x {x0:.3f} to {x1:.3f}, y {y0:.3f} to {y1:.3f}",
           "; (an endstop or alarm here means the job won't fit from this zero: nothing has been marked yet)",
           "M5"]
    for px, py in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)):
        out.append(f"G0 X{px:.3f} Y{py:.3f}")
    return out + (origin_dot(dot_s) if dot_s else [])


def add_frame(lines):
    """the same lines with the frame inserted before the first X/Y move (no-op if already framed)"""
    if isinstance(lines, str):
        return "\n".join(add_frame(lines.split("\n")))
    lines = list(lines)
    if any(l.startswith(MARK) for l in lines):
        return lines
    ext = job_extent(lines)
    if ext is None:
        return lines if not any(_code(l) for l in lines) else (
            ["; frame: none (relative G91 moves or no motion: extent unknown)"] + lines)
    for i, line in enumerate(lines):
        c = _code(line)
        if c and re.search(r"[XY]\s*-?\d", c) and re.match(r"G0?[0-3]\b|[XY]", c):
            return lines[:i] + frame_lines(ext, dot_s=first_power(lines)) + [""] + lines[i:]
    return lines


def strip_frame(lines):
    """the same lines with any frame block removed (to re-frame a combined program)"""
    lines, out, skip = list(lines), [], False
    for line in lines:
        if skip:
            skip = line.strip() != ""
            continue
        if line.startswith(MARK):
            if "none (" in line:
                continue
            skip = True                    # the block runs to its blank line (trace + origin dot)
            continue
        out.append(line)
    return out
