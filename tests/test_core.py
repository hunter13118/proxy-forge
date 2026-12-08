import io

import pytest
from PIL import Image

from proxy_forge import deck, export, prompts, render
from proxy_forge.scryfall import units


def test_deck_parse_formats():
    text = """Deck
4 Lightning Bolt
4x Counterspell (MH2) 267
1 Sol Ring *F*
// a comment
Sideboard
2 Negate
SB: 1 Duress
Commander
1 Atraxa, Praetors' Voice
Maybeboard
3 Brainstorm
"""
    es = {(e.name, e.section): e for e in deck.parse(text)}
    assert es[("Lightning Bolt", "main")].qty == 4
    assert es[("Counterspell", "main")].qty == 4 and es[("Counterspell", "main")].set == "mh2" and es[("Counterspell", "main")].number == "267"
    assert ("Sol Ring", "main") in es
    assert es[("Negate", "sideboard")].qty == 2 and es[("Duress", "sideboard")].qty == 1
    assert ("Atraxa, Praetors' Voice", "commander") in es
    assert es[("Brainstorm", "maybe")].qty == 3


def test_deck_merges_duplicates_and_plain_names():
    es = deck.parse("Island\n3 Island\n")
    assert len(es) == 1 and es[0].qty == 4


def test_units_split_and_dfc():
    split = {"oracle_id": "o1", "name": "Fire // Ice", "layout": "split", "colors": ["R", "U"], "card_faces": [
        {"name": "Fire", "mana_cost": "{1}{R}", "type_line": "Instant", "oracle_text": "Fire deals 2 damage."}, {"name": "Ice", "mana_cost": "{1}{U}", "type_line": "Instant", "oracle_text": "Tap target permanent."}]}
    u = units(split)
    assert len(u) == 1 and "Ice" in u[0]["oracle_text"] and u[0]["key"] == "o1-0"
    dfc = {"oracle_id": "o2", "name": "A // B", "layout": "transform", "card_faces": [
        {"name": "A", "mana_cost": "{2}", "type_line": "Creature", "oracle_text": "x", "power": "1", "toughness": "1", "colors": ["G"]},
        {"name": "B", "mana_cost": "", "type_line": "Creature", "oracle_text": "y", "power": "3", "toughness": "3", "colors": ["G"]}]}
    u = units(dfc)
    assert [x["key"] for x in u] == ["o2-0", "o2-1"] and u[1]["name"] == "B" and u[1]["faces"] == 2


def test_every_template_renders_at_print_size():
    for t in render.list_templates():
        for u in (render.sample_unit(), {"key": "l", "name": "Plains", "type_line": "Basic Land — Plains", "oracle_text": "({T}: Add {W}.)", "colors": []},
                  {"key": "s", "name": "Wrath of God", "type_line": "Sorcery", "mana_cost": "{2}{W}{W}", "oracle_text": "Destroy all creatures. They can't be regenerated.", "colors": ["W"]}):
            im = render.render(u, Image.new("RGB", (1216, 832), "#456"), t)
            assert im.size == (750, 1050)


def test_very_long_rules_text_still_fits_without_error():
    u = {**render.sample_unit(), "oracle_text": "Whenever a creature enters the battlefield under your control, draw a card. " * 14}
    assert render.render(u, None, render.get_template("classic")).size == (750, 1050)


def test_art_shape():
    assert render.art_shape(render.get_template("classic")) == "landscape"
    assert render.art_shape(render.get_template("fullart")) == "portrait"


def test_compose_always_includes_the_subjects_own_description():
    sub = {"name": "Sam", "tags": ["short red hair", "round glasses"], "sentence": "A man with short red hair and round glasses.", "count_tag": "1boy"}
    p = prompts.compose({"scene": "He raises a lantern.", "tags": ["fantasy", "night"]}, subjects=[sub], direction="watercolor", shape="landscape")
    assert p.startswith("masterpiece, best quality, safe, 1boy") and "round glasses" in p and "watercolor" in p and "He raises a lantern." in p


