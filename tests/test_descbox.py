"""The description box setting: saved per deck and per card, validated, and a changed setting redraws the card (a stale picture is never served)."""
import time

from fastapi.testclient import TestClient

from proxy_forge import store
from proxy_forge.app import create_app
from proxy_forge.engine import Engine
from test_archive import env, make_deck, unit  # noqa: F401


def test_deck_and_card_settings_are_saved_validated_and_redraw_the_card(env):
    eng, _ = env
    tok = {**unit("Drake", "o-drake", type_line="Token Creature — Drake"), "is_token": True, "oracle_text": "Flying", "power": "2", "toughness": "2", "art_source": "forge"}
    did = make_deck(eng, tok)
    c = TestClient(create_app(eng))
    k = tok["key"]
    first = eng.ensure_card(did, k)
    base = first.read_bytes()
    assert c.patch(f"/api/decks/{did}", json={"desc_box": {"mode": "nonsense"}}).status_code == 400
    assert c.patch(f"/api/decks/{did}/units/{k}", json={"desc_box": {"mode": "fit"}}).status_code == 200
    assert store.get_deck(did)["units"][k]["desc_box"] == {"mode": "fit"}
    time.sleep(0.05)
    r = c.patch(f"/api/decks/{did}", json={"desc_box": {"mode": "custom", "height": 999}})
    assert r.status_code == 200 and "job" in r.json()
    assert store.get_deck(did)["desc_box"] == {"mode": "custom", "height": 600}                    # capped
    assert c.patch(f"/api/decks/{did}/units/{k}", json={"desc_box": {"mode": "deck"}}).status_code == 200
    d = store.get_deck(did)
    assert "desc_box" not in d["units"][k] and d["desc_stamp"] > 0                                  # the card follows the deck again
    eng.ensure_card(did, k)
    assert first.read_bytes() != base                                                               # the deck's setting reached the picture
    c.patch(f"/api/decks/{did}/units/{k}", json={"desc_box": {"mode": "template"}})
    assert eng.card_unit(store.get_deck(did), store.get_deck(did)["units"][k])["desc_box"] == {"mode": "template"}
