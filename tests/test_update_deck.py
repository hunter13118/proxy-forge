"""Reading an edited list into the same deck: no card that is still in it loses its art, and a card taken out and put back gets its art back."""
from proxy_forge import config, picklist, printings, store
from proxy_forge.engine import Engine, Job
import test_archive as ta


class NoCards:
    def refresh_bulk(self, *a, **k): return 0
    def lookup(self, name): return None
    def count(self): return 0
    def age(self): return None


def engine(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    p = printings.Printings(tmp_path / "t.sqlite", transport=ta.tp.transport(ta.token_cards()))
    p.build()
    return Engine(scry=NoCards(), start=False, printings=p, scan_transport=ta.img_transport())


def test_adding_a_card_keeps_every_other_cards_art_and_settings(tmp_path, monkeypatch):
    eng = engine(tmp_path, monkeypatch)
    d = store.new_deck("t", "", "classic", True)
    did = d["id"]
    eng._import(Job("import", did), did, "2 Necron Warrior\n")
    k = store.get_deck(did)["order"][0]
    mine = {"art": "abc.png", "art_shape": "portrait", "prompt": "masterpiece, a prompt", "scene": {"scene": "s", "tags": []}, "seed": 4242, "subjects": ["robin"], "status": "drawn", "desc_box": {"mode": "custom", "height": 90},
            "locked": True, "art_source": "forge", "note": "AI art, chosen by hand"}
    store.update_deck(did, lambda x: (x["units"][k].update(mine), x.update(sb_pairs={k: "other"}, art_policy={**x.get("art_policy", {}), "source": "forge"})))
    eng._import(Job("import", did), did, "2 Necron Warrior\n1 Insect\n", merge=True)
    after = store.get_deck(did)
    assert len(after["order"]) == 2 and k in after["order"]
    assert all(after["units"][k][f] == v for f, v in mine.items())                                 # nothing reset
    assert after["units"][k]["copies"] == 2 and after["sb_pairs"] == {k: "other"}                 # the deck's own settings stay too
    new = next(u for x, u in after["units"].items() if x != k)
    assert new["art"] == "" and new["status"] == "new" and new["prompt"] == ""                    # only the new card starts empty
    assert after["text"] == "2 Necron Warrior\n1 Insect\n"


def test_a_card_taken_out_and_put_back_gets_its_art_back(tmp_path, monkeypatch):
    eng = engine(tmp_path, monkeypatch)
    did = store.new_deck("t", "", "classic", True)["id"]
    eng._import(Job("import", did), did, "2 Necron Warrior\n1 Insect\n")
    k = next(x for x, u in store.get_deck(did)["units"].items() if u["name"] == "Necron Warrior")
    store.update_deck(did, lambda x: x["units"][k].update(art="keep.png", prompt="p", seed=9, status="drawn"))
    eng._import(Job("import", did), did, "1 Insect\n", merge=True)
    gone = store.get_deck(did)
    assert k not in gone["units"] and gone["shelf"][k]["art"] == "keep.png"
    eng._import(Job("import", did), did, "1 Insect\n3 Necron Warrior\n", merge=True)
    back = store.get_deck(did)
    assert back["units"][k]["art"] == "keep.png" and back["units"][k]["seed"] == 9 and back["units"][k]["copies"] == 3 and k not in back["shelf"]


def test_an_edited_list_goes_back_to_the_owners_own_lines_under_the_picks():
    original = "Deck\n4 Lightning Bolt\n1 Sol Ring\n"
    groups = [{"names": {"lightning bolt"}, "whole": False, "picks": [{"set": "sld", "number": "9", "main": 1, "sb": 0}]}, {"names": {"sol ring"}, "whole": True, "picks": [{"set": "cmm", "number": "410", "main": 1, "sb": 0}]}]
    text, _, origin = picklist.apply_origin(original, groups)
    assert text == "Deck\n1 Lightning Bolt (SLD) 9\n3 Lightning Bolt\n1 Sol Ring (CMM) 410\n"
    edited = text + "1 Island\n"                                                                  # the owner adds a card to what they see
    assert picklist.unpick(original, text, origin, edited) == "Deck\n4 Lightning Bolt\n1 Sol Ring\n1 Island\n"
    assert picklist.unpick(original, text, [], edited) == edited                                   # no record of where lines came from: as typed


def test_the_update_route_refuses_an_empty_list_and_an_unknown_deck(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from proxy_forge.app import create_app
    eng = engine(tmp_path, monkeypatch)
    did = store.new_deck("t", "", "classic", True)["id"]
    c = TestClient(create_app(eng))
    assert c.post(f"/api/decks/{did}/update", json={"text": "  "}).status_code == 400
    assert c.post("/api/decks/nope/update", json={"text": "1 Sol Ring"}).status_code == 404
    r = c.post(f"/api/decks/{did}/update", json={"text": "2 Necron Warrior", "name": " New name "})
    assert r.status_code == 200 and r.json()["deck"] == did and r.json()["job"]["kind"] == "import"
