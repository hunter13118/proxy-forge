"""Planeswalker costs: Scryfall's true minus (U+2212) has no glyph in MPlantin, so "−1:" drew as a bare "1"."""
from PIL import Image, ImageChops

from proxy_forge import render

WALKER = {**render.SAMPLE, "type_line": "Legendary Planeswalker — Robin", "power": None, "toughness": None, "loyalty": "4",
          "oracle_text": "+1: Draw a card.\n0: Scry 2.\n−1: Robin deals 2 damage to target creature."}


def test_minus_costs_become_a_dash_the_body_font_can_draw():
    for para in render._chunks(WALKER["oracle_text"]):
        for chunk in para:
            assert all("−" not in t for _, t in chunk)
    last = render._chunks(WALKER["oracle_text"])[2][0]
    assert last == [("w", "–" + "1:")]


def test_the_minus_line_is_drawn_not_just_its_number():
    def card(text):
        art = Image.new("RGB", (700, 520), (70, 120, 70))
        return render.render({**WALKER, "oracle_text": text}, art, render.get_template("topframe"))
    with_minus = card("−1: Draw a card.")
    without = card("1: Draw a card.")
    assert ImageChops.difference(with_minus, without).getbbox() is not None