def test_pdf_nine_per_page_with_cut_marks(tmp_path):
    cards = []
    for n in range(10):
        p = tmp_path / f"{n}.png"
        Image.new("RGB", (750, 1050), (n * 20, 50, 90)).save(p)
        cards.append(p)
    pages = export.sheets(cards, "letter")
    assert len(pages) == 2 and pages[0].size == (2550, 3300)
    pdf = export.pdf_bytes(cards, "a4")
    assert pdf.startswith(b"%PDF")


def test_a4_packs_nine_cards_at_real_card_size_with_room_for_cut_marks():
    lay = export.best_layout("a4")
    assert lay.page == (2480, 3508) and (lay.cols, lay.rows, lay.turned) == (3, 3, False) and lay.per_page == 9
    assert lay.card == (744, 1039)                                              # 63 x 88 mm at 300 dpi
    assert lay.origin[0] > 0 and lay.origin[1] > 0
    right, bottom = lay.origin[0] + 3 * lay.card[0], lay.origin[1] + 3 * lay.card[1]
    assert right <= lay.page[0] - export._px(5) and bottom <= lay.page[1] - export._px(5)        # inside the printer-safe margin
    assert export.best_layout("a4", margin_mm=0).per_page == 9                  # even with no margin, no tenth card fits
    assert export.best_layout("a4", turn="always").per_page == 8                # turned cards: 2 x 4
    with pytest.raises(ValueError):
        export.best_layout("a4", margin_mm=100)


def test_sheets_place_cards_without_gaps_and_count_pages(tmp_path):
    p = tmp_path / "c.png"
    Image.new("RGB", (750, 1050), (200, 30, 30)).save(p)
    pages = export.sheets([p] * 10, "a4")
    assert len(pages) == 2 and export.pages_needed(10, "a4") == 2 and export.pages_needed(9, "a4") == 1
    lay = export.best_layout("a4")
    x, y = lay.cell(4)
    assert pages[0].getpixel((x + 12, y + 12)) == (200, 30, 30) and pages[0].getpixel((x - 12, y + 12)) == (200, 30, 30)     # the neighbour card touches (the cut line down their shared edge is drawn over it)
    cx, cy = lay.cell(1)
    assert pages[1].getpixel((cx + 30, cy + 30)) == (255, 255, 255)                                                    # second sheet: one card, rest blank
    assert export.is_basic_land("Snow-Covered Island") and export.is_basic_land("forest") and not export.is_basic_land("Forest Bear")


def test_mana_symbols_draw_their_icon_from_the_mana_font():
    tpl = render.get_template("classic")
    for sym in ("W", "U", "B", "R", "G", "C", "X", "2", "T", "W/U", "2/W", "W/P"):
        sheet = Image.new("RGB", (80, 80), "#ffffff")
        render.pip(sheet, tpl, sym, 8, 8, 64)
        dark = sum(1 for px in sheet.convert("L").crop((16, 16, 64, 64)).getdata() if px < 90)
        assert dark > 60, f"{sym}: no icon was drawn"


def test_blank_margins_around_generated_art_are_trimmed():
    from PIL import ImageDraw
    im = Image.new("RGB", (832, 1216), "white")
    ImageDraw.Draw(im).rectangle((300, 0, 560, 1215), fill=(120, 30, 30))
    t = render.trim_margins(im)
    assert t.width < 270 and t.height > 1200
    plain = Image.new("RGB", (400, 400), (90, 120, 160))
    assert render.trim_margins(plain).size == (400, 400)


def test_a_lone_word_of_rules_text_is_centered_in_the_text_box_and_longer_text_is_not(monkeypatch):
    seen = []
    orig = render.draw_lines
    monkeypatch.setattr(render, "draw_lines", lambda img, d, tpl, lines, x, y, size, fill, shadow: (seen.append((len(lines), x)), orig(img, d, tpl, lines, x, y, size, fill, shadow)))
    for t in render.list_templates():
        tpl = render.get_template(t["id"])
        bx, _, bw, _ = tpl["text_box"]
        pad = tpl.get("text_pad", 18)
        for text in ("Flying", "Flying, haste. This creature can't be blocked except by two or more creatures."):
            seen.clear()
            render.render({**render.sample_unit(), "oracle_text": text, "flavor_text": "", "is_token": True}, None, tpl)
            n, x = seen[0]
            if n == 1:
                f = render.font(tpl, "body", render.MAGIC_SIZES["text_size"])                      # a token is set in Magic's own size
                assert abs((x - bx) - (bw - f.getlength("Flying")) / 2) < 1.5, t["id"]                # as far from the left edge as from the right
            else:
                assert x == bx + pad


