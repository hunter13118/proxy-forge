"""The two-sided sideboard: which cards are the sideboard's, which of them are paired, and that the pairs print as one sleeve each (never losing or doubling a card)."""
import pytest
from fastapi.testclient import TestClient

from proxy_forge import resolver, sideboard, store
from proxy_forge.app import create_app
from proxy_forge.engine import resolve_deck
from test_archive import env, make_deck, unit  # noqa: F401


def sb(u, n):
    return {**u, "sb": n}


def deck_of(*units, pairs=None):
    return {"units": {u["key"]: u for u in units}, "order": [u["key"] for u in units], "sb_pairs": pairs or {}}


NEG, DUR, SOL = (sb(unit("Negate", "o-negate"), 0), sb(unit("Duress", "o-duress"), 0), unit("Sol Ring", "o-sol-ring"))


def cards(neg=2, dur=1, main_neg=0):
    return (sb(unit("Negate", "o-negate", copies=neg + main_neg), neg), sb(unit("Duress", "o-duress", copies=dur), dur), sb(unit("Sol Ring", "o-sol-ring", copies=3), 0))


def test_legacy_decks_get_their_sideboard_copies_from_the_list():
    d = {"units": {"a-0": unit("Negate", "a", copies=3), "b-0": unit("Sol Ring", "b")},
         "entries": [{"section": "main", "qty": 1, "keys": ["a-0"]}, {"section": "sideboard", "qty": 2, "keys": ["a-0"]}, {"section": "main", "qty": 1, "keys": ["b-0"]}]}
    sideboard.annotate(d)
    assert d["units"]["a-0"]["sb"] == 2 and d["units"]["b-0"]["sb"] == 0
    d["units"]["a-0"]["sb"] = 1
    sideboard.annotate(d)                                                                      # what is recorded is not guessed again
    assert d["units"]["a-0"]["sb"] == 1


def test_only_sideboard_cards_may_be_paired_and_each_only_once():
    neg, dur, sol = cards()
    d = deck_of(neg, dur, sol)
    assert sideboard.validate(d, {neg["key"]: dur["key"]}, True) == {neg["key"]: dur["key"]}
    for bad in ({neg["key"]: sol["key"]}, {sol["key"]: neg["key"]}, {neg["key"]: neg["key"]}, {neg["key"]: "nope"}):
        with pytest.raises(ValueError):
            sideboard.validate(d, bad, True)
    third = sb(unit("Disenchant", "o-dis"), 1)
    d = deck_of(neg, dur, third)
    with pytest.raises(ValueError, match="one pair"):
        sideboard.validate(d, {neg["key"]: dur["key"], third["key"]: dur["key"]}, True)


def test_a_token_goes_on_the_back_of_another_token_wherever_the_list_put_it():
    t1 = {**unit("Treasure", "o-treasure", copies=3), "is_token": True}
    t2 = {**unit("Clue", "o-clue", copies=2), "is_token": True}
    neg, _, sol = cards()
    d = deck_of(t1, t2, neg, sol)
    assert sideboard.validate(d, {t1["key"]: t2["key"]}, True) == {t1["key"]: t2["key"]}          # no sideboard anywhere
    d["sb_pairs"] = {t1["key"]: t2["key"]}
    assert sideboard.live_pairs(d) == [(t1["key"], t2["key"], 2)]                                  # as many sleeves as the scarcer token has copies
    assert sideboard.validate(d, {t1["key"]: neg["key"]}, True)                                    # a token may sit behind a sideboard card too
    with pytest.raises(ValueError):
        sideboard.validate(d, {t1["key"]: sol["key"]}, True)                                      # but an ordinary main-deck card may not


def test_a_double_faced_card_already_has_a_back_so_it_is_left_out_while_that_is_on():
    a = {**sb(unit("Delver", "o-delver", key="o-delver-0"), 1), "faces": 2}
    neg = sb(unit("Negate", "o-negate"), 1)
    d = deck_of(a, neg)
    assert not sideboard.eligible(d, a["key"], True) and sideboard.eligible(d, a["key"], False)


