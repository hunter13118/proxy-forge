"""`| stamp: A` on a deck-list line: parsed, kept in the list, a card of its own, and inked over the bottom-left corner of the printed card."""
from PIL import Image, ImageChops

from proxy_forge import deck as decklist, picklist, stamps, store
from proxy_forge.engine import Engine, Job

from test_art_override import Studio, setup, units_named


def test_a_stamp_is_read_alone_or_with_art_words_in_either_order():
    e = decklist.parse("1 Sol Ring | stamp: core\n2 Forest | art: a mossy path | stamp: A\n3 Forest | stamp: B | art: a pond, at dusk\n1 Island | art: a lake | at dawn\n")
    assert [(x.qty, x.name, x.art, x.stamp) for x in e] == [(1, "Sol Ring", "", "core"), (2, "Forest", "a mossy path", "A"), (3, "Forest", "a pond, at dusk", "B"), (1, "Island", "a lake | at dawn", "")]


def test_a_stamp_follows_the_category_and_the_foil_marker_and_is_not_part_of_the_name():
    e = decklist.parse("1 Sol Ring *F* [Artifact] | stamp: core\n1 Command Tower (CMM) 350 | stamp: C\n")
    assert [(x.name, x.stamp, x.set, x.number) for x in e] == [("Sol Ring", "core", "", ""), ("Command Tower", "C", "cmm", "350")]


def test_the_same_card_with_another_stamp_is_another_card_and_the_same_stamp_merges():
    e = decklist.parse("1 Sylvan Library | art: reading | stamp: core\n1 Sylvan Library | art: reading | stamp: A\n1 Sylvan Library | art: reading | stamp: a\n")
    assert [(x.qty, x.stamp) for x in e] == [(1, "core"), (2, "A")]


def test_the_stamp_rides_along_when_picks_are_written_into_the_list():
    text = "1 Sol Ring | art: a ring, glowing | stamp: core\n1 Island | stamp: A\n"
    recs = [r for r in picklist.scan(text) if r["card"]]
    assert [(r["name"], r["tail"]) for r in recs] == [("Sol Ring", " | art: a ring, glowing | stamp: core"), ("Island", " | stamp: A")]
    assert picklist._line(recs[0], "cmm", "410", 1) == "1 Sol Ring (CMM) 410 | art: a ring, glowing | stamp: core"


def test_the_stamp_is_drawn_from_the_cards_key_so_a_reprint_matches(tmp_path):
    card = Image.new("RGB", (750, 1050), (230, 220, 200))
    a, b = stamps.stamp_card(card, "A", seed="k"), stamps.stamp_card(card, "A", seed="k")
    assert ImageChops.difference(a, b).getbbox() is None and ImageChops.difference(a, stamps.stamp_card(card, "B", seed="k")).getbbox() is not None
    assert ImageChops.difference(a, stamps.stamp_card(card, "A", seed="other")).getbbox() is not None            # another card, other wear
    assert stamps.stamp_card(card, "", seed="k") is card                                                          # no mark, no change


def test_the_stamp_inks_only_the_cards_absolute_bottom_left_corner_and_leaves_the_rest(tmp_path):
    card = Image.new("RGB", (750, 1050), (230, 220, 200))
    for mark in ("core", "A", "B", "C", "xyz"):
        out = stamps.stamp_card(card, mark, seed="k")
        box = ImageChops.difference(out, card).getbbox()
        assert box and box[0] < 375 and box[1] > 525 and box[2] < 375, (mark, box)                                # left half, lower half, a small mark
        assert (box[2] - box[0]) < 750 * 0.15 and (box[3] - box[1]) < 750 * 0.15                                  # small: clear of the rules text
        assert box[0] < 40 and box[3] > 1050 - 40 and box[1] > 1050 - 0.13 * 750
        assert box[2] <= 68                                                                                       # clear of where rules text starts (a text box's left edge 48 + padding 20)                                    # the absolute corner of the card, not the corner of its content
    assert stamps.ink_of("core") != stamps.ink_of("A") != stamps.ink_of("B") != stamps.ink_of("C")


def test_a_stamped_line_is_its_own_card_and_prints_with_the_stamp(tmp_path, monkeypatch):
    eng, did = setup(tmp_path, monkeypatch, "1 Necron Warrior | art: a knight | stamp: A\n1 Necron Warrior | art: a knight | stamp: B\n1 Necron Warrior | art: a knight\n")
    us = units_named(did, "Necron Warrior")
    assert sorted(u["stamp"] for u in us) == ["", "A", "B"] and len({u["key"] for u in us}) == 3                       # the repeated cards of each module are kept apart
    eng._generate(Job("generate", did), did, None, False, False)
    deck = store.get_deck(did)
    by = {deck["units"][k]["stamp"]: k for k in deck["order"]}
    plain, a, b = (Image.open(eng.ensure_card(did, by[m])).convert("RGB") for m in ("", "A", "B"))
    assert plain.size == a.size == (750, 1050)
    box_a, box_b = ImageChops.difference(plain, a).getbbox(), ImageChops.difference(plain, b).getbbox()
    assert box_a and box_b and box_a[2] < 375 and box_a[1] > 525                                                   # only the corner differs from the unstamped card


def test_a_stamp_survives_reading_the_list_again():
    assert "stamp" in decklist.Entry.__dataclass_fields__
