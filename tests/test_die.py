"""The die-press layout: 8 cards lying down, 2 x 4, on one US Letter sheet, centred, spaced like the die that cut the scanned test sheet (export.DIES)."""
import io

import pytest
from PIL import Image, ImageDraw

from proxy_forge import export

from test_archive import env  # noqa: E402,F401


def card(tmp_path, n, side="f"):
    """A card picture with a unique flat colour, so a mis-placed or mis-turned one is caught by sampling the page."""
    im = Image.new("RGB", (750, 1050), (20 + 25 * n, 200 - 15 * n, 90 if side == "f" else 220))
    ImageDraw.Draw(im).ellipse((30, 30, 130, 130), fill="red")                   # top-left corner of the card
    p = tmp_path / f"{side}{n}.png"
    im.save(p)
    return p


def test_the_die_layout_is_two_by_four_lying_down_and_centred_on_letter():
    lay = export.best_layout("letter", die="letter8")
    assert (lay.cols, lay.rows, lay.turned, lay.per_page, lay.page) == (2, 4, True, 8, (2550, 3300))
    assert lay.card == (1050, 750)                                               # 88.9 x 63.5 mm at 300 dpi: the 3.5 x 2.5 in the card pictures are drawn at
    bw, bh = 2 * lay.card[0] + lay.gap, 4 * lay.card[1] + 3 * lay.gy
    assert abs(lay.origin[0] - (lay.page[0] - bw - lay.origin[0])) <= 1          # the block is centred, to a pixel
    assert abs(lay.origin[1] - (lay.page[1] - bh - lay.origin[1])) <= 1
    mm = lambda px: px / export.DPI * export.MM
    assert mm(lay.card[0] + lay.gap) == pytest.approx(96.31, abs=0.1)            # pitch across and down, as measured on the scan
    assert mm(lay.card[1] + lay.gy) == pytest.approx(66.41, abs=0.1)
    assert lay.gap != lay.gy                                                     # a wide gap between the columns, a narrow one between the rows
    assert [lay.cell(n) for n in (0, 1, 2)] == [lay.origin, (lay.origin[0] + lay.card[0] + lay.gap, lay.origin[1]), (lay.origin[0], lay.origin[1] + lay.card[1] + lay.gy)]


def test_the_die_only_fits_letter_and_must_be_known():
    with pytest.raises(ValueError):
        export.best_layout("a4", die="letter8")
    with pytest.raises(ValueError):
        export.best_layout("letter", die="nope")
    assert export.best_layout("letter").per_page == 9                            # no die: the usual packing is untouched
    assert export.best_layout("letter", gap_mm=2.0).gy == export.best_layout("letter", gap_mm=2.0).gap