def test_sleeves_are_as_many_as_both_cards_have_in_the_sideboard():
    neg, dur, _ = cards(neg=2, dur=1)
    d = deck_of(neg, dur, pairs={neg["key"]: dur["key"]})
    assert sideboard.live_pairs(d) == [(neg["key"], dur["key"], 1)]                              # the second Negate has no partner
    assert sideboard.live_pairs(d, copies=False) == [(neg["key"], dur["key"], 1)]
    neg, dur, _ = cards(neg=2, dur=2, main_neg=2)
    d = deck_of(neg, dur, pairs={neg["key"]: dur["key"]})
    assert sideboard.live_pairs(d) == [(neg["key"], dur["key"], 2)]                              # the two in the main deck never go on a sleeve
    d["sb_pairs"] = {neg["key"]: "gone"}
    assert sideboard.live_pairs(d) == []


def test_pairs_print_as_one_slot_and_no_card_is_lost(env):
    eng, _ = env
    neg, dur, sol = cards(neg=2, dur=1, main_neg=1)                                              # Negate: 3 copies, 2 in the sideboard
    did = make_deck(eng, sol, neg, dur)
    store.update_deck(did, lambda x: x.update(sb_pairs={neg["key"]: dur["key"]}, back={"mode": "funny", "funny": "duck", "dfc": True}))
    out = eng.print_pairs(did, True, False, duplex=True)
    neg_png, dur_png = eng.ensure_card(did, neg["key"]), eng.ensure_card(did, dur["key"])
    assert (neg_png, dur_png) in out                                                             # one two-sided sleeve: Negate in front, Duress behind
    assert sum(1 for f, _ in out if f == neg_png) == 3 and sum(1 for f, _ in out if f == dur_png) == 0       # 1 sleeve + 2 single Negate; the Duress is on the back
    assert sum(1 for f, b in out if f == neg_png and b == dur_png) == 1
    assert sum(1 for f, _ in out if f == eng.ensure_card(did, sol["key"])) == 3
    assert len(out) == 3 + 3                                                                       # Sol Ring x3, the sleeve, and two single Negate
    assert all(b is not None for _, b in out)                                                    # every sleeve slot has a back: the pair's, or the deck's duck
    one = eng.print_pairs(did, False, False, duplex=True)
    assert [f for f, _ in one].count(neg_png) == 1 and (neg_png, dur_png) in one and len(one) == 2   # one of each: Sol Ring, and the sleeve
    plain = eng.print_pairs(did, True, False, duplex=False)                                     # not two-sided: every card on its own
    assert len(plain) == 3 + 3 + 1 and all(b is None for _, b in plain)


def test_the_pairs_route_saves_and_refuses(env):
    eng, _ = env
    neg, dur, sol = cards()
    did = make_deck(eng, neg, dur, sol)
    c = TestClient(create_app(eng))
    ok = c.put(f"/api/decks/{did}/sideboard-pairs", json={"pairs": {neg["key"]: dur["key"]}})
    assert ok.status_code == 200 and store.get_deck(did)["sb_pairs"] == {neg["key"]: dur["key"]}
    assert c.put(f"/api/decks/{did}/sideboard-pairs", json={"pairs": {neg["key"]: sol["key"]}}).status_code == 400
    assert store.get_deck(did)["sb_pairs"] == {neg["key"]: dur["key"]}                           # a refused change leaves the old pairs
    assert c.put(f"/api/decks/{did}/sideboard-pairs", json={"pairs": {}}).json() == {"pairs": {}}


def test_a_split_by_pinned_printing_keeps_each_part_sideboard_count():
    u = {**unit("Negate", "o-negate", copies=3), "sb": 2, "pins": [{"set": "mh3", "number": "1", "qty": 2, "sb": 2}, {"set": "cmm", "number": "2", "qty": 1, "sb": 0}]}

    class Pr:                                                                                    # resolve_unit is not the point here
        pass
    from proxy_forge import engine
    orig = resolver.resolve_unit
    resolver.resolve_unit = lambda pr, u, pol: {"printing": None, "why": "x", "fallback": True}
    try:
        out = resolve_deck(Pr(), {"units": {u["key"]: dict(u)}, "order": [u["key"]]}, {**resolver.DEFAULT_POLICY, "source": "archive", "sets": ["mh3"]})
    finally:
        resolver.resolve_unit = orig
    assert [(out["units"][k]["copies"], out["units"][k]["sb"]) for k in out["order"]] == [(2, 2), (1, 0)]


