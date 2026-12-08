"""Ranking priorities (a set before price ...) and forcing new art onto chosen cards of a deck, and the Loupe listing every printing. No network."""
import pytest

import test_archive as ta
import test_printings as tp
from proxy_forge import config, printings, resolver, store, vault, force
from proxy_forge.engine import Engine, Job

PRICE = lambda usd, foil=None: {"usd": usd, "usd_foil": foil, "usd_etched": None, "eur": None, "eur_foil": None}


def deck_cards():
    cs = [
        tp.card("Mythic", "mh3", "1", ill="m1", prices=PRICE("10.00", "12.00")),
        tp.card("Mythic", "mh3", "300z", ill="m2", border_color="borderless", promo_types=["serialized"], prices=PRICE("3000.00")),
        tp.card("Mythic", "cmm", "5", ill="m3", frame_effects=["showcase"], prices=PRICE("40.00")),
        tp.card("Mythic", "sld", "99", ill="m4", border_color="borderless", prices=PRICE("5.00")),
        tp.card("Plain", "mh3", "7", ill="p1", prices=PRICE("1.00", "2.00")),
        tp.card("Plain", "sld", "7", ill="p2", border_color="borderless", prices=PRICE("0.50")),
        tp.card("NoSld", "mh3", "8", ill="n1", prices=PRICE("1.00", "2.00")),
        tp.card("NoSld", "cmm", "8", ill="n2", frame_effects=["extendedart"], prices=PRICE("20.00")),
        tp.card("Unpriced", "mh3", "9", ill="u1", prices=PRICE(None)),
        tp.card("Unpriced", "sld", "9", ill="u2", border_color="borderless", prices=PRICE(None)),
        tp.card("Fully", "mh3", "11", ill="f1", prices=PRICE("10.00")),
        tp.card("Fully", "pip", "500", ill="f2", full_art=True, prices=PRICE("5.00")),
        tp.card("Fully", "ltr", "500", ill="f3", full_art=True, prices=PRICE("50.00")),
        tp.card("Fully", "ltr", "501", ill="f4", frame_effects=["extendedart"], prices=PRICE("80.00")),
        tp.card("Gone", "mh3", "10", ill="g1", image_status="placeholder", prices=PRICE("9.00")),
    ]
    for c in cs:
        c["image_uris"] = {k: f"https://cards.scryfall.io/{k}/{c['id']}.{'png' if k == 'png' else 'jpg'}" for k in ("png", "normal", "art_crop")}
    return cs


@pytest.fixture
def pr(tmp_path):
    p = printings.Printings(tmp_path / "f.sqlite", transport=tp.transport(deck_cards()))
    p.build()
    return p


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    p = printings.Printings(tmp_path / "f.sqlite", transport=tp.transport(deck_cards()))
    p.build()
    return Engine(start=False, printings=p, scan_transport=ta.img_transport([]))


def pol(**kw):
    return {**resolver.DEFAULT_POLICY, "source": "vault", "sets": [], **kw}


SLD_THEN_PRICE = [{"kind": "set", "sets": ["sld"]}, {"kind": "price", "dir": "high"}]


def hung(pr, name, set_code, cn, **kw):
    """A deck unit already hanging on a printing."""
    p = pr.by_set_cn(set_code, cn)
    oid = p["oracle_id"]
    return {**ta.unit(name, oid, key=f"{name}-0"), "art_source": "vault", "printing": {**resolver.brief(p), "why": "test", "fallback": False}, **kw}


def deck_of(*units):
    return {"units": {u["key"]: u for u in units}, "order": [u["key"] for u in units]}


