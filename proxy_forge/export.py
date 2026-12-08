"""Print output: cards packed onto PDF sheets (A4 or US Letter, 300 dpi, exact physical size) with cut marks in the margins, or a ZIP of the card pictures.

Packing: `best_layout` tries the card upright and turned 90 degrees and keeps whichever puts more cards on the page inside the printer-safe margin. With cards touching (no gap) one set of straight cuts separates them, so nothing is wasted between cards. On A4 that is 3 x 3 = 9 per sheet whatever the margin: the page area allows at most 11 and the leftover strips (about 20 x 30 mm) are too small for another card.
"""
from __future__ import annotations

import io
import math
import zipfile
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps, ImageStat

DPI = 300
MM = 25.4
PAPER_MM = {"letter": (215.9, 279.4), "a4": (210.0, 297.0)}
CARD_MM = {"mtg": (63.0, 88.0), "inch": (63.5, 88.9)}       # real Magic card, or the 2.5 x 3.5 in the card pictures are drawn at
PAPER = {name: (round(w / MM * DPI), round(h / MM * DPI)) for name, (w, h) in PAPER_MM.items()}          # px at 300 dpi: letter 2550x3300, a4 2480x3508
BASICS = {"plains", "island", "swamp", "mountain", "forest", "wastes"}


def _px(mm: float) -> int:
    return round(mm / MM * DPI)


def is_basic_land(name: str) -> bool:
    n = name.lower().removeprefix("snow-covered ").strip()
    return n in BASICS