def test_import_records_which_copies_are_the_sideboards(tmp_path, monkeypatch):
    from proxy_forge import config, printings
    from proxy_forge.engine import Engine, Job
    import test_archive as ta
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    p = printings.Printings(tmp_path / "t.sqlite", transport=ta.tp.transport(ta.token_cards()))
    p.build()

    class NoCards:
        def refresh_bulk(self, *a, **k): return 0
        def lookup(self, name): return None
        def count(self): return 0
        def age(self): return None
    eng = Engine(scry=NoCards(), start=False, printings=p, scan_transport=ta.img_transport())
    d = store.new_deck("t", "", "classic", True)
    eng._import(Job("import", d["id"]), d["id"], "2 Necron Warrior\nSideboard\n1 Necron Warrior\n")      # in the main deck and the sideboard at once
    deck = store.get_deck(d["id"])
    (u,) = [deck["units"][k] for k in deck["order"]]
    assert (u["copies"], u["sb"]) == (3, 1)


def test_a_listed_treasure_is_a_treasure_token_not_the_double_faced_one_scryfalls_lookup_lands_on(tmp_path, monkeypatch):
    from proxy_forge import config, printings
    from proxy_forge.engine import Engine, Job
    import test_archive as ta
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    cs = ta.token_cards()

    def tok(name, set_, cn, oid, layout="token", **kw):
        c = ta.tp.card(name, set_, cn, oid=oid, released="2024-01-01", layout=layout, type_line="Token", **kw)
        c["image_uris"] = {k: f"https://cards.scryfall.io/{k}/{c['id']}.jpg" for k in ("png", "normal", "art_crop")}
        return c
    dfc = tok("Vampire // Treasure", "tx", "1", "o-vt", layout="double_faced_token", ill="v")
    dfc["card_faces"] = [{"name": "Vampire", "oracle_id": "o-vt", "illustration_id": "v"}, {"name": "Treasure", "oracle_id": "o-vt", "illustration_id": "t"}]
    cs += [tok("Treasure", "tmh3", "5", "o-treasure", ill="t1"), tok("Treasure", "tmh2", "3", "o-treasure", ill="t2"), dfc]
    p = printings.Printings(tmp_path / "t.sqlite", transport=ta.tp.transport(cs))
    p.build()

    class Lookup:                                                                                # Scryfall's fuzzy lookup answers a face name with the double-faced token
        def refresh_bulk(self, *a, **k): return 0
        def lookup(self, name): return dfc
        def count(self): return 0
        def age(self): return None
    eng = Engine(scry=Lookup(), start=False, printings=p, scan_transport=ta.img_transport())
    d = store.new_deck("t", "", "classic", True)
    eng._import(Job("import", d["id"]), d["id"], "1 Treasure\n")
    deck = store.get_deck(d["id"])
    (u,) = [deck["units"][k] for k in deck["order"]]
    assert u["is_token"] and u["name"] == "Treasure" and u["oracle_id"] == "o-treasure" and u["faces"] == 1
    assert {x["oracle_id"] for x in p.tokens_named(u["name"])} == {"o-treasure"}                  # and the Loupe's pool holds Treasure tokens only


# ------------------------------------------------------------------------------------------------------------------------- "I hate double-sided cards": back faces like tokens
def dfc_pair(copies=2):
    front = {**unit("Delver of Secrets", "o-delver", copies=copies, key="o-delver-0"), "face": 0, "faces": 2}
    back = {**unit("Insectile Aberration", "o-delver", copies=copies, key="o-delver-1"), "face": 1, "faces": 2}
    return front, back