# ------------------------------------------------------------------------------------------------------------------------------------------------------------- ranking
def test_a_set_criterion_beats_price_and_price_is_the_fallback(pr):
    mine = pol(priority=SLD_THEN_PRICE)
    r = vault.pick(pr, ta.unit("Mythic", "o-mythic"), mine)
    assert r["printing"]["set_code"] == "sld" and r["price"]["amount"] == 5.0 and "in SLD" in r["why"] and not r["fallback"]       # the cheap SLD art beats the $40 showcase
    assert vault.pick(pr, ta.unit("Mythic", "o-mythic"), pol())["printing"]["set_code"] == "cmm"                                   # without the priority: the priciest, as before
    r = vault.pick(pr, ta.unit("NoSld", "o-nosld"), mine)                                                                          # no SLD art: the next criterion decides
    assert r["printing"]["set_code"] == "cmm" and r["price"]["amount"] == 20.0
    r = vault.pick(pr, ta.unit("Unpriced", "o-unpriced"), mine)                                                                    # no price needed for the set to win
    assert r["printing"]["set_code"] == "sld" and r["price"] is None


def test_criteria_stack_in_order(pr):
    ranked = vault.appraise(pr, "o-mythic", pol(priority=[{"kind": "set", "sets": ["cmm"]}, {"kind": "set", "sets": ["sld"]}, {"kind": "price", "dir": "low"}]))
    assert [r["printing"]["set_code"] for r in ranked] == ["cmm", "sld", "mh3"]
    assert [r["printing"]["set_code"] for r in vault.appraise(pr, "o-mythic", pol(priority=[{"kind": "price", "dir": "low"}]))] == ["sld", "mh3", "cmm"]
    assert vault.appraise(pr, "o-mythic", pol(priority=[{"kind": "treatment", "value": "borderless"}, {"kind": "price", "dir": "high"}]))[0]["printing"]["set_code"] == "sld"


def test_looks_in_priority_order_then_priciest(pr):
    # Mythic: regular $10 (mh3), borderless serialized (hidden by default), showcase $40 (cmm), borderless $5 (sld). NoSld: regular $1, extended $20.
    order = lambda looks, oid="o-mythic": [r["treatment"] for r in vault.appraise(pr, oid, pol(priority=[{"kind": "looks", "order": looks}, {"kind": "price", "dir": "high"}]))]
    assert order(["borderless", "showcase"])[:2] == ["borderless", "showcase"]                      # the cheap borderless art beats the $40 showcase because it is listed first
    assert order(["showcase", "borderless"])[:2] == ["showcase", "borderless"]
    assert order(["extended", "borderless"], "o-nosld")[0] == "extended"
    ranked = vault.appraise(pr, "o-nosld", pol(priority=[{"kind": "looks", "order": ["borderless"]}, {"kind": "price", "dir": "high"}]))
    assert ranked[0]["printing"]["set_code"] == "cmm"                                                # none of the listed looks: the priciest decides
    assert "borderless > showcase looks" in vault.describe(vault.normalize([{"kind": "looks", "order": ["Borderless", "showcase", "borderless"]}, {"kind": "price"}]))


def test_a_look_can_carry_its_own_set_order(pr):
    def best(order, direction="high"):
        r = vault.appraise(pr, "o-fully", pol(priority=[{"kind": "looks", "order": order}, {"kind": "price", "dir": direction}]))
        return [(x["printing"]["set_code"], x["treatment"]) for x in r]
    assert best(["fullart"])[0] == ("ltr", "fullart")                                                    # no sub-order: the priciest full art
    assert best([{"look": "fullart", "sets": ["pip", "ltr"]}])[:2] == [("pip", "fullart"), ("ltr", "fullart")]   # PIP over LTR although it is cheaper
    assert best([{"look": "fullart", "sets": ["ltr", "pip"]}])[0] == ("ltr", "fullart")
    assert best([{"look": "fullart", "sets": ["pip"]}, {"look": "extended"}])[:3] == [("pip", "fullart"), ("ltr", "fullart"), ("ltr", "extended")]   # a set not listed still follows its look
    assert best([{"look": "extended"}, {"look": "fullart", "sets": ["pip"]}])[0] == ("ltr", "extended")
    d = deck_of(hung(pr, "Fully", "mh3", "11"))
    plan = force.plan(pr, d, pol(), {"everything": True}, [{"kind": "looks", "order": [{"look": "fullart", "sets": ["pip", "ltr"]}]}, {"kind": "price", "dir": "high"}])
    assert [(c["to"]["set"], c["to"]["cn"]) for c in plan["changes"]] == [("pip", "500")]
    assert "fullart (PIP/LTR) looks" in vault.describe(vault.normalize([{"kind": "looks", "order": [{"look": "fullart", "sets": ["pip", "ltr"]}]}]))