def test_a_card_with_no_rules_text_loses_its_text_box_and_gets_a_taller_picture():
    tok = {**render.sample_unit(), "name": "Merfolk", "type_line": "Token Creature — Merfolk", "oracle_text": "", "flavor_text": "", "power": "1", "toughness": "1"}
    for t in render.list_templates():
        tpl = render.get_template(t["id"])
        lay = render.layout(tpl, tok)
        assert lay["textless"] and lay["type_box"][1] > tpl["type_box"][1] and lay["art_box"][3] >= tpl["art_box"][3]
        assert lay["art_box"][1] + lay["art_box"][3] >= lay["type_box"][1]                      # the picture runs down to the type line
        assert render.layout(tpl, {**tok, "oracle_text": "Flying", "is_token": False, "art_source": "scryfall"}) is tpl and render.render(tok, None, tpl).size == (750, 1050)     # a real card's art: the template box
    assert render.art_shape(render.get_template("classic")) == "landscape" and render.art_shape(render.get_template("classic"), tok) == "portrait"


def test_the_prompt_joins_the_style_direction_the_peoples_looks_and_the_style_loras_words_in_anima_order():
    sub = {"name": "Robin", "tags": ["short red hair"], "sentence": "A young adult with short red hair.", "count_tag": "1boy", "lora": {"trigger": "tasokin"}}
    lora = {"series": "Genjitsu Shugi Yuusha", "artist": "fuyuyuki", "characters": ["someone else"], "trained_on": "a series"}
    seen = {}

    class Studio:
        def chat_json(self, prompt, **kw):
            seen["prompt"] = prompt
            return {"scene": "A drake dives.", "tags": ["flying", "dragon", "mana"], "style_tags": ["warm colors", "watercolor (medium)", "fuyuyuki", "robin has bear ears", "upper 1/4 of picture", "flying"]}
    scene = prompts.write_scene({"name": "Drake", "type_line": "Token Creature — Drake", "oracle_text": "Flying"}, Studio(), direction="warm watercolor", subjects=[sub], lora=lora)
    assert scene["style_tags"] == ["warm colors", "watercolor (medium)"] and "mana" not in scene["tags"]
    assert "genjitsu shugi yuusha, @fuyuyuki" in seen["prompt"] and "warm watercolor" in seen["prompt"] and "short red hair" in seen["prompt"] and "someone else" not in seen["prompt"]
    p = prompts.with_triggers(prompts.compose(scene, subjects=[sub], direction="warm watercolor", lora=lora), [sub])
    tags = p.split(". ")[0].split(", ")
    order = [tags.index(x) for x in ("masterpiece", "best quality", "safe", "1boy", "tasokin", "illustration", "genjitsu shugi yuusha", "@fuyuyuki", "flying", "warm colors", "short red hair")]
    assert order == sorted(order)                                                                 # quality, rating, who, the people's trigger, the style LoRA's series and artist, scene, style, looks
    assert "Style direction: warm watercolor" in p and "short red hair" in p and "someone else" not in p


def test_a_style_loras_card_is_found_by_file_or_by_the_name_its_checkpoints_share(monkeypatch):
    from proxy_forge.studio import Studio
    st = Studio("http://x")
    cards = {"loras": [{"name": "anima_rrh", "file": "anima_rrh-000004.safetensors", "series": "s", "artist": "@a"}]}
    monkeypatch.setattr(Studio, "_call", lambda self, m, path, **kw: type("R", (), {"json": lambda s: cards})())
    assert st.lora_card("anima_rrh-000004.safetensors")["artist"] == "@a" and st.lora_card("anima_rrh-000002.safetensors")["series"] == "s"
    assert st.lora_card("") is None and st.lora_card("other-000001.safetensors") is None