def test_with_the_split_setting_a_back_face_is_like_a_token_and_a_front_face_is_an_ordinary_card():
    front, back = dfc_pair(copies=3)
    tok = {**unit("Treasure", "o-treasure", copies=2, key="o-treasure-0"), "is_token": True}
    d = deck_of(front, back, tok, sb(unit("Negate", "o-negate", copies=1), 1))
    d["back"] = {"split": True}
    assert sideboard.eligible(d, back["key"], True) and sideboard.eligible(d, tok["key"], True)       # dfc "on" is ignored: no face is the back of another
    assert not sideboard.eligible(d, front["key"], False)                                             # the front is a main-deck card: not pairable
    assert sideboard.validate(d, {tok["key"]: back["key"]}, True) == {tok["key"]: back["key"]}       # a token with a back face behind it
    assert sideboard.validate(d, {back["key"]: "o-negate-0"}, True)                                   # a back face in front of a sideboard card
    assert sideboard.validate(d, {back["key"]: tok["key"]}, False)
    d["sb_pairs"] = {back["key"]: tok["key"]}
    assert sideboard.live_pairs(d) == [(back["key"], tok["key"], 2)]                                  # as many sleeves as the scarcer of the two has copies (3 and 2)
    d["back"] = {"split": False, "dfc": False}                                                        # switched off: a back face is a main-deck card again, the pair lapses
    assert not sideboard.eligible(d, back["key"], False) and sideboard.live_pairs(d) == []
    assert sideboard.is_back_face(back) and not sideboard.is_back_face(front) and not sideboard.is_back_face(unit("Sol Ring", "o-sol-ring"))


def test_the_split_setting_ends_the_dfc_setting_but_keeps_what_was_chosen(env):
    from proxy_forge.engine import Job
    eng, _ = env
    front, back = dfc_pair()
    did = make_deck(eng, front, back)
    store.update_deck(did, lambda x: x.update(back={"mode": "none", "dfc": True}))
    assert eng.back_cfg(store.get_deck(did))["dfc"] is True
    c = TestClient(create_app(eng))
    assert c.put(f"/api/decks/{did}/back", json={"split": True}).status_code == 200
    eng._qs["net"].get()[1](Job("back", did, "net"))
    d = store.get_deck(did)
    cfg = eng.back_cfg(d)
    assert cfg["split"] is True and cfg["dfc"] is False                                               # effective: no face is the back of another
    assert d["back"]["dfc"] is True and d["back"]["split"] is True                                    # stored: the user's own choice, for when split is switched off
    assert eng.back_cfg(d, raw=True)["dfc"] is True
    assert c.put(f"/api/decks/{did}/back", json={"split": False}).status_code == 200
    eng._qs["net"].get()[1](Job("back", did, "net"))
    assert eng.back_cfg(store.get_deck(did))["dfc"] is True                                           # switched off again: the old way is back as it was


def test_split_prints_every_face_as_a_card_and_a_back_face_can_sit_behind_a_token(env):
    eng, _ = env
    front, back = dfc_pair(copies=2)
    tok = {**unit("Treasure", "o-treasure", copies=2, key="o-treasure-0"), "is_token": True}
    did = make_deck(eng, front, back, tok)
    store.update_deck(did, lambda x: x.update(back={"mode": "funny", "funny": "duck", "dfc": True, "split": True}, sb_pairs={tok["key"]: back["key"]}))
    out = eng.print_pairs(did, True, False, duplex=True)
    f_png, b_png, t_png = (eng.ensure_card(did, k) for k in (front["key"], back["key"], tok["key"]))
    assert [bk.name for f, bk in out if f == f_png] == ["back.png"] * 2                               # the front is a card with the deck's back, not with its other face
    assert (t_png, b_png) in out and sum(1 for f, bk in out if f == t_png and bk == b_png) == 2      # the two Treasures each have an Insectile Aberration behind them
    assert not any(f == b_png for f, _ in out)                                                        # and the back face is not printed again on its own (it is on those backs)
    assert len(out) == 2 + 2
    store.update_deck(did, lambda x: x.update(sb_pairs={}))
    unpaired = eng.print_pairs(did, True, False, duplex=True)
    assert sum(1 for f, _ in unpaired if f == b_png) == 2 and len(unpaired) == 2 + 2 + 2             # no pair: every face is a card of its own, on the deck's back
    store.update_deck(did, lambda x: x.update(back={"mode": "funny", "funny": "duck", "dfc": True, "split": False}))
    both = eng.print_pairs(did, True, False, duplex=True)
    assert len(both) == 2 + 2 and all(f != b_png for f, _ in both)                                    # the old way: the other face is the back of its front