def test_avoid_pushes_a_look_last_but_does_not_forbid_it(pr):
    avoid = [{"kind": "avoid", "looks": ["regular"]}, {"kind": "price", "dir": "high"}]
    r = vault.pick(pr, ta.unit("Mythic", "o-mythic"), pol(priority=avoid))
    assert r["printing"]["set_code"] == "cmm" and "not regular" in r["why"]                          # the priciest non-regular (showcase $40; the $3000 one is serialized)
    cheap = [{"kind": "avoid", "looks": ["showcase", "borderless", "extended"]}, {"kind": "price", "dir": "high"}]
    assert vault.pick(pr, ta.unit("Mythic", "o-mythic"), pol(priority=cheap))["printing"]["set_code"] == "mh3"   # only the regular one is left to use
    assert vault.pick(pr, ta.unit("Plain", "o-plain"), pol(priority=avoid))["printing"]["set_code"] == "sld"      # the cheap borderless beats the dearer regular
    only = vault.pick(pr, ta.unit("Unpriced", "o-unpriced"), pol(priority=[{"kind": "avoid", "looks": ["regular", "borderless"]}]))
    assert only["printing"] is not None                                                              # nothing but avoided looks: still gets one
    d = deck_of(hung(pr, "Plain", "mh3", "7"), hung(pr, "Gone", "mh3", "10"))
    plan = force.plan(pr, d, pol(), {"everything": True}, avoid)
    assert [(c["key"], c["to"]["set"]) for c in plan["changes"]] == [("Plain-0", "sld")]
    with pytest.raises(ValueError):
        vault.normalize([{"kind": "avoid", "looks": []}])


def test_looks_criterion_is_normalized():
    assert vault.normalize([{"kind": "looks", "order": [" FullArt ", "extended", "fullart", ""]}]) == [{"kind": "looks", "order": [{"look": "fullart", "sets": []}, {"look": "extended", "sets": []}]}]
    assert vault.normalize([{"kind": "looks", "order": [{"look": "FullArt", "sets": " PIP, ltr pip"}, "extended"]}]) == [
        {"kind": "looks", "order": [{"look": "fullart", "sets": ["pip", "ltr"]}, {"look": "extended", "sets": []}]}]
    with pytest.raises(ValueError):
        vault.normalize([{"kind": "looks", "order": []}])


def test_force_plan_with_a_looks_rule(pr):
    d = deck_of(hung(pr, "Mythic", "mh3", "1"), hung(pr, "NoSld", "mh3", "8"))
    p = force.plan(pr, d, pol(), {"everything": True}, [{"kind": "looks", "order": ["extended", "showcase"]}, {"kind": "price", "dir": "high"}])
    to = {c["key"]: c["to"]["set"] for c in p["changes"]}
    assert to == {"Mythic-0": "cmm", "NoSld-0": "cmm"}                                                # the showcase and the extended art, over the dearer or cheaper alternatives


def test_normalize_rejects_what_it_does_not_know():
    assert vault.normalize([{"kind": "set", "sets": [" SLD "]}, {"kind": "price", "dir": "low"}, {"kind": "price"}]) == [
        {"kind": "set", "sets": ["sld"]}, {"kind": "price", "dir": "low"}, {"kind": "price", "dir": "high"}]
    for bad in ([{"kind": "cheese"}], [{"kind": "set", "sets": []}], [{"kind": "treatment"}], ["price"]):
        with pytest.raises(ValueError):
            vault.normalize(bad)


