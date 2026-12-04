"""Music "font" for a ring of notes (THE BEARS: a musical family, so the
inner ring is the opening of "Happy Birthday" instead of a second ring of
names). Same interface as geo_font.GeoFont, so ring_prototype lays notes
out exactly like letters: each character is one note (a cut puzzle piece)
drawn at its height on a treble staff, the staff lines themselves being
etched circles (staff_heights()).

Characters (the melody is upper-cased with the other ring words):
  G A B C D E F H -- a quarter note: G4 A4 B4 C5 D5 E5 F5 G5 (H = high G).
                     Stems up below the middle line, down from it (B4) up,
                     as engraved.
  W -- two G4 eighth notes joined by a beam ("Hap-py"), one piece.
  X -- two F5 eighth notes joined by a beam, stems down (the last "Hap-py").
  | -- a bar line across the staff (ends each phrase: the ring's word joins
       otherwise leave an empty gap that pinches the pieces there).

"Happy Birthday" in C: WAGCB WAGDC WHECBA XECDC.

Units: s = one staff space; cap height = CAP_S * s, which holds every note
with its stem. The stem is STEM_S * s wide: keep s >= ~4mm so stems stay
about as thick as a letter stroke.
"""
from __future__ import annotations

import math

from shapely import affinity
from shapely.geometry import Point, box
from shapely.ops import unary_union

CAP_RATIO = 0.72  # cap height / "font size", like geo_font
CAP_S = 6.8  # cap height in staff spaces (G5's head on top, B4's stem below)
BASE_S = 2.5  # G4 head centre above the baseline, in spaces
HEAD_RX, HEAD_RY, HEAD_TILT = 1.0, 0.72, 20.0  # note head ellipse (spaces, degrees); chunky, to cut
STEM_S, STEM_LEN_S = 0.8, 3.3  # stem width / length from the head centre (spaces)
SIDE_S = 0.55  # side bearing each side (spaces)
STEPS = {"G": 0, "A": 1, "B": 2, "C": 3, "D": 4, "E": 5, "F": 6, "H": 7}  # staff steps above G4
NOTES = set(STEPS) | {"W", "X", "|"}
BAR_S = 1.0  # bar line width (spaces)
BEAM_GAP_S = 2.6  # beamed pair: head-centre spacing (spaces)


def staff_heights(cap):
    """Heights above the baseline (same units as cap) of the five staff
    lines E4 G4 B4 D5 F5 for notes drawn at this cap height."""
    s = cap / CAP_S
    return [(BASE_S + k) * s for k in (-1, 0, 1, 2, 3)]


def _note(step, s, stem_up=None, x=0.0):
    """One note in y-UP units (baseline y=0): head centred at x."""
    yh = (BASE_S + 0.5 * step) * s
    head = affinity.rotate(affinity.scale(Point(x, yh).buffer(1.0, quad_segs=24),
                                          HEAD_RX * s, HEAD_RY * s), HEAD_TILT)
    up = step < 2 if stem_up is None else stem_up
    w = STEM_S * s
    if up:  # stem on the head's right, rising
        xr = x + HEAD_RX * s * 0.9
        stem = box(xr - w, yh, xr, yh + STEM_LEN_S * s)
    else:  # stem on the head's left, falling
        xl = x - HEAD_RX * s * 0.9
        stem = box(xl, yh - STEM_LEN_S * s, xl + w, yh)
    return unary_union([head, stem]), (stem.bounds[0], stem.bounds[2], stem.bounds[1], stem.bounds[3])


def note_shape(ch, s):
    """Outline in y-UP units, x centred on the ink."""
    if ch == "W":  # beamed eighth pair, G4 G4, stems up
        gap = BEAM_GAP_S * s
        n1, st1 = _note(0, s, True, -gap / 2)
        n2, st2 = _note(0, s, True, gap / 2)
        top = st1[3]
        beam = box(st1[0], top - STEM_S * 1.2 * s, st2[1], top)
        g = unary_union([n1, n2, beam])
    elif ch == "X":  # beamed eighth pair, F5 F5, stems down
        gap = BEAM_GAP_S * s
        n1, st1 = _note(6, s, False, -gap / 2)
        n2, st2 = _note(6, s, False, gap / 2)
        bot = st1[2]
        beam = box(st1[0], bot, st2[1], bot + STEM_S * 1.2 * s)
        g = unary_union([n1, n2, beam])
    elif ch == "|":  # bar line, bottom staff line to top
        g = box(-BAR_S * s / 2, (BASE_S - 1) * s, BAR_S * s / 2, (BASE_S + 3) * s)
    else:
        g, _st = _note(STEPS[ch], s)
    b = g.bounds
    return affinity.translate(g, -(b[0] + b[2]) / 2, 0).buffer(0)


class MusicFont:
    """Stand-in for a PIL font at `size` px (cap height size * CAP_RATIO)."""

    def __init__(self, size, ppm=5.0):
        self.size = size
        self.cap = size * CAP_RATIO
        self.ppm = ppm
        self._cache = {}

    def getbbox(self, text):
        return (0, -self.cap, self.getlength(text), 0)

    def getlength(self, text):
        s = self.cap / CAP_S
        return sum((self.glyph(c).bounds[2] - self.glyph(c).bounds[0]) + 2 * SIDE_S * s
                   if c in NOTES else 0.6 * self.cap for c in text)

    def etch(self, ch):
        """The note itself, in glyph_local's frame (x centred, baseline y=0,
        y DOWN): etched on its piece."""
        key = ("etch", ch)
        if key not in self._cache:
            g = note_shape(ch if ch in NOTES else "G", self.cap / CAP_S)
            self._cache[key] = affinity.scale(g, 1.0, -1.0, origin=(0, 0))
        return self._cache[key]

    def glyph(self, ch):
        """The CUT piece: the note's convex hull (Alex: fine to fill the
        space between the stems and under the beam -- the etched note shows
        the shape, and the hull has no thin necks), same frame as etch()."""
        if ch not in self._cache:
            self._cache[ch] = self.etch(ch).convex_hull
        return self._cache[ch]


def specimen(out, text="WAGCB WAGDC WHECBA XECDC", cap_mm=26.0, ppm=8):
    """Draw the notes on their staff (sanity check)."""
    from PIL import Image, ImageDraw

    f = MusicFont(cap_mm * ppm / CAP_RATIO, ppm)
    cap = f.cap
    W = int(f.getlength(text.replace(" ", "")) + 40 * ppm)
    H = int(cap * 1.6)
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    base = H - 0.2 * cap
    for h in staff_heights(cap):
        d.line([(0, base - h), (W, base - h)], fill=(120, 120, 120), width=2)
    x = 20 * ppm
    for ch in text:
        if ch == " ":
            x += 0.6 * cap
            continue
        g = affinity.translate(f.glyph(ch), x + f.getlength(ch) / 2, base)
        d.polygon(list(g.exterior.coords), fill=(200, 60, 60), outline=(0, 0, 0))
        x += f.getlength(ch)
    img.save(out)
    return out


if __name__ == "__main__":
    import sys

    print(specimen(sys.argv[1] if len(sys.argv) > 1 else "music_specimen.png"))
