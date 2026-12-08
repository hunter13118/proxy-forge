"""A token line can say which token it is (`| token: 1/1 green and white`); one Scryfall does not have is made from the words; any token can be edited by hand."""
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageChops

from proxy_forge import config, deck, picklist, printings, store, tokens
from proxy_forge.app import create_app
from proxy_forge.engine import Engine, Job
from test_archive import img_transport, pol, token_cards, tp  # noqa: F401


class NoCards:
    def refresh_bulk(self, *a, **k): return 0
    def lookup(self, name): return None
    def count(self): return 0
    def age(self): return None


@pytest.fixture
def eng(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    p = printings.Printings(tmp_path / "t.sqlite", transport=tp.transport(token_cards()))
    p.build()
    return Engine(scry=NoCards(), start=False, printings=p, scan_transport=img_transport())


def imported(eng, text):
    d = store.new_deck("t", "", "classic", False)
    eng._import(Job("import", d["id"]), d["id"], text)
    return d["id"], store.get_deck(d["id"])


def test_the_line_parser_reads_the_token_words_in_any_order_and_keeps_art_words_whole():
    assert deck.split_extras("8x Elf Warrior | token: 1/1 green and white")[:4] == ("8x Elf Warrior", "", "", "1/1 green and white")
    body, art, stamp, tok, tail = deck.split_extras("3x Beast | art: robin | riding | token: 4/4 green with trample | stamp: A")
    assert (body, art, stamp, tok) == ("3x Beast", "robin | riding", "A", "4/4 green with trample") and tail.lstrip().startswith("| art:")
    es = deck.parse("Tokens\n8x Elf Warrior | token: 1/1 green\n4x Elf Warrior | token: 1/1 green and white\n2x Elf Warrior | token: 1/1  GREEN\n")
    assert [(e.qty, e.token) for e in es] == [(10, "1/1 green"), (4, "1/1 green and white")]               # the same words (any case or spacing) are one card, other words another
    rec = picklist.scan("2x Elf Warrior (T2XM) 21 | token: 1/1 green and white")[0]
    assert rec["tail"].strip() == "| token: 1/1 green and white" and rec["set"] == "t2xm"                  # a pick written into the list keeps the token words


def test_the_words_after_token_are_understood():
    p = tokens.parse_spec("2/2 green and white Elf with flying and vigilance")
    assert (p["power"], p["toughness"], sorted(p["colors"]), p["abilities"]) == ("2", "2", ["G", "W"], "flying and vigilance") and p["unknown"] == ["Elf"]
    assert sorted(tokens.parse_spec("1/1 GW")["colors"]) == ["G", "W"] and tokens.parse_spec("colorless")["colors"] == [] and tokens.parse_spec("3/3")["colors"] is None
    assert tokens.parse_spec("1/1 white flying")["abilities"] == "flying" and tokens.parse_spec("2/2 black first strike and menace")["abilities"] == "first strike, menace"
    assert tokens.parse_spec("custom legendary */*") ["custom"] and tokens.parse_spec("legendary artifact")["types"] == ["legendary", "artifact"]
    assert tokens.parse_spec('3/3 with "Sacrifice this token: Draw a card."')["abilities"] == '"Sacrifice this token: Draw a card."'


def test_the_line_picks_the_scryfall_token_that_has_everything_it_says(eng):
    _, d = imported(eng, "Tokens\n3x Insect | token: 1/1\n2x Insect | token: 0/1\n4x Insect\n")
    by = {u["oracle_id"]: u for u in d["units"].values()}
    assert set(by) == {"tok-insect-a", "tok-insect-b"}                                                      # 1/1 and 0/1 are different tokens; the bare line is the commonest (0/1), so it joins that one
    assert by["tok-insect-a"]["copies"] == 3 and by["tok-insect-b"]["copies"] == 6
    assert by["tok-insect-a"]["token_spec"].startswith("1/1") and not by["tok-insect-a"].get("custom")


def test_a_token_scryfall_does_not_have_is_made_from_the_words_and_stays_ai_art(eng):
    did, d = imported(eng, "Tokens\n2x Insect | token: 3/3 green with trample\n1x Insect | token: 3/3 green with trample\n1x Insect | token: 3/3 green with haste\n")
    custom = [u for u in d["units"].values() if tokens.is_custom(u)]
    assert len(custom) == 2 and {u["copies"] for u in custom} == {3, 1}                                     # the same words are one card; other words another
    u = next(u for u in custom if u["copies"] == 3)
    assert (u["power"], u["toughness"], u["colors"], u["oracle_text"], u["is_token"]) == ("3", "3", ["G"], "Trample", True)
    assert u["type_line"] == "Token Creature — Insect" and u["token_spec"] == "3/3 green with trample"
    eng._apply(Job("art", did, "net"), did, pol(sets=["t40k"], vary_basics=False))                         # official-art settings leave it alone
    u = next(x for x in store.get_deck(did)["units"].values() if tokens.is_custom(x) and x["copies"] == 3)
    assert u["art_source"] == "forge" and u["printing"] is None
    tc = TestClient(create_app(eng))
    assert tc.get(f"/api/decks/{did}/units/{u['key']}/printings").json()["variants"] == []


def test_a_token_line_outside_the_tokens_heading_is_a_token_too(eng):
    _, d = imported(eng, "2x Insect | token: 0/1\n")
    assert [u["is_token"] for u in d["units"].values()] == [True]


def test_the_owner_edits_a_token_and_puts_it_back(eng):
    did, d = imported(eng, "Tokens\n2x Insect | token: 1/1\n")
    key = d["order"][0]
    tc = TestClient(create_app(eng))
    url = f"/api/decks/{did}/units/{key}"
    before = Image.open(eng.ensure_card(did, key)).convert("RGB")
    before_colors = store.get_deck(did)["units"][key]["colors"]
    r = tc.patch(url, json={"token_edit": {"power": "4", "toughness": "4", "colors": ["G", "W"], "oracle_text": "Trample", "type_line": "Token Creature — Insect Warrior"}})
    assert r.status_code == 200
    u = store.get_deck(did)["units"][key]
    assert (u["power"], u["toughness"], sorted(u["colors"]), u["oracle_text"], u["type_line"]) == ("4", "4", ["G", "W"], "Trample", "Token Creature — Insect Warrior")
    assert u["token_spec"] in ("4/4 green and white with trample", "4/4 white and green with trample") and u["token_base"]["power"] == "1"
    after = Image.open(eng.ensure_card(did, key)).convert("RGB")
    assert ImageChops.difference(before, after).getbbox() is not None                                       # the card was drawn again with the new details
    again = store.get_deck(did)
    eng._import(Job("import", did), did, "Tokens\n5x Insect | token: 1/1\n", merge=True)                   # the list is read again: the edit stays, the new count is taken
    u = store.get_deck(did)["units"][key]
    assert (u["power"], sorted(u["colors"]), u["copies"]) == ("4", ["G", "W"], 5) and again
    assert tc.patch(url, json={"token_edit": {}}).status_code == 200                                        # put back as it was
    u = store.get_deck(did)["units"][key]
    assert (u["power"], u["oracle_text"]) == ("1", "") and u["colors"] == before_colors and "token_edit" not in u and "token_base" not in u


def test_a_bad_edit_is_refused_and_only_tokens_can_be_edited(eng):
    did, d = imported(eng, "Tokens\n1x Insect\n")
    key = d["order"][0]
    tc = TestClient(create_app(eng))
    for bad in ({"power": "lots"}, {"colors": ["Q"]}, {"type_line": "x" * 200}):
        assert tc.patch(f"/api/decks/{did}/units/{key}", json={"token_edit": bad}).status_code == 400
    store.update_deck(did, lambda x: x["units"][key].update(is_token=False))
    assert tc.patch(f"/api/decks/{did}/units/{key}", json={"token_edit": {"power": "2"}}).status_code == 400


def test_tokens_print_last_and_together_wherever_the_list_put_them(eng):
    from proxy_forge.scryfall import units as card_units

    def real(name, oid):
        return {"object": "card", "id": oid, "oracle_id": oid, "name": name, "layout": "normal", "type_line": "Artifact", "oracle_text": "", "mana_cost": "{1}", "colors": [], "color_identity": [], "set": "x"}
    cards = {"sol ring": real("Sol Ring", "o-sol"), "lightning bolt": real("Lightning Bolt", "o-bolt")}

    class Scry:
        def refresh_bulk(self, *a, **k): return 0
        def lookup(self, name): return cards.get(name.lower())
        def count(self): return 0
        def age(self): return None
    eng.scry = Scry()
    _, d = imported(eng, "2x Insect | token: 1/1\n1 Sol Ring\n3x Necron Warrior\n1 Lightning Bolt\n")
    kinds = [("token" if d["units"][k].get("is_token") else d["units"][k]["name"]) for k in d["order"]]
    assert kinds == ["Sol Ring", "Lightning Bolt", "token", "token"]                                      # the two real cards first, in list order; then every token, together