# ------------------------------------------------------------------------------------------------------------------------------------------------------------- the plan
def test_below_a_price_reworks_cheap_cards_to_the_top_of_the_ranking(pr):
    d = deck_of(hung(pr, "Mythic", "mh3", "1"), hung(pr, "Plain", "mh3", "7"), hung(pr, "NoSld", "mh3", "8"), hung(pr, "NoSld2", "cmm", "8"))
    d["units"]["NoSld2"] = d["units"].pop("NoSld2-0") | {"key": "NoSld2"}
    d["order"][3] = "NoSld2"
    out = force.plan(pr, d, pol(), {"below": 15}, SLD_THEN_PRICE)
    got = {c["key"]: (c["to"]["set"], c["to"]["amount"]) for c in out["changes"]}
    assert got == {"Mythic-0": ("sld", 5.0), "Plain-0": ("sld", 0.5), "NoSld-0": ("cmm", 20.0)}       # NoSld2 hangs on a $20 card: not below 15
    assert out["skipped"] == {"not a target": 1} and out["checked"] == 4
    m = next(c for c in out["changes"] if c["key"] == "Mythic-0")
    assert m["from"]["set"] == "mh3" and m["from"]["amount"] == 12.0 and m["from"]["finish"] == "foil"      # the price of the printing it hangs on now, best finish


def test_outside_sets_and_ties_are_left_alone(pr):
    d = deck_of(hung(pr, "Mythic", "sld", "99"), hung(pr, "NoSld", "mh3", "8"), hung(pr, "Plain", "mh3", "7"))
    out = force.plan(pr, d, pol(), {"outside": ["sld"]}, [{"kind": "set", "sets": ["sld"]}])
    assert [c["key"] for c in out["changes"]] == ["Plain-0"]                                           # Mythic is already SLD; NoSld has no SLD art, so nothing is better
    assert out["skipped"] == {"not a target": 1, "already as good as it gets": 1}


def test_everything_and_the_switches(pr):
    ai = {**ta.unit("Mythic", "o-mythic", key="ai"), "art_source": "forge", "printing": None}
    hand = hung(pr, "Plain", "mh3", "7", locked=True)
    tok = hung(pr, "NoSld", "mh3", "8", is_token=True)
    d = deck_of(ai, hand, tok)
    out = force.plan(pr, d, pol(), {"everything": True}, SLD_THEN_PRICE)
    assert out["changes"] == [] and out["skipped"] == {"AI art": 1, "hung by hand": 1, "token": 1}
    out = force.plan(pr, d, pol(), {"everything": True, "include_ai": True, "include_locked": True}, SLD_THEN_PRICE)
    assert {c["key"]: c["to"]["set"] for c in out["changes"]} == {"ai": "sld", "Plain-0": "sld"}
    assert next(c for c in out["changes"] if c["key"] == "ai")["from"] is None
    assert [c["key"] for c in force.plan(pr, d, pol(), {"everything": True, "include_ai": True, "include_locked": True, "keys": ["Plain-0"]}, SLD_THEN_PRICE)["changes"]] == ["Plain-0"]


def test_an_unpriced_printing_counts_as_worth_nothing_and_a_serialized_pick_is_not_made(pr):
    d = deck_of(hung(pr, "Unpriced", "mh3", "9"), hung(pr, "Mythic", "mh3", "1"))
    out = force.plan(pr, d, pol(), {"below": 1}, [{"kind": "price", "dir": "high"}])
    assert out["changes"] == [] and out["skipped"] == {"already as good as it gets": 1, "not a target": 1}      # it is "worth nothing", but there is no priced art to move to
    top = force.plan(pr, deck_of(hung(pr, "Mythic", "mh3", "1")), pol(), {"everything": True}, [{"kind": "price", "dir": "high"}])["changes"][0]
    assert top["to"]["set"] == "cmm"                                                                  # not the $3000 numbered card (Vault's switch is off)
    top = force.plan(pr, deck_of(hung(pr, "Mythic", "mh3", "1")), pol(vault={"serialized": True}), {"everything": True}, [{"kind": "price", "dir": "high"}])["changes"][0]
    assert top["to"]["amount"] == 3000.0


