"""The printed token frame and its border styles (black, white, silver, borderless): drawn for tokens, chosen per deck, validated, and a change redraws the cards."""
import time

from fastapi.testclient import TestClient
from PIL import Image

from proxy_forge import render, store
from proxy_forge.app import create_app
from proxy_forge.engine import Engine
from test_archive import env, make_deck, unit  # noqa: F401

TOKEN = {"key": "t#0", "name": "Merfolk", "type_line": "Token Creature — Merfolk", "colors": ["U"], "oracle_text": "", "power": "1", "toughness": "1", "is_token": True}
ART = Image.linear_gradient("L").resize((400, 500)).convert("RGB")


def test_every_border_is_drawn_and_differs_at_the_card_edge():
    edge = {}
    for b in render.TOKEN_BORDERS:
        im = render.render(TOKEN, ART, render.token_template(b))
        assert im.size == (750, 1050)
        edge[b] = im.getpixel((10, 500))                                              # the border, left of the frame
    assert edge["black"] != edge["white"] != edge["silver"] and edge["white"][0] > 200 and sum(edge["black"]) < 60
    bled = render.render(TOKEN, ART, render.token_template("borderless")).getpixel((10, 500))
    assert bled != edge["black"] and bled != edge["white"]                            # the picture runs to the edge


def test_the_name_is_centred_and_a_textless_token_has_no_rules_box():
    tpl = render.layout(render.token_template("black"), TOKEN)
    assert tpl["textless"] and tpl["type_box"][1] > 800                              # the type line is at the foot, the picture above it
    with_text = render.layout(render.token_template("black"), {**TOKEN, "oracle_text": "Flying"})
    assert not with_text.get("textless") and with_text["text_box"][3] < 100          # a thin box for one line
    im = render.render(TOKEN, ART, render.token_template("black"))
    nx, ny, nw, nh = render.TOKEN_FRAME["name_box"]
    light = [x for x in range(nx, nx + nw) if sum(im.getpixel((x, ny + nh // 2))) > 600]
    assert light and abs((min(light) + max(light)) / 2 - (nx + nw / 2)) < 25         # white lettering around the middle of the plate


def test_tokens_wear_the_frame_and_other_cards_keep_the_template(env):
    eng, _ = env
    tok = {**unit("Merfolk", "o-merfolk", type_line="Token Creature — Merfolk"), "is_token": True, "art_source": "forge", "power": "1", "toughness": "1"}
    other = {**unit("Bolt", "o-bolt"), "art_source": "forge"}
    did = make_deck(eng, tok, other)
    d = store.get_deck(did)
    assert Engine.tpl_for(d, d["units"][tok["key"]])["style"] == "token"
    assert Engine.tpl_for(d, d["units"][other["key"]])["id"] == d["template"]
    assert Engine.tpl_for({**d, "token_frame": "deck"}, d["units"][tok["key"]])["id"] == d["template"]
    assert Engine.tpl_for({**d, "token_frame": "silver"}, d["units"][tok["key"]])["border"] == "silver"


def test_the_deck_setting_is_validated_and_redraws(env):
    eng, _ = env
    tok = {**unit("Merfolk", "o-merfolk", type_line="Token Creature — Merfolk"), "is_token": True, "art_source": "forge", "power": "1", "toughness": "1"}
    did = make_deck(eng, tok)
    c = TestClient(create_app(eng))
    k = tok["key"]
    p = eng.ensure_card(did, k)
    base = p.read_bytes()
    assert c.patch(f"/api/decks/{did}", json={"token_frame": "plaid"}).status_code == 400
    time.sleep(0.05)
    r = c.patch(f"/api/decks/{did}", json={"token_frame": "white"})
    assert r.status_code == 200 and "job" in r.json() and store.get_deck(did)["token_frame"] == "white"
    eng.ensure_card(did, k)
    assert p.read_bytes() != base
    assert [f["id"] for f in c.get("/api/token-frames").json()] == ["deck", "black", "white", "silver", "borderless"]
    assert c.get("/api/token-frames/silver/preview.jpg").status_code == 200 and c.get("/api/token-frames/nope/preview.jpg").status_code == 404
