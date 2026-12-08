"""Art chosen by hand is written back into the deck list, so importing the list again honors it."""
import pytest

from proxy_forge import deck as decklist, picklist, store
from proxy_forge.engine import Job
from test_archive import env, make_deck, pol, unit  # noqa: F401


def whole(name, set_, number):
    return {"names": {name.lower()}, "whole": True, "picks": [{"set": set_, "number": number, "main": 0, "sb": 0}]}


def split(name, *picks):
    return {"names": {name.lower()}, "whole": False, "picks": [{"set": s, "number": n, "main": m, "sb": b} for s, n, m, b in picks]}


def test_a_picked_card_gets_its_set_and_number_and_nothing_else_changes():
    text = "// my list\nCommander\n1 Atraxa [Commander{top}]\n\nDeck\nSol Ring\n4 Lightning Bolt (M10) 146 *F*\n2 Counterspell\n\nSideboard\nSB: 1 Negate\n1 Negate\n"
    out, n = picklist.apply(text, [whole("Sol Ring", "cmm", "410"), whole("Lightning Bolt", "2xm", "117"), whole("Negate", "mh2", "267"), whole("Atraxa", "c16", "28")])
    assert out == ("// my list\nCommander\n1 Atraxa (C16) 28 [Commander{top}]\n\nDeck\n1 Sol Ring (CMM) 410\n4 Lightning Bolt (2XM) 117 *F*\n2 Counterspell\n\n"
                   "Sideboard\nSB: 1 Negate (MH2) 267\n1 Negate (MH2) 267\n") and n == 5
    again, n2 = picklist.apply(out, [whole("Sol Ring", "cmm", "410"), whole("Lightning Bolt", "2xm", "117"), whole("Negate", "mh2", "267"), whole("Atraxa", "c16", "28")])
    assert again == out and n2 == 0                                                           # a line that already says so is left exactly as written
    back = {(e.name, e.section, e.set, e.number) for e in decklist.parse(out)}               # and the list still reads: the importer sees every pin
    assert ("Sol Ring", "main", "cmm", "410") in back and ("Negate", "sideboard", "mh2", "267") in back and ("Atraxa", "commander", "c16", "28") in back


def test_a_split_card_splits_its_line_and_leaves_the_other_copies_alone():
    text = "4 Lightning Bolt\n"
    out, _ = picklist.apply(text, [split("Lightning Bolt", ("sld", "9", 1, 0))])
    assert out == "1 Lightning Bolt (SLD) 9\n3 Lightning Bolt\n"
    out, _ = picklist.apply("2 Lightning Bolt (M10) 146\n2 Lightning Bolt\n", [split("Lightning Bolt", ("sld", "9", 2, 0))])
    assert out == "2 Lightning Bolt (M10) 146\n2 Lightning Bolt (SLD) 9\n"                    # copies that name another printing are not taken


def test_only_the_sideboard_copies_are_changed_when_only_they_were_hung():
    text = "Deck\n2 Negate\n\nSideboard\n2 Negate\n"
    out, _ = picklist.apply(text, [split("Negate", ("mh2", "267", 0, 2))])
    assert out == "Deck\n2 Negate\n\nSideboard\n2 Negate (MH2) 267\n"


def test_a_collector_number_the_list_cannot_spell_is_skipped():
    assert picklist.apply("1 Sol Ring\n", [whole("Sol Ring", "cmm", "4 10")]) == ("1 Sol Ring\n", 0)


def test_hanging_a_card_writes_it_into_the_list_and_putting_it_back_to_ai_undoes_it(env):
    eng, _ = env
    did = make_deck(eng, unit("Ragavan", "o-ragavan"), unit("Sol Ring", "o-sol-ring"))
    text = "1 Ragavan\n1 Sol Ring\n"
    store.update_deck(did, lambda d: d.update(text=text, entries=[{"qty": 1, "name": "Ragavan", "section": "main", "found": True, "keys": ["o-ragavan-0"]},
                                                                  {"qty": 1, "name": "Sol Ring", "section": "main", "found": True, "keys": ["o-sol-ring-0"]}]))
    eng._apply(Job("art", did, "net"), did, pol(sets=["mh3"]))
    assert store.get_deck(did)["text"] == text                                                  # nothing was chosen by hand yet
    p = store.get_deck(did)["units"]["o-ragavan-0"]["printing"]
    eng._hang(Job("pin", did, "net"), did, "o-ragavan-0", p["id"])
    d = store.get_deck(did)
    assert d["text"] == f"1 Ragavan ({p['set'].upper()}) {p['cn']}\n1 Sol Ring\n" and d["text_original"] == text
    r = eng.sync_list(did)
    assert r["cards"] == 1 and r["lines"] == 1 and store.get_deck(did)["text"] == d["text"]    # again: the same
    store.update_deck(did, lambda x: x["units"]["o-ragavan-0"].update(art_source="forge", printing=None, locked=True))      # what switching the card to AI art does
    eng.sync_list(did)
    assert store.get_deck(did)["text"] == text                                                  # back on AI art: the line is what was first pasted


def test_the_route_and_decks_without_a_kept_list(env):
    from fastapi.testclient import TestClient

    from proxy_forge.app import create_app
    eng, _ = env
    did = make_deck(eng, unit("Sol Ring", "o-sol-ring"))
    c = TestClient(create_app(eng))
    r = c.post(f"/api/decks/{did}/sync-list").json()
    assert r["lines"] == 0 and "no list" in r["note"]
    assert c.post("/api/decks/nope/sync-list").status_code == 404