@dataclass(frozen=True)
class Layout:
    page: tuple[int, int]                 # px
    card: tuple[int, int]                 # px as placed on the page (already turned when `turned`)
    cols: int
    rows: int
    turned: bool                          # cards are rotated 90 degrees on the page
    gap: int                              # px between cards across (0: they share cut lines); also between rows unless `gap_y` is set
    origin: tuple[int, int]               # top-left of the card block, centred on the page
    gap_y: int = -1                       # px between rows when it differs from `gap` (the die layout); -1: same as `gap`

    @property
    def gy(self) -> int:
        return self.gap if self.gap_y < 0 else self.gap_y

    @property
    def per_page(self) -> int:
        return self.cols * self.rows

    def cell(self, n: int) -> tuple[int, int]:
        return self.origin[0] + (n % self.cols) * (self.card[0] + self.gap), self.origin[1] + (n // self.cols) * (self.card[1] + self.gy)


# The die press ("cutter"): a steel-rule die that cuts 8 cards, lying down, in 2 columns x 4 rows out of one US Letter sheet. The numbers are measured from a scan of a test cut
# (every card cut out of a sheet, the holes scanned against black): the scan was tilted 1.39 degrees, which is taken out; the 8 cutouts then fit one rigid grid to within 0.16 mm
# (centres 96.31 mm apart across, 66.41 mm down) and each is 89.1 x 63.4 mm, a hair bigger than the 88.9 x 63.5 mm (3.5 x 2.5 in) picture, so the pictures keep a bleed.
# The grid is centred on the page, so the sheet can be lined up with the die from its own edges; `dx` / `dy` (the "Shift" boxes) move it if the die sits a little off.
DIES = {"letter8": {"paper": "letter", "cols": 2, "rows": 4, "card_mm": (88.9, 63.5), "pitch_mm": (96.31, 66.41), "label": "Die press, 8 per US Letter sheet"}}


def die_layout(die: str, paper: str = "letter") -> Layout:
    """The fixed arrangement a die cuts: cards lying down, the block centred on the page. Raises ValueError for another paper size or an unknown die."""
    spec = DIES.get(die)
    if spec is None:
        raise ValueError(f"unknown die {die!r}")
    if paper != spec["paper"]:
        raise ValueError(f"the {spec['label']} die is made for {spec['paper'].upper()} paper")
    pw, ph = PAPER[paper]
    cw, ch = (_px(v) for v in spec["card_mm"])
    px, py = (_px(v) for v in spec["pitch_mm"])
    cols, rows = spec["cols"], spec["rows"]
    gx, gy = px - cw, py - ch
    ox, oy = (pw - (cols * cw + (cols - 1) * gx)) // 2, (ph - (rows * ch + (rows - 1) * gy)) // 2
    return Layout((pw, ph), (cw, ch), cols, rows, True, gx, (ox, oy), gy)


def best_layout(paper: str = "letter", size: str = "mtg", margin_mm: float = 5.0, gap_mm: float = 0.0, turn: str = "auto", die: str = "") -> Layout:
    """The arrangement with the most cards per page. `margin_mm` is the blank border the printer cannot reach; `turn` is auto | never | always.
    `die` (a key of `DIES`) replaces all of that with the arrangement of a cutting die: its card size, spacing and turn, centred on the page."""
    if die:
        return die_layout(die, paper)
    pw, ph = PAPER.get(paper, PAPER["letter"])
    cw, ch = (_px(v) for v in CARD_MM.get(size, CARD_MM["mtg"]))
    m, gap = _px(margin_mm), _px(gap_mm)
    best = None
    for turned in ((False, True) if turn == "auto" else (turn == "always",)):
        w, h = (ch, cw) if turned else (cw, ch)
        cols, rows = (pw - 2 * m + gap) // (w + gap), (ph - 2 * m + gap) // (h + gap)
        if cols < 1 or rows < 1:
            continue
        if best is None or cols * rows > best[0] * best[1]:
            best = (cols, rows, turned, w, h)
    if best is None:
        raise ValueError("a card does not fit on the page inside that margin")
    cols, rows, turned, w, h = best
    ox, oy = (pw - (cols * w + (cols - 1) * gap)) // 2, (ph - (rows * h + (rows - 1) * gap)) // 2
    return Layout((pw, ph), (w, h), cols, rows, turned, gap, (ox, oy))


DASH, GAP, MARK_W, MARK_INK = 20, 12, 3, "#6b6b6b"                  # px at 300 dpi: 1.7 mm dashes, 1 mm gaps, 0.25 mm wide, mid grey: a guide to cut by that is quiet on a trimmed card (the old 0.17 mm light ticks vanished in some printers)


def _dashed(d: ImageDraw.ImageDraw, p0: tuple[int, int], p1: tuple[int, int], ink: str = MARK_INK, width: int = MARK_W, halo: bool = False) -> None:
    """A dashed straight line (horizontal or vertical), starting with a dash at p0. `halo`: a thin white edge under each dash, so it shows over a picture too."""
    (x0, y0), (x1, y1) = p0, p1
    length = abs(x1 - x0) + abs(y1 - y0)
    dx, dy = (0 if x1 == x0 else (1 if x1 > x0 else -1)), (0 if y1 == y0 else (1 if y1 > y0 else -1))
    t = 0
    while t < length:
        e = min(t + DASH, length)
        if halo:
            d.line((x0 + dx * t, y0 + dy * t, x0 + dx * e, y0 + dy * e), fill="white", width=width + 4)
        d.line((x0 + dx * t, y0 + dy * t, x0 + dx * e, y0 + dy * e), fill=ink, width=width)
        t += DASH + GAP


def _cut_marks(d: ImageDraw.ImageDraw, lay: Layout, ink: str = MARK_INK, width: int = MARK_W, halo: bool = False) -> None:
    """Dashed guide lines at every card edge, from just outside the card block all the way to the edge of the page (a printer clips what it cannot reach)."""
    pw, ph = lay.page
    (ox, oy), (cw, ch), g, gy = lay.origin, lay.card, lay.gap, lay.gy
    right, bottom = ox + lay.cols * cw + (lay.cols - 1) * g, oy + lay.rows * ch + (lay.rows - 1) * gy
    xs = sorted({ox + i * (cw + g) + off for i in range(lay.cols) for off in (0, cw)})
    ys = sorted({oy + j * (ch + gy) + off for j in range(lay.rows) for off in (0, ch)})
    off = _px(0.7)
    for x in xs:
        if oy - off > 4:
            _dashed(d, (x, oy - off), (x, 0), ink, width, halo)                              # drawn from the cards outward, so the dash nearest the card is whole
        if bottom + off < ph - 4:
            _dashed(d, (x, bottom + off), (x, ph - 1), ink, width, halo)
    for y in ys:
        if ox - off > 4:
            _dashed(d, (ox - off, y), (0, y), ink, width, halo)
        if right + off < pw - 4:
            _dashed(d, (right + off, y), (pw - 1, y), ink, width, halo)


def _grid_guides(d: ImageDraw.ImageDraw, lay: Layout) -> None:
    """Dashed guides inside the card block (`_cut_marks` only reach outside it), so the cut lines run through the whole grid. With a gap between the cards: along every card
    edge in the white space next to it, or as one line down the middle when the gap is too narrow for two. With touching cards: one line down each shared edge, over the
    pictures. Drawn last, as an overlay."""
    (ox, oy), (cw, ch) = lay.origin, lay.card
    bw, bh = lay.cols * cw + (lay.cols - 1) * lay.gap, lay.rows * ch + (lay.rows - 1) * lay.gy
    half = MARK_W // 2

    def centres(start: int, size: int, n: int, g: int) -> list[int]:
        out = []
        for i in range(n):
            lo = start + i * (size + g)
            hi = lo + size
            if g <= 0:                                                      # touching: one line on each shared edge
                if i > 0:
                    out.append(lo)
                continue
            if g < 3 * MARK_W:                                              # one line in the middle of a narrow gap
                if i < n - 1:
                    out.append(hi + g // 2)
                continue
            if i > 0:
                out.append(lo - 1 - half)                                   # just outside this card's left / top edge
            if i < n - 1:
                out.append(hi + half)                                       # just outside its right / bottom edge
        return out
    for x in centres(ox, cw, lay.cols, lay.gap):
        _dashed(d, (x, oy), (x, oy + bh))
    for y in centres(oy, ch, lay.rows, lay.gy):
        _dashed(d, (ox, y), (ox + bw, y))


def _die_guides(d: ImageDraw.ImageDraw, lay: Layout, margin_px: int) -> None:
    """Guides for lining the die up with a printed sheet, drawn only OUTSIDE the cards (so no card ever carries a mark): the dashed line of every card edge run out to the very
    edge of the page (black, with a thin white edge so it shows over the bleed picture), and across the column gap a short stub of every horizontal cut line, 1 mm clear of each card
    (the gap between the rows is too narrow for anything). The block is centred on the sheet, so the die's cuts are to be laid along these lines."""
    w, h = lay.card
    clear = _px(1.0)
    _cut_marks(d, lay, "black", 4, True)
    if lay.gap - 2 * clear < _px(1.0):
        return
    for n in range(lay.per_page):
        x, y = lay.cell(n)
        c = n % lay.cols
        if c == lay.cols - 1:
            continue                                                        # one stub across each gap: from this card's right edge to the next card's left edge
        x0, x1 = x + w + clear, x + w + lay.gap - clear
        for ey in (y, y + h):
            d.line((x0, ey, x1, ey), fill=(255, 255, 255), width=8)
            d.line((x0, ey, x1, ey), fill=(0, 0, 0), width=4)


def _place(page: Image.Image, pic: Image.Image, lay: Layout, cell: tuple[int, int], bleed_px: int, margin_px: int, shift: tuple[int, int] = (0, 0)) -> None:
    """Paste a card picture into its slot, with the bleed its slot allows (`_bleed_amounts`) running out past the cut."""
    amounts = _bleed_amounts(lay, cell, bleed_px, margin_px)
    l = t = 0
    if any(amounts):
        pic, (l, t) = _bleed(pic, amounts)
    page.paste(pic, (cell[0] - l + shift[0], cell[1] - t + shift[1]))


def sheets(images: list[Path], paper: str = "letter", size: str = "mtg", margin_mm: float = 5.0, gap_mm: float = 0.0, turn: str = "auto", marks: bool = True,
           bleed_mm: float = 0.0, die: str = "") -> list[Image.Image]:
    """Fronts-only sheets. `bleed_mm` is how far each card's picture runs past its cut where the cut meets white space (see `_bleed_amounts`); 0 for none."""
    lay = best_layout(paper, size, margin_mm, gap_mm, turn, die)
    cw, ch = (lay.card[1], lay.card[0]) if lay.turned else lay.card
    bl, mg = _px(bleed_mm), _px(margin_mm)
    guides, marks = bool(die) and marks, marks and not die                   # a die does the cutting: no dashed lines (they would sit in the bleed), but millimetre guides outside the cards
    pages, cache = [], {}
    for start in range(0, len(images), lay.per_page):
        page = Image.new("RGB", lay.page, "white")
        for n, p in enumerate(images[start:start + lay.per_page]):
            if p not in cache:                                              # a card printed 4 times is opened and resized once
                with Image.open(p) as im:
                    c = im.convert("RGB")
                    c = c if c.size == (cw, ch) else c.resize((cw, ch), Image.LANCZOS)
                    cache[p] = c.rotate(90, expand=True) if lay.turned else c
            _place(page, cache[p], lay, lay.cell(n), bl, mg)
        if marks:                                                           # an overlay: drawn last, over the pictures and their bleed, through the whole grid
            _cut_marks(ImageDraw.Draw(page), lay)
            _grid_guides(ImageDraw.Draw(page), lay)
        if guides:
            _die_guides(ImageDraw.Draw(page), lay, mg)
        pages.append(page)
    return pages


def pages_needed(count: int, paper: str = "letter", **kw) -> int:
    return math.ceil(count / best_layout(paper, **kw).per_page)


def pdf_bytes(images: list[Path], paper: str = "letter", **kw) -> bytes:
    pages = sheets(images, paper, **kw)
    if not pages:
        raise ValueError("no cards to print")
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", resolution=float(DPI), quality=95, subsampling=0, save_all=True, append_images=pages[1:])
    return buf.getvalue()


def zip_bytes(named: list[tuple[str, Path]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for name, p in named:
            z.write(p, name)
    return buf.getvalue()


BLEED_PX = 36                                                          # 1/8 in at 300 dpi: what print shops (MPC and others) ask for


def with_bleed(card: Image.Image, px: int = BLEED_PX, mirror: bool = False) -> Image.Image:
    """The card on a canvas `px` larger on every side (750x1050 -> 822x1122). Bordered cards: the border colour runs on past the cut line. Borderless and full-art cards (`mirror`): the
    outer `px` of the picture is mirrored outward, so the art continues through the cut and no thin edge shows after trimming."""
    from PIL import ImageOps
    w, h = card.size
    card = card.convert("RGB")
    if mirror:
        out = Image.new("RGB", (w + 2 * px, h + 2 * px))
        out.paste(card, (px, px))
        out.paste(ImageOps.mirror(card.crop((0, 0, px, h))), (0, px))
        out.paste(ImageOps.mirror(card.crop((w - px, 0, w, h))), (w + px, px))
        out.paste(ImageOps.flip(card.crop((0, 0, w, px))), (px, 0))
        out.paste(ImageOps.flip(card.crop((0, h - px, w, h))), (px, h + px))
        for cx, cy, box in ((0, 0, (0, 0, px, px)), (w + px, 0, (w - px, 0, w, px)), (0, h + px, (0, h - px, px, h)), (w + px, h + px, (w - px, h - px, w, h))):
            out.paste(ImageOps.flip(ImageOps.mirror(card.crop(box))), (cx, cy))
        return out
    ring = [card.getpixel((x, y)) for x in range(8, w - 8, 12) for y in (3, 6, h - 4, h - 7)] + [card.getpixel((x, y)) for y in range(8, h - 8, 12) for x in (3, 6, w - 4, w - 7)]
    colour = tuple(sorted(c[i] for c in ring)[len(ring) // 2] for i in range(3))
    out = Image.new("RGB", (w + 2 * px, h + 2 * px), colour)
    out.paste(card, (px, px))
    return out


def zip_images(named: list[tuple[str, Image.Image]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for name, im in named:
            b = io.BytesIO()
            im.save(b, "PNG", dpi=(300, 300))
            z.writestr(name, b.getvalue())
    return buf.getvalue()


# ------------------------------------------------------------------------------------------------------------------------------------------------------- two-sided printing
#
# The one rule: a back must sit exactly behind its front. Flipping the sheet mirrors it, so on the back page a card's slot is the front slot mirrored across the flip axis, and the
# back picture is turned so that its top edge is the same physical edge as the front's:
#   flip on the LONG edge (like turning a book page; portrait paper): columns mirror, left <-> right. An upright front -> an upright back; a front turned 90 (top edge to the page's left) -> back
#                                                                      turned the other way (top edge to the page's right).
#   flip on the SHORT edge (like a notepad flipped up): rows mirror, top <-> bottom. An upright front -> a back turned 180; a turned front -> a back turned the same way.
# Pages are "as read": the printer's duplex setting (or you, turning the sheet over) does the physical flip, so the PDF does not mirror pictures, it only moves and turns them.

FLIPS = ("long", "short")


def back_cell(lay: Layout, n: int, flip: str, dx: int = 0, dy: int = 0) -> tuple[int, int]:
    """Where the back of the card in front slot `n` goes: the front slot mirrored across the flip axis, plus the owner's alignment shift (px)."""
    x, y = lay.cell(n)
    w, h = lay.card
    pw, ph = lay.page
    return ((pw - x - w, y) if flip == "long" else (x, ph - y - h))[0] + dx, ((pw - x - w, y) if flip == "long" else (x, ph - y - h))[1] + dy


def back_angle(lay: Layout, flip: str) -> int:
    """PIL rotation (counter-clockwise degrees) of an upright back picture so its top edge lines up with the front's top edge after the flip."""
    if flip == "long":
        return 270 if lay.turned else 0
    return 90 if lay.turned else 180


BLEED_MM = 5.0                                                         # how far a card's picture runs past its cut, where the cut meets white space


def block_room(lay: Layout, margin_px: int) -> tuple[int, int, int, int]:
    """Room between the card block and the printer's limit (left, top, right, bottom), px: how far a bleed on the outside of the block can run and still be printed."""
    pw, ph = lay.page
    w, h = lay.card
    ox, oy = lay.origin
    bw, bh = lay.cols * w + (lay.cols - 1) * lay.gap, lay.rows * h + (lay.rows - 1) * lay.gy
    return (max(ox - margin_px, 0), max(oy - margin_px, 0), max(pw - (ox + bw) - margin_px, 0), max(ph - (oy + bh) - margin_px, 0))


def _bleed_amounts(lay: Layout, cell: tuple[int, int], bleed_px: int, margin_px: int = 0) -> tuple[int, int, int, int]:
    """How far the picture runs past the cut on each side (left, top, right, bottom), px. A side on the outside of the card block gets the full bleed, but no more than
    the printer can reach (`margin_px` is the blank border it cannot print: bleed past that would be lost). A side facing a neighbour across the gap gets half the gap
    at most: the two neighbours' bleeds meet in the middle of the gap and never overlap, and a cut that wanders into the white space is still covered. A side touching
    a neighbour (no gap) gets none. A mirrored slot stays on the block, a pixel or so either way, hence the tolerance."""
    x, y = cell
    w, h = lay.card
    ox, oy = lay.origin
    bw, bh = lay.cols * w + (lay.cols - 1) * lay.gap, lay.rows * h + (lay.rows - 1) * lay.gy
    pw, ph = lay.page
    tol = 2

    def side(outer: bool, room: int, gap: int) -> int:
        return min(bleed_px, max(room, 0)) if outer else min(bleed_px, (gap + 1) // 2)   # gap 0 -> 0: a touching side; an odd gap overlaps by a pixel, so no white seam is left
    return (side(abs(x - ox) <= tol, x - margin_px, lay.gap), side(abs(y - oy) <= tol, y - margin_px, lay.gy),
            side(abs(x + w - (ox + bw)) <= tol, pw - (x + w) - margin_px, lay.gap), side(abs(y + h - (oy + bh)) <= tol, ph - (y + h) - margin_px, lay.gy))


def _bleed(pic: Image.Image, amounts: tuple[int, int, int, int]) -> tuple[Image.Image, tuple[int, int]]:
    """The picture with extra image on each side (`amounts`, px), continued by mirroring its edge (so the pattern runs on past the cut). Returns the new picture and
    the (left, top) offset of the original inside it."""
    l, t, r, b = amounts
    w, h = pic.size
    out = Image.new("RGB", (w + l + r, h + t + b))
    out.paste(pic, (l, t))
    if l:
        out.paste(ImageOps.mirror(pic.crop((0, 0, l, h))), (0, t))
    if r:
        out.paste(ImageOps.mirror(pic.crop((w - r, 0, w, h))), (l + w, t))
    W, H = out.size
    if t:                                                                   # top and bottom run the full width, so the corners follow the side strips
        out.paste(ImageOps.flip(out.crop((0, t, W, 2 * t))), (0, 0))
    if b:
        out.paste(ImageOps.flip(out.crop((0, t + h - b, W, t + h))), (0, t + h))
    # an outer edge that is a plain border (a black-bordered card) is carried on as that colour: a mirror would show a ghost of the frame just inside the border
    cl, ct, cr, cb = (edge_colour(pic, s) if a else None for s, a in zip(("left", "top", "right", "bottom"), amounts))
    d = ImageDraw.Draw(out)
    for c, box in ((cl, (0, t, l - 1, t + h - 1)), (cr, (l + w, t, W - 1, t + h - 1)), (ct, (l, 0, l + w - 1, t - 1)), (cb, (l, t + h, l + w - 1, H - 1))):
        if c is not None:
            d.rectangle(box, fill=c)
    for c, ok, box in ((ct, cl, (0, 0, l - 1, t - 1)), (ct, cr, (l + w, 0, W - 1, t - 1)), (cb, cl, (0, t + h, l - 1, H - 1)), (cb, cr, (l + w, t + h, W - 1, H - 1))):
        if c is not None and ok is not None:                                # a corner is solid only when both of its sides are
            d.rectangle(box, fill=c)
    return out, (l, t)


EDGE_RING, EDGE_SKIP, EDGE_SPREAD = 6, 40, 10                           # px of the outermost edge looked at, px left out at each end (the corners), largest spread of colour that still counts as plain


def edge_colour(pic: Image.Image, side: str) -> tuple[int, int, int] | None:
    """The colour of a picture's outermost edge on `side` when it is plain (a solid border), else None."""
    w, h = pic.size
    k, m = EDGE_RING, EDGE_SKIP
    box = {"left": (0, m, k, h - m), "right": (w - k, m, w, h - m), "top": (m, 0, w - m, k), "bottom": (m, h - k, w - m, h)}[side]
    st = ImageStat.Stat(pic.crop(box))
    return tuple(int(v) for v in st.median) if max(st.stddev) <= EDGE_SPREAD else None


def duplex_pages(pairs: list[tuple[Path, Path | None]], paper: str = "letter", size: str = "mtg", margin_mm: float = 5.0, gap_mm: float = 0.0, turn: str = "auto", marks: bool = True,
                 flip: str = "long", dx_mm: float = 0.0, dy_mm: float = 0.0, bleed_mm: float = BLEED_MM, die: str = "") -> tuple[list[Image.Image], list[Image.Image]]:
    """(front pages, back pages), page i of each belonging to the same sheet. `pairs` is (front picture, back picture or None).
    Fronts and backs alike get `bleed_mm` of extra picture past the cut where the cut meets white space (the outside of the card block, or a gap), so a slightly off cut still
    leaves no white edge; never more than the printer can reach (the margin is its blank border); facing a gap, half the gap; touching, nothing (see `_bleed_amounts`).
    `bleed_mm=0` turns it off."""
    if flip not in FLIPS:
        raise ValueError("flip must be long or short")
    lay = best_layout(paper, size, margin_mm, gap_mm, turn, die)
    guides, marks = bool(die) and marks, marks and not die
    cw, ch = (lay.card[1], lay.card[0]) if lay.turned else lay.card
    dx, dy = _px(dx_mm), _px(dy_mm)
    bl, mg = _px(bleed_mm), _px(margin_mm)
    cache: dict = {}

    def get(p: Path, angle: int) -> Image.Image:
        if (p, angle) not in cache:
            with Image.open(p) as im:
                c = im.convert("RGB")
                c = c if c.size == (cw, ch) else c.resize((cw, ch), Image.LANCZOS)
                cache[(p, angle)] = c.rotate(angle, expand=True) if angle else c
        return cache[(p, angle)]
    fronts, backs = [], []
    for start in range(0, len(pairs), lay.per_page):
        fp, bp = Image.new("RGB", lay.page, "white"), Image.new("RGB", lay.page, "white")
        for n, (front, back) in enumerate(pairs[start:start + lay.per_page]):
            _place(fp, get(front, 90 if lay.turned else 0), lay, lay.cell(n), bl, mg)
            if back is not None:
                _place(bp, get(back, back_angle(lay, flip)), lay, back_cell(lay, n, flip), bl, mg, (dx, dy))
        if marks:                                                           # an overlay: drawn last, over the pictures and their bleed
            _cut_marks(ImageDraw.Draw(fp), lay)
            _grid_guides(ImageDraw.Draw(fp), lay)                           # the front is cut by: lines through the whole grid
            _cut_marks(ImageDraw.Draw(bp), lay)                             # the back only gets the lines out in the margin: a line inside the grid would show on every card back
        if guides:                                                          # the same millimetre guides on both pages: the die sits over the sheet the same way up on either side
            _die_guides(ImageDraw.Draw(fp), lay, mg)
            _die_guides(ImageDraw.Draw(bp), lay, mg)
        fronts.append(fp)
        backs.append(bp)
    return fronts, backs


def duplex_order(fronts: list[Image.Image], backs: list[Image.Image], mode: str, part: str = "all", reverse_backs: bool = False) -> list[Image.Image]:
    """The page order of the PDF.
    auto   : front 1, back 1, front 2, back 2 ...  (the printer prints both sides of each sheet itself: set 2-sided printing to the same flip edge)
    manual : all fronts, then all backs  (print the fronts, put the stack back in, print the backs; `reverse_backs` for printers that stack their output in the opposite order)
    `part` (manual only) gives just the fronts or just the backs, to save as two PDFs."""
    if mode == "auto":
        return [p for pair in zip(fronts, backs) for p in pair]
    if mode != "manual":
        return fronts
    b = backs[::-1] if reverse_backs else backs
    return fronts if part == "fronts" else b if part == "backs" else fronts + b


def pages_pdf(pages: list[Image.Image]) -> bytes:
    if not pages:
        raise ValueError("no cards to print")
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", resolution=float(DPI), quality=95, subsampling=0, save_all=True, append_images=pages[1:])
    return buf.getvalue()


def _die_test_card(n: int, side: str, paper: str, flip: str, dx_mm: float, dy_mm: float, edges: tuple[float, float, float, float] | None = None) -> Image.Image:
    """One slot of the die test sheet, drawn as a 750 x 1050 card (top edge up), black on the front and blue on the back. Everything is symmetric about the card's centre, so
    held to the light the front and back marks lie on each other when the back is exactly behind the front, and any offset reads straight off the rulers:
    rings 1 to 5 mm inside the edge (count the rings a cut leaves or removes on each side), millimetre rulers across and down through the centre (10 mm ticks numbered),
    a circle and crosses at the centre and the four corners, and a TOP arrow (which must lie on the same edge on both sides)."""
    from . import render
    front = side == "front"
    ink, bg = ("black", "white") if front else ("#1f4fd0", "#eef3ff")
    W, H = 750, 1050
    ppm = DPI / MM
    cx, cy = W // 2, H // 2
    im = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(im)
    for k in range(1, 6):
        i = round(k * ppm)
        d.rectangle((i, i, W - 1 - i, H - 1 - i), outline=ink, width=4 if k == 5 else 2)
    small, mid, big, huge = render.font({}, "body", 25), render.font({}, "body", 34), render.font({}, "title", 80), render.font({}, "title", 190)
    for k in range(-31, 32):                                                # across the card: 1 mm ticks, longer at 5 mm, longest and numbered at 10 mm
        x, ln = cx + round(k * ppm), 38 if k % 10 == 0 else 22 if k % 5 == 0 else 10
        d.line((x, cy - ln, x, cy + ln), fill=ink, width=2)
        if k and k % 10 == 0:
            d.text((x, cy + 56), str(abs(k)), font=small, fill=ink, anchor="mm")
    for k in range(-44, 45):                                                # down the card
        y, ln = cy + round(k * ppm), 38 if k % 10 == 0 else 22 if k % 5 == 0 else 10
        d.line((cx - ln, y, cx + ln, y), fill=ink, width=2)
        if k and k % 10 == 0:
            d.text((cx + 58, y), str(abs(k)), font=small, fill=ink, anchor="mm")
    d.line((cx - round(31.75 * ppm), cy, cx + round(31.75 * ppm), cy), fill=ink, width=2)
    d.line((cx, cy - round(44.45 * ppm), cx, cy + round(44.45 * ppm)), fill=ink, width=2)
    for r in (5, 10):
        d.ellipse((cx - r * ppm, cy - r * ppm, cx + r * ppm, cy + r * ppm), outline=ink, width=2)
    arm = round(4 * ppm)
    for px, py in ((10, 10), (W / ppm - 10, 10), (10, H / ppm - 10), (W / ppm - 10, H / ppm - 10)):      # corner crosses, 10 mm in: they also show a printer that stretches the page
        x, y = round(px * ppm), round(py * ppm)
        d.line((x - arm, y, x + arm, y), fill=ink, width=2)
        d.line((x, y - arm, x, y + arm), fill=ink, width=2)
        d.ellipse((x - 2 * ppm, y - 2 * ppm, x + 2 * ppm, y + 2 * ppm), outline=ink, width=2)
    d.polygon([(cx - 90, 100), (cx - 130, 150), (cx - 50, 150)], fill=ink)    # TOP arrow: the same card edge on both sides
    d.text((cx - 90, 180), "TOP", font=mid, fill=ink, anchor="mm")
    d.text((cx - 45, 270), side.upper(), font=big, fill=ink, anchor="rm")
    d.text((cx - 45, 700), str(n + 1), font=huge, fill=ink, anchor="rm")                     # the slot number, big: the same on a card's front and on its back
    lines = [f"flip: {flip} edge"] + ([] if front else [f"shift {dx_mm:+.1f} right", f"{dy_mm:+.1f} down (mm)"])
    d.multiline_text((cx - 45, 312), "\n".join(lines), font=small, fill=ink, anchor="ra", align="right", spacing=4)
    if edges:                                                               # how far each cut edge of this slot is from the sheet's own edge (mm): measure it with a ruler on the printed sheet
        tiny = render.font({}, "body", 20)

        def edge_text(text: str, centre: tuple[int, int], turn: int) -> None:
            tw = int(d.textlength(text, font=tiny)) + 8
            tile = Image.new("L", (tw, 26), 0)
            ImageDraw.Draw(tile).text((tw // 2, 13), text, font=tiny, fill=255, anchor="mm")
            tile = tile.rotate(turn, expand=True) if turn else tile
            im.paste(ink, (centre[0] - tile.width // 2, centre[1] - tile.height // 2), tile)
        t, r, b, l = edges
        edge_text(f"{t:.1f} mm to sheet edge", (cx + 45 + 100, 88), 0)
        edge_text(f"{b:.1f} mm to sheet edge", (cx + 45 + 100, H - 88), 0)
        edge_text(f"{l:.1f} mm to sheet edge", (88, cy - 200), 90)
        edge_text(f"{r:.1f} mm to sheet edge", (W - 88, cy - 200), 90)
    d.multiline_text((cx - 45, H - 235), "hold to the light:\nfront and back\nmust lie on each other", font=small, fill=ink, anchor="ra", align="right", spacing=8)
    return im


def die_test_sheets(die: str, paper: str = "letter", flip: str = "long", dx_mm: float = 0.0, dy_mm: float = 0.0) -> list[Image.Image]:
    """The die's front page and back page for checking, before a real run, that the cuts fall where the die cuts and that backs lie behind fronts to the millimetre:
    every slot carries `_die_test_card`, no bleed, no dashed guides. Print it two-sided exactly as a deck is printed (same flip, same shift), cut it, then read the rings and rulers."""
    import tempfile
    lay = die_layout(die, paper)
    with tempfile.TemporaryDirectory() as td:
        pairs = []
        pw, ph = lay.page
        w, h = lay.card
        to_mm = lambda px: px * MM / DPI
        for n in range(lay.per_page):
            fx, fy = lay.cell(n)
            bx, by = back_cell(lay, n, flip)
            ang = back_angle(lay, flip)

            def card_edges(x: int, y: int, angle: int) -> tuple[float, float, float, float]:
                """Distances (mm) from the sheet's edges to this slot's cuts, in the card's own order (top, right, bottom, left) for a card turned `angle` degrees counter-clockwise."""
                page = {"L": to_mm(x), "R": to_mm(pw - x - w), "T": to_mm(y), "B": to_mm(ph - y - h)}
                order = "LTRB" if angle == 90 else "RBLT"                    # 90: the card's top lies on the page's left, its right on the page's top ...; 270 the other way round
                return tuple(page[k] for k in order)
            f, b = Path(td) / f"f{n}.png", Path(td) / f"b{n}.png"
            _die_test_card(n, "front", paper, flip, dx_mm, dy_mm, card_edges(fx, fy, 90)).save(f)
            _die_test_card(n, "back", paper, flip, dx_mm, dy_mm, card_edges(bx, by, ang)).save(b)
            pairs.append((f, b))
        fronts, backs = duplex_pages(pairs, paper, "mtg", 5.0, 0.0, "auto", True, flip, dx_mm, dy_mm, bleed_mm=0.0, die=die)
        fronts[0].load(); backs[0].load()
    return [fronts[0], backs[0]]


def test_sheets(paper: str = "letter", size: str = "mtg", margin_mm: float = 5.0, turn: str = "auto", flip: str = "long", dx_mm: float = 0.0, dy_mm: float = 0.0, die: str = "") -> list[Image.Image]:
    """Two pages for checking a printer before printing a deck: slot numbers and a TOP arrow on the front, the same on the back where each back belongs (mirrored slot, turned to match),
    and a cross at the centre of every slot on both sides. Print both sides, hold the sheet to a window: the crosses must coincide and the numbers must read the same way up."""
    from . import render
    if die:
        return die_test_sheets(die, paper, flip, dx_mm, dy_mm)
    lay = best_layout(paper, size, margin_mm, 0.0, turn)
    cw, ch = lay.card
    big, small = render.font({}, "title", 120), render.font({}, "body", 34)

    def card(n: int, side: str) -> Image.Image:
        c = Image.new("RGB", (750, 1050), "white" if side == "front" else "#eef3ff")
        d = ImageDraw.Draw(c)
        d.rectangle((6, 6, 743, 1043), outline="black", width=4)
        d.text((375, 130), "TOP", font=big, fill="black", anchor="mm")
        d.polygon([(375, 20), (320, 100), (430, 100)], fill="black")
        d.text((375, 525), str(n + 1), font=render.font({}, "title", 300), fill="#bbb", anchor="mm")
        d.line((335, 525, 415, 525), fill="red", width=5)
        d.line((375, 485, 375, 565), fill="red", width=5)
        d.text((375, 930), side.upper(), font=big, fill="black" if side == "front" else "#2a4fb0", anchor="mm")
        d.text((375, 1000), f"slot {n + 1} · {paper.upper()} · flip on the {flip} edge", font=small, fill="#555", anchor="mm")
        return c
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        pairs = []
        for n in range(lay.per_page):
            f, b = Path(td) / f"f{n}.png", Path(td) / f"b{n}.png"
            card(n, "front").save(f)
            card(n, "back").save(b)
            pairs.append((f, b))
        fronts, backs = duplex_pages(pairs, paper, size, margin_mm, 0.0, turn, True, flip, dx_mm, dy_mm)
        fronts[0].load(); backs[0].load()
    return [fronts[0], backs[0]]