def test_the_description_box_of_a_token_or_ai_card_is_as_tall_as_its_text_and_can_be_set_by_hand():
    base = {**render.sample_unit(), "is_token": True, "flavor_text": "", "power": "1", "toughness": "1", "oracle_text": ""}
    for t in render.list_templates():
        tpl = render.get_template(t["id"])
        bh = render._foot(tpl, True) - tpl["text_box"][1]
        one = render.layout(tpl, {**base, "oracle_text": "Flying"})
        three = render.layout(tpl, {**base, "oracle_text": "Flying\nWhenever this attacks, draw a card.\nIt can't be blocked by creatures with power 2 or less."})
        assert 0 < one["text_box"][3] < three["text_box"][3] <= bh                              # one line: a thin box; more text: a taller one, never beyond the template's
        assert render.layout(tpl, base)["textless"]                                             # no text: no box
        for lay in (one, three):
            assert lay["text_box"][1] + lay["text_box"][3] == render._foot(tpl, True)                   # ends where the power and toughness box overlaps it
            assert lay["type_box"][1] + lay["type_box"][3] <= lay["text_box"][1]                  # the type line sits above the box
        tall = render.layout(tpl, {**base, "oracle_text": "Flying", "desc_box": {"mode": "custom", "height": 900}})
        assert tall["text_box"][3] == bh + render.BOX_GROWTH                                       # capped
        thin = render.layout(tpl, {**base, "oracle_text": "Flying", "desc_box": {"mode": "custom", "height": 1}})
        assert thin["text_box"][3] >= one["text_box"][3] - 40                                       # never thinner than the text
        assert render.layout(tpl, {**base, "oracle_text": "Flying", "desc_box": {"mode": "template"}})["text_box"] == tpl["text_box"]
        assert render.layout(tpl, {**base, "oracle_text": "Flying", "desc_box": {"mode": "custom", "height": 0}})["textless"]
        for u in ({**base, "oracle_text": "Flying"}, {**base, "oracle_text": "Flying", "desc_box": {"mode": "custom", "height": 90}}):
            assert render.render(u, None, tpl).size == (750, 1050)


def test_tokens_and_ai_cards_are_set_in_magics_own_sizes_and_real_cards_keep_the_templates():
    u = {**render.sample_unit(), "oracle_text": "Flying", "flavor_text": ""}
    tpl = render.get_template("classic")
    ai, real = render.layout(tpl, u), render.layout(tpl, {**u, "art_source": "archive"})
    assert all(ai[k] == v for k, v in render.MAGIC_SIZES.items())
    assert real.get("text_size") == tpl.get("text_size") and real.get("pt_size") == tpl.get("pt_size")
    assert render.layout(tpl, {**u, "is_token": True, "art_source": "archive"})["text_size"] == render.MAGIC_SIZES["text_size"]


def test_power_and_toughness_overlap_the_foot_of_the_box_and_without_them_the_box_takes_their_place():
    base = {**render.sample_unit(), "is_token": True, "flavor_text": "", "oracle_text": "Flying"}
    for t in render.list_templates():
        tpl = render.get_template(t["id"])
        px, py, pw, ph = tpl["pt_box"]
        with_pt = render.layout(tpl, {**base, "power": "2", "toughness": "2"})
        no_pt = render.layout(tpl, {**base, "power": None, "toughness": None})
        bottom = lambda lay: lay["text_box"][1] + lay["text_box"][3]
        assert py < bottom(with_pt) < py + ph                                                     # the number box overlaps the corner of the description box
        assert bottom(no_pt) == py + ph and bottom(no_pt) > bottom(with_pt)                       # no numbers: the box runs to the bottom of the frame
        assert render.layout(tpl, {**base, "power": None, "toughness": None, "oracle_text": ""})["type_box"][1] + tpl["type_box"][3] == py + ph      # and so does the type line when there is no text
