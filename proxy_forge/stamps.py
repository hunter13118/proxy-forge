"""Rubber stamps: a deck-list line that ends `| stamp: A` (or `core`, or any 1-3 letters) gets an ink stamp printed over the bottom-left corner of its card.

`core` is a nucleus icon (a solid core inside two rings); anything else is its letters in a double ring. Each mark has its own ink (core red, A blue, B green, C purple, others grey), is
turned a little off square, and is worn the way a real stamp is: speckled holes, uneven ink. It sits in the card's very corner, on the dark border and the frame's bottom strip and clear of the
rules text, so its ink is laid on as it is (a light ink: multiplied into the black border it would not show). The wear is drawn from the card's own key, so the same card always gets the same
stamp (a reprint matches the first print).
"""
from __future__ import annotations

import math
import random

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

INK = {"core": (232, 62, 74), "a": (92, 152, 255), "b": (66, 204, 122), "c": (196, 124, 244)}
OTHER = (190, 190, 200)
DIAMETER = 0.072                                                                      # of the card's width
INSET = (0.006, 0.006)                                                                # from the card's left and bottom edges, of its width: the absolute corner
TURN = 11                                                                             # degrees, counter-clockwise
SS = 3                                                                                # drawn this many times larger, then reduced
_FONTS = ["beleren.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"]


def ink_of(mark: str) -> tuple[int, int, int]:
    return INK.get(mark.strip().lower(), OTHER)


def _font(px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    from . import render
    for name in _FONTS:
        for base in (render.PROJECT_FONTS, None):
            try:
                return ImageFont.truetype(str(base / name) if base else name, px)
            except OSError:
                continue
    return ImageFont.load_default()


def _shape(mark: str, d: int) -> Image.Image:
    """The stamp's solid shape as an "L" mask, d x d."""
    m = Image.new("L", (d, d), 0)
    g = ImageDraw.Draw(m)
    c, r = d / 2, d / 2 - d * 0.02
    w = max(3, round(d * 0.1))
    g.ellipse([c - r, c - r, c + r, c + r], outline=255, width=w)                                 # the outer ring
    r2 = r - w * 1.9
    g.ellipse([c - r2, c - r2, c + r2, c + r2], outline=255, width=max(2, round(w * 0.45)))        # the thin inner ring
    if mark.strip().lower() == "core":
        rc = r2 * 0.4
        g.ellipse([c - rc, c - rc, c + rc, c + rc], fill=255)                                     # the nucleus
        rr = r2 * 0.68
        g.ellipse([c - rr, c - rr, c + rr, c + rr], outline=255, width=max(2, round(w * 0.5)))    # the shell around it
        for a in (45, 135, 225, 315):                                                             # four short spokes from the shell to the inner ring
            x, y = math.cos(math.radians(a)), math.sin(math.radians(a))
            g.line([c + x * rr, c + y * rr, c + x * r2 * 0.97, c + y * r2 * 0.97], fill=255, width=max(3, round(w * 0.7)))
        return m
    text = mark.strip()[:3].upper() or "?"
    size = int(r2 * (2.2 if len(text) == 1 else 1.55 if len(text) == 2 else 1.1))
    f = _font(size)
    box = g.textbbox((0, 0), text, font=f)
    g.text((c - (box[0] + box[2]) / 2, c - (box[1] + box[3]) / 2), text, font=f, fill=255)
    return m


def _worn(alpha: Image.Image, rng: random.Random) -> Image.Image:
    """Speckled holes and uneven ink, as from a stamp pressed on a card."""
    w, h = alpha.size
    noise = Image.frombytes("L", (w, h), bytes(rng.getrandbits(8) for _ in range(w * h))).filter(ImageFilter.GaussianBlur(SS * 0.7))
    hist, seen, cut = noise.histogram(), 0, 0
    for v, n in enumerate(hist):                                                                  # the value below which one point in ten lies
        seen += n
        if seen >= w * h * 0.035:
            cut = v
            break
    holes = noise.point(lambda v: 0 if v < cut else 255 if v > cut + 3 else (v - cut) * 85)       # blurred noise, hard-edged: about one point in thirty is bare
    blot = Image.frombytes("L", (w // 24 + 1, h // 24 + 1), bytes(rng.getrandbits(8) for _ in range((w // 24 + 1) * (h // 24 + 1)))).resize((w, h), Image.BICUBIC)
    blot = blot.point(lambda v: 205 + v // 5)                                                     # the ink density drifts between 80% and 100%
    out = ImageChops.multiply(ImageChops.multiply(alpha, holes), blot)
    return out.filter(ImageFilter.GaussianBlur(SS * 0.35))                                       # a soft edge, as ink bleeds


def stamp_layer(mark: str, width: int, seed: str = "") -> Image.Image:
    """The stamp as an "L" alpha picture the size of its own box (the diameter of its ring, a little more once turned)."""
    d = max(24, round(width * DIAMETER))
    big = _shape(mark, d * SS)
    rng = random.Random(f"{seed}|{mark.strip().lower()}")
    big = _worn(big, rng)
    big = big.rotate(TURN + rng.uniform(-3, 3), resample=Image.BICUBIC, expand=True)
    return big.resize((round(big.width / SS), round(big.height / SS)), Image.LANCZOS)


def stamp_card(card: Image.Image, mark: str, seed: str = "") -> Image.Image:
    """The card with the stamp inked over its bottom-left corner. A new RGB picture; the card is not changed."""
    mark = (mark or "").strip()
    if not mark:
        return card
    out = card.convert("RGB")
    a = stamp_layer(mark, out.width, seed)
    x, y = round(out.width * INSET[0]), out.height - round(out.width * INSET[1]) - a.height
    box = (x, y, x + a.width, y + a.height)
    under = Image.new("RGB", (a.width, a.height))
    out.paste(Image.new("RGB", under.size, ink_of(mark)), box, a.point(lambda v: round(v * 0.94)))
    return out