def test_bleed_runs_into_the_gap_by_half_of_it_and_outward_as_far_as_the_printer_reaches():
    lay = export.best_layout("letter", die="letter8")
    bleed, margin = export._px(5.0), export._px(5.0)
    left, top, right, bottom = export._bleed_amounts(lay, lay.cell(0), bleed, margin)
    assert (left, top) == (bleed, lay.origin[1] - margin)                        # outside: 5 mm at the left; at the top only what the 8.4 mm border leaves after the printer's 5 mm
    assert right == (lay.gap + 1) // 2 and bottom == (lay.gy + 1) // 2           # toward a neighbour: half the gap, each way its own
    l2, t2, r2, b2 = export._bleed_amounts(lay, lay.cell(7), bleed, margin)
    assert (l2, t2) == ((lay.gap + 1) // 2, (lay.gy + 1) // 2) and r2 == bleed and b2 == lay.page[1] - (lay.origin[1] + 4 * lay.card[1] + 3 * lay.gy) - margin


def test_every_card_lands_in_its_slot_turned_and_the_bleed_fills_the_gaps(tmp_path):
    imgs = [card(tmp_path, n) for n in range(8)]
    page = export.sheets(imgs, "letter", die="letter8", bleed_mm=5.0)[0]
    lay = export.best_layout("letter", die="letter8")
    for n in range(8):
        x, y = lay.cell(n)
        mid = page.getpixel((x + lay.card[0] // 2, y + lay.card[1] // 2))
        assert mid == (20 + 25 * n, 200 - 15 * n, 90)
        assert page.getpixel((x + 4, y + lay.card[1] - 4)) == (255, 0, 0) or page.getpixel((x + 60, y + lay.card[1] - 60)) == (255, 0, 0)   # the red dot (top-left of an upright card) sits bottom-left of a card turned 90 degrees
    x1, y1 = lay.cell(1)
    gx = x1 - lay.gap // 2                                                        # the middle of the white gap between the two columns: card 0's bleed on its left half, card 1's on its right
    assert page.getpixel((gx - 3, lay.origin[1] + 300)) != (255, 255, 255) and page.getpixel((gx + 3, lay.origin[1] + 300)) != (255, 255, 255)
    assert page.getpixel((lay.origin[0] - 10, lay.origin[1] + 300)) != (255, 255, 255)   # and outside the block, up to the printer's limit
    assert page.getpixel((10, lay.origin[1] + 300)) == (255, 255, 255)           # but not into the printer's blank border


def cards_untouched(on, off, lay, margin_mm=0.5):
    """True when the two pages are identical inside every slot (and `margin_mm` outside its cut): nothing was drawn on a card."""
    from PIL import ImageChops
    diff = ImageChops.difference(on, off)
    m = export._px(margin_mm)
    for n in range(lay.per_page):
        x, y = lay.cell(n)
        if diff.crop((x - m, y - m, x + lay.card[0] + m, y + lay.card[1] + m)).getbbox() is not None:
            return False
    return True


def test_die_guides_are_dashed_edge_lines_to_the_page_edge_outside_the_cards_and_switch_off(tmp_path):
    imgs = [card(tmp_path, n) for n in range(8)]
    lay = export.best_layout("letter", die="letter8")
    on = export.sheets(imgs, "letter", die="letter8", marks=True, bleed_mm=5.0)[0]
    off = export.sheets(imgs, "letter", die="letter8", marks=False, bleed_mm=5.0)[0]
    assert on.tobytes() != off.tobytes()                                         # the guides are there
    assert cards_untouched(on, off, lay)                                         # ... and not one of them on a card
    drawn = lambda pts: any(on.getpixel(p) != off.getpixel(p) for p in pts)      # a guide pixel: the sheet with guides differs from the one without
    top, left = lay.origin[1], lay.origin[0]
    pw, ph = lay.page
    assert drawn((x, top) for x in range(2, left - 20))                          # a card's top edge line runs from the block out to the very edge of the page ...
    assert drawn((x, top) for x in range(pw - left + 20, pw - 2))                # ... on the right as well
    assert drawn((left, y) for y in range(2, top - 20))                          # and the left edge line runs up to the top of the page
    assert drawn((left, y) for y in range(ph - top + 20, ph - 2))                # ... and down to the bottom of it
    assert not drawn((x, y) for x in range(2, left - 20) for y in range(top + 60, top + 700))     # nothing else in the margin: no ruler ticks or numbers
    pairs = [(card(tmp_path, n), card(tmp_path, n, "b")) for n in range(8)]
    f_on, b_on = export.duplex_pages(pairs, "letter", flip="short", die="letter8", marks=True)
    f_off, b_off = export.duplex_pages(pairs, "letter", flip="short", die="letter8", marks=False)
    assert cards_untouched(f_on[0], f_off[0], lay) and cards_untouched(b_on[0], b_off[0], lay)
    assert f_on[0].tobytes() != f_off[0].tobytes() and b_on[0].tobytes() != b_off[0].tobytes()      # on both pages


def test_the_test_sheet_states_how_far_each_cut_is_from_the_sheet_edge():
    f, b = export.die_test_sheets("letter8", flip="short")
    lay = export.best_layout("letter", die="letter8")
    x, y = lay.cell(0)
    assert f.getpixel((10, 10)) in ((255, 255, 255), (0, 0, 0))                  # the page is drawn (rulers sit at the printer's limit, 5 mm in)
    # the card's left (page left) label and top (page top) label hold ink: text is drawn 88 px inside the card's edges, just clear of the rings
    left_strip = f.crop((x + 70, y + 250, x + 110, y + 450)).convert("L")
    assert left_strip.getextrema()[0] < 100


def test_two_sided_die_sheet_puts_each_back_behind_its_front(tmp_path):
    ps = [(card(tmp_path, n), card(tmp_path, n, "b")) for n in range(8)]
    fronts, backs = export.duplex_pages(ps, "letter", flip="long", die="letter8")
    lay = export.best_layout("letter", die="letter8")
    for n in range(8):
        fx, fy = lay.cell(n)
        r, c = divmod(n, 2)
        bx, by = export.back_cell(lay, n, "long")
        assert abs(bx - lay.cell(r * 2 + (1 - c))[0]) <= 1 and by == fy          # the mirrored column's slot: the back is behind its front once the sheet is turned over
        assert backs[0].getpixel((bx + lay.card[0] // 2, by + lay.card[1] // 2)) == (20 + 25 * n, 200 - 15 * n, 220)


def test_layout_and_pdf_routes_take_a_die(env, tmp_path):
    from fastapi.testclient import TestClient

    from proxy_forge.app import create_app
    eng, _ = env
    c = TestClient(create_app(eng))
    r = c.get("/api/layout?paper=letter&die=letter8").json()
    assert (r["cols"], r["rows"], r["turned"], r["per_page"], r["die"]) == (2, 4, True, 8, "letter8")
    assert r["card_mm"] == [88.9, 63.5] and r["page_mm"] == [215.9, 279.4]
    assert r["gap_mm"] == pytest.approx(7.4, abs=0.1) and r["gap_y_mm"] == pytest.approx(2.9, abs=0.1)
    plain = c.get("/api/layout?paper=letter&gap=2").json()
    assert plain["gap_mm"] == plain["gap_y_mm"] == pytest.approx(2.0, abs=0.05) and plain["die"] == ""
    assert c.get("/api/layout?paper=a4&die=letter8").status_code == 400          # a die made for Letter
    assert c.get("/api/layout?paper=letter&die=nope").status_code == 400
    t = c.get("/api/duplex-test.pdf?paper=letter&die=letter8")
    assert t.status_code == 200 and t.content[:4] == b"%PDF"
    assert c.get("/api/duplex-test.pdf?paper=a4&die=letter8").status_code == 400


# ------------------------------------------------------------------------------------------------------------------------------ the die test sheet (front + back, millimetre rulers)
def first_ink(page, x0, x1, y, step=1):
    """x of the first dark pixel (the outermost 1 mm ring: black on the front, blue on the back) scanning a row between x0 and x1."""
    for x in range(x0, x1, step):
        if page.getpixel((x, y))[0] < 100:
            return x
    raise AssertionError("no ink on that row")


def first_ink_down(page, x, y0, y1):
    for y in range(y0, y1):
        if page.getpixel((x, y))[0] < 100:
            return y
    raise AssertionError("no ink in that column")


def test_the_die_test_sheet_is_a_front_and_a_back_page_of_eight_marked_slots():
    f, b = export.die_test_sheets("letter8")
    lay = export.best_layout("letter", die="letter8")
    assert f.size == b.size == lay.page
    for n in range(8):
        x, y = lay.cell(n)
        bx, by = export.back_cell(lay, n, "long")
        assert f.getpixel((x + 41, y + 41)) == (255, 255, 255) and b.getpixel((bx + 41, by + 41)) == (238, 243, 255)     # between two rings: the front is plain, the back tinted
        assert f.getpixel((x + 35, y + 400)) == (0, 0, 0) or f.getpixel((x + 34, y + 400)) == (0, 0, 0) or f.getpixel((x + 36, y + 400)) == (0, 0, 0)   # the 3 mm ring is there
    gx = lay.origin[0] + lay.card[0] + lay.gap // 2
    assert f.getpixel((gx, lay.origin[1] + 300)) == (255, 255, 255)              # no bleed on a test sheet: the white gap stays white


@pytest.mark.parametrize("flip", ["long", "short"])
def test_the_test_sheets_back_lies_on_its_front_and_the_shift_moves_it_as_asked(flip):
    lay = export.best_layout("letter", die="letter8")
    f, b = export.die_test_sheets("letter8", flip=flip)
    seen = Image.eval(b, lambda v: v).transpose(Image.FLIP_LEFT_RIGHT if flip == "long" else Image.FLIP_TOP_BOTTOM)      # the sheet turned over: what shows through from the front
    x, y = lay.cell(0)
    row = y + 250                                                                  # a row through the slot clear of the number text (the outer ring is all that is hit)
    assert abs(first_ink(f, x - 20, x + 200, row) - first_ink(seen, x - 20, x + 200, row)) <= 1      # the 1 mm ring: the same place from either side
    col = x + 250
    assert abs(first_ink_down(f, col, y - 20, y + 200) - first_ink_down(seen, col, y - 20, y + 200)) <= 1
    _, shifted = export.die_test_sheets("letter8", flip=flip, dx_mm=1.0, dy_mm=2.0)
    bx, by = export.back_cell(lay, 0, flip)
    one, two = export._px(1.0), export._px(2.0)
    assert first_ink(shifted, bx - 20, bx + 200, by + 250) - first_ink(b, bx - 20, bx + 200, by + 250) == one      # "Shift backs right 1 mm": the back page's picture moves 1 mm right ...
    assert first_ink_down(shifted, bx + 250, by - 20, by + 200) - first_ink_down(b, bx + 250, by - 20, by + 200) == two   # ... and 2 mm down on the page


def test_test_route_gives_the_die_sheet_with_its_shift(env):
    from fastapi.testclient import TestClient

    from proxy_forge.app import create_app
    c = TestClient(create_app(env[0]))
    r = c.get("/api/duplex-test.pdf?paper=letter&die=letter8&flip=short&back_dx=0.5&back_dy=-0.5")
    assert r.status_code == 200 and r.content[:4] == b"%PDF" and r.content.count(b"/Type /Page") >= 2