def test_the_plan_asks_for_what_it_needs(pr):
    d = deck_of(hung(pr, "Mythic", "mh3", "1"))
    with pytest.raises(force.ForceError):
        force.plan(pr, d, pol(), {"below": 5}, [])
    with pytest.raises(force.ForceError):
        force.plan(pr, d, pol(), {}, SLD_THEN_PRICE)


# ------------------------------------------------------------------------------------------------------------------------------------------------------------- engine + routes
def test_force_art_hangs_locks_prices_and_draws(env):
    eng = env
    d = store.new_deck("t", "", "classic", False)
    units = [ta.unit("Mythic", "o-mythic"), ta.unit("Plain", "o-plain")]
    store.update_deck(d["id"], lambda x: x.update(units={u["key"]: u for u in units}, order=[u["key"] for u in units], status="ready", art_policy=pol(sets=["mh3"], source="archive")))
    eng._apply(Job("art", d["id"], "net"), d["id"], None)
    assert store.get_deck(d["id"])["units"]["o-mythic-0"]["printing"]["set"] == "mh3"
    plan = force.plan(eng.prt, store.get_deck(d["id"]), pol(), {"below": 100}, SLD_THEN_PRICE)
    assert len(plan["changes"]) == 2
    eng.force_art(d["id"], plan["changes"])
    eng._qs["net"].get()[1](Job("pin", d["id"], "net"))
    u = store.get_deck(d["id"])["units"]["o-mythic-0"]
    assert u["printing"]["set"] == "sld" and u["locked"] and u["price"]["amount"] == 5.0 and u["printing"]["why"].startswith("forced:")
    assert eng.ensure_card(d["id"], "o-mythic-0").exists()
    eng._apply(Job("art", d["id"], "net"), d["id"], pol(sets=["cmm"], source="archive"))                  # re-resolving the deck leaves forced cards alone
    assert store.get_deck(d["id"])["units"]["o-mythic-0"]["printing"]["set"] == "sld"


def test_routes_preview_apply_and_the_loupe_lists_everything(env):
    from fastapi.testclient import TestClient

    from proxy_forge.app import create_app
    eng = env
    d = store.new_deck("t", "", "classic", False)
    u = ta.unit("Mythic", "o-mythic")
    store.update_deck(d["id"], lambda x: x.update(units={u["key"]: u}, order=[u["key"]], status="ready",
                                                  art_policy=pol(sets=["mh3"], vault={"scope": True, "serialized": False})))                 # switches that rank, and must not hide
    eng._apply(Job("art", d["id"], "net"), d["id"], None)
    c = TestClient(create_app(eng))
    v = c.get(f"/api/decks/{d['id']}/units/o-mythic-0/printings").json()
    sets = {p["set"] for x in v["variants"] for p in x["printings"]}
    assert sets == {"mh3", "cmm", "sld"} and len(v["variants"]) == 4                                   # the scope switch hides nothing here ...
    ser = next(p for x in v["variants"] for p in x["printings"] if p["cn"] == "300z")
    assert ser["flags"] == ["serialized"]                                                                # ... and the numbered card is there, marked
    body = {"below": 100, "priority": SLD_THEN_PRICE}
    pv = c.post(f"/api/decks/{d['id']}/force-art/preview", json=body).json()
    assert [x["to"]["set"] for x in pv["changes"]] == ["sld"]
    assert c.post(f"/api/decks/{d['id']}/force-art/preview", json={"below": 100}).status_code == 400
    assert c.post(f"/api/decks/{d['id']}/force-art/preview", json={"priority": SLD_THEN_PRICE}).status_code == 400
    assert c.post(f"/api/decks/{d['id']}/force-art", json={**body, "keys": []}).status_code == 400   # nothing selected, nothing to do
    assert c.post(f"/api/decks/{d['id']}/force-art", json=body).json()["changes"] == 1
    assert c.put(f"/api/decks/{d['id']}/art-policy", json={"source": "vault", "priority": [{"kind": "nope"}]}).status_code == 400
    assert c.put(f"/api/decks/{d['id']}/art-policy", json={"source": "vault", "priority": SLD_THEN_PRICE}).json()["job"]["queue"] == "net"
