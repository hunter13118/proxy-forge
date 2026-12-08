"""The framing of an AI picture (a bigger canvas, a crop that pans and zooms) and the ready-made camera tags (zoom, angle ...) that go into the prompt."""
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from proxy_forge import config, prompts, render, store
from proxy_forge.app import create_app
from proxy_forge.engine import Engine
from test_archive import env, make_deck, unit  # noqa: F401


# ------------------------------------------------------------------------------------------------------------------------------------------------------------- the crop
def split_picture() -> Image.Image:
    """Left half red, right half blue, 400x200: a window of 200x200 sees one colour or the other depending on where it is."""
    im = Image.new("RGB", (400, 200), (200, 0, 0))
    im.paste((0, 0, 200), (200, 0, 400, 200))
    return im


def test_crop_pans_and_zooms_inside_the_picture():
    im = split_picture()
    left = render.crop_to(im, (200, 200), {"x": 0, "y": 0.5, "zoom": 1})
    right = render.crop_to(im, (200, 200), {"x": 1, "y": 0.5, "zoom": 1})
    assert left.getpixel((100, 100))[0] > 150 and right.getpixel((100, 100))[2] > 150           # moved to either end
    tight = render.crop_to(im, (200, 200), {"x": 0.5, "y": 0.5, "zoom": 4})                      # a quarter of the height: the seam is in the middle
    assert tight.getpixel((30, 100))[0] > 150 and tight.getpixel((170, 100))[2] > 150
    again = render.crop_to(im, (200, 200), {"x": 0, "y": 0, "zoom": 2})                          # zoomed in and at the top left: only red
    assert all(again.getpixel((x, y))[0] > 150 for x in (5, 195) for y in (5, 195))


def test_the_default_crop_is_what_the_card_always_had():
    from PIL import ImageOps
    im = Image.linear_gradient("L").resize((300, 500)).convert("RGB")
    old = ImageOps.fit(im, (200, 150), Image.LANCZOS, centering=(0.5, 0.3))
    new = render.crop_to(im, (200, 150), None)
    diff = max(abs(a - b) for a, b in zip(old.resize((20, 15)).tobytes(), new.resize((20, 15)).tobytes()))
    assert diff < 6


def test_a_crop_is_cleaned_and_a_crop_on_the_card_changes_its_picture():
    assert render.clean_crop({"x": 5, "y": -2, "zoom": 99}) == {"x": 1.0, "y": 0.0, "zoom": render.MAX_ZOOM}
    assert render.clean_crop({"zoom": 0.2})["zoom"] == 1.0 and render.clean_crop(None) == render.DEFAULT_CROP
    u = {**unit("Merfolk", "o-m"), "art_source": "forge", "type_line": "Creature — Merfolk", "oracle_text": "Flying"}
    art = split_picture()
    tpl = render.get_template("classic")
    a = render.render(u, art, tpl)
    b = render.render({**u, "crop": {"x": 1, "y": 0.5, "zoom": 1.5}}, art, tpl)
    assert a.tobytes() != b.tobytes()


def test_the_overlay_laid_on_the_framed_picture_is_the_card():
    from PIL import ImageChops, ImageStat
    art = Image.linear_gradient("L").resize((500, 700)).convert("RGB").rotate(30, expand=True)
    for name, extra in (("classic", {}), ("fullart", {}), ("topframe", {}), ("token", {"is_token": True})):
        tpl = render.token_template("black") if name == "token" else render.get_template(name)
        u = {**unit("Merfolk", "o-m"), "art_source": "forge", "type_line": "Creature — Merfolk", "oracle_text": "Flying", "mana_cost": "{1}{U}", "power": "2", "toughness": "2",
             "colors": ["U"], "crop": {"x": 0.8, "y": 0.2, "zoom": 1.7}, **extra}
        card = render.render(u, art, tpl).convert("RGBA")
        x, y, w, h = render.art_rect(tpl, u)
        base = Image.new("RGBA", (render.W, render.H), (11, 11, 11, 255))
        base.paste(render.crop_to(render.trim_margins(art), (w, h), u["crop"]), (x, y))
        got = Image.alpha_composite(base, render.card_overlay(u, tpl)).convert("RGB")
        diff = ImageChops.difference(got, card.convert("RGB"))
        assert max(ImageStat.Stat(diff).mean) < 1.5, name                                          # the same picture, up to rounding at the soft edges
        assert render.card_overlay(u, tpl).getpixel((x + w // 2, y + h // 2))[3] < 40 or name == "token"      # the picture's window is clear


def test_the_window_is_the_picture_area_of_the_template():
    u = {**unit("Merfolk", "o-m"), "art_source": "forge", "oracle_text": "Flying"}
    w, h = render.art_window(render.get_template("classic"), u)
    assert 300 < w < 750 and 100 < h < 900
    assert render.art_window(render.get_template("fullart"), u) == (750, 1050)


def test_new_pictures_are_drawn_larger_but_in_the_same_shape():
    for shape, (w, h) in config.SIZES.items():
        rw, rh = config.ROOMY[shape]
        assert rw * rh > 1.4 * w * h and abs(rw / rh - w / h) < 0.05


# --------------------------------------------------------------------------------------------------------------------------------------------------------------- the tags
def test_shot_tags_are_cleaned_one_per_single_choice_group():
    assert prompts.clean_shots(["close-up", "portrait", "from-below", "bokeh", "nonsense", "backlighting"]) == ["portrait", "from-below", "bokeh", "backlighting"]
    assert prompts.clean_shots(None) == [] and prompts.clean_shots(["bokeh", "bokeh"]) == ["bokeh"]


def test_shot_tags_go_in_among_the_tags_and_not_twice():
    p = "masterpiece, best quality, safe, 1girl, fantasy, full bleed illustration, filling the entire frame. A girl on a hill."
    out = prompts.with_shots(p, ["close-up", "from-below"])
    assert out.index("close-up") < out.index("full bleed") and "from below" in out.split(". ")[0] and out.endswith("A girl on a hill.")
    assert prompts.with_shots(out, ["close-up", "from-below"]) == out                       # already there
    assert prompts.with_shots(p, []) == p
    assert prompts.with_shots("a hand written prompt. With a sentence.", ["bokeh"]) == "a hand written prompt, bokeh. With a sentence."
    assert prompts.with_shots(p, ["dynamic-angle"]).count("foreshortening") == 1


def test_a_chosen_zoom_or_angle_replaces_what_the_prompt_already_says():
    p = "masterpiece, best quality, safe, portrait, vertical composition, medium-wide shot, full body, from below, low angle, 1boy, bokeh, full bleed illustration, filling the entire frame. A boy."
    out = prompts.with_shots(p, ["close-up", "from-above"])
    tags = [t.strip() for t in out.split(". ")[0].split(",")]
    assert "close-up" in tags and "from above" in tags
    assert not {"full body", "portrait", "medium-wide shot", "from below", "low angle"} & set(tags)         # the writer's own framing and angle are gone
    assert {"1boy", "bokeh", "vertical composition"} <= set(tags) and out.endswith("A boy.")              # everything else stays
    assert prompts.with_shots(p, ["bokeh"]) == p                                                           # a tag that is in already changes nothing
    only = prompts.with_shots(p, ["full-body"])
    assert "portrait" not in only.split(", ") and "medium-wide shot" not in only and only.count("full body") == 1


def test_every_catalogued_tag_has_a_label_and_a_tag():
    seen = set()
    for g in prompts.SHOTS:
        assert g["items"]
        for i, label, tag, *sentence in g["items"]:
            assert i not in seen and label and tag and len(sentence) <= 1
            seen.add(i)


def test_a_zoom_out_preset_adds_its_sentence_before_the_scene_and_replaces_the_framing():
    p = "masterpiece, best quality, safe, 1boy, close-up, portrait, upper body, full bleed illustration, filling the entire frame. A scholar holds a crystal."
    out = prompts.with_shots(p, ["far-away"])
    tags, sentences = out.split(". ", 1)
    assert {"very wide shot", "from far away", "scenery", "vast", "small in frame"} <= set(t.strip() for t in tags.split(","))
    assert not {"close-up", "portrait", "upper body"} & set(t.strip() for t in tags.split(","))
    assert sentences.startswith("Seen from far away") and sentences.endswith("A scholar holds a crystal.")
    assert prompts.with_shots(out, ["far-away"]) == out                                      # not twice
    assert "tiny" in prompts.with_shots(p, ["tiny-in-vast"]) and prompts.with_shots("tags only", ["far-away"]).endswith("Seen from far away: the main subject is small in a vast setting.")


def test_a_card_uses_its_own_tags_else_the_styles(env):
    eng, _ = env
    prof = {"shots": ["wide-shot", "bokeh"]}
    assert Engine.shots_of({}, prof) == ["wide-shot", "bokeh"]
    assert Engine.shots_of({"shots": ["close-up"]}, prof) == ["close-up"]
    assert Engine.shots_of({"shots": []}, prof) == []                                           # an empty choice is a choice: none
    p = eng.graph_params({"prompt": "masterpiece, best quality, safe, full bleed illustration. x", "seed": 1}, {"shots": ["bokeh"]}, 1536, 1056)
    q = eng.graph_params({"prompt": "masterpiece, best quality, safe, full bleed illustration. x", "seed": 1}, {}, 1536, 1056)
    assert "bokeh" in p["positive"] and "bokeh" not in q["positive"] and eng.art_name(p) != eng.art_name(q)   # a changed tag is a new picture


# ------------------------------------------------------------------------------------------------------------------------------------------------------------ the routes
def test_routes_save_tags_and_crop_and_serve_the_crop_editor(env):
    eng, _ = env
    u = {**unit("Merfolk", "o-m"), "art_source": "forge", "oracle_text": "Flying", "type_line": "Creature — Merfolk"}
    did = make_deck(eng, u)
    k = u["key"]
    name = "framing-test.png"
    split_picture().save(config.folder("art") / name)
    store.update_deck(did, lambda d: d["units"][k].update(art=name, art_shape="landscape", status="drawn"))
    c = TestClient(create_app(eng))
    cat = c.get("/api/shots").json()
    assert [g["id"] for g in cat][:2] == ["framing", "angle"] and cat[0]["one"] and cat[0]["items"][0]["tags"]
    f = c.get(f"/api/decks/{did}/units/{k}/frame").json()
    assert f["source"] == [400, 200] and f["window"][0] > 0 and f["crop"]["zoom"] == 1 and not f["own"]
    assert c.get(f"/api/decks/{did}/units/{k}/art.jpg").headers["content-type"] == "image/jpeg"
    first = eng.ensure_card(did, k).read_bytes()
    time.sleep(0.05)
    assert c.patch(f"/api/decks/{did}/units/{k}", json={"crop": {"x": 1, "y": 0.2, "zoom": 2.5}}).status_code == 200
    assert store.get_deck(did)["units"][k]["crop"] == {"x": 1.0, "y": 0.2, "zoom": 2.5}
    assert eng.ensure_card(did, k).read_bytes() != first                                        # the card was drawn again with the new framing
    assert c.get(f"/api/decks/{did}/units/{k}/frame").json()["own"]
    assert c.patch(f"/api/decks/{did}/units/{k}", json={"crop": {}}).status_code == 200
    assert "crop" not in store.get_deck(did)["units"][k]
    assert c.patch(f"/api/decks/{did}/units/{k}", json={"shots": ["close-up", "portrait", "zzz"]}).status_code == 200
    assert store.get_deck(did)["units"][k]["shots"] == ["portrait"]
    assert c.patch(f"/api/decks/{did}/units/{k}", json={"follow_shots": True}).status_code == 200
    assert "shots" not in store.get_deck(did)["units"][k]
    p = store.new_profile("Test")
    r = c.patch(f"/api/profiles/{p['id']}", json={"shots": ["from-above", "from-below", "bokeh"], "canvas": "standard"})
    assert r.status_code == 200 and r.json()["shots"] == ["from-below", "bokeh"] and r.json()["canvas"] == "standard"
    assert c.patch(f"/api/profiles/{p['id']}", json={"canvas": "enormous"}).status_code == 400
    assert c.get(f"/api/decks/{did}/units/nope/frame").status_code == 404


def test_a_card_kept_when_the_list_is_read_again_keeps_its_framing():
    assert {"crop", "art_size", "shots"} <= set(Engine.KEEP_ART)


# ------------------------------------------------------------------------------------------------------------------------------------ the camera distance of a prompt
class FakeStudio:
    def __init__(self, answer=None, fail=False):
        self.answer, self.fail, self.asked = answer, fail, []

    def chat_json(self, prompt, **kw):
        self.asked.append((prompt, kw.get("system", "")))
        if self.fail:
            raise RuntimeError("no model")
        if isinstance(self.answer, list):                                              # one answer per call (the last one repeats)
            return self.answer[min(len(self.asked) - 1, len(self.answer) - 1)]
        return self.answer


def test_the_distance_of_a_choice_of_shots():
    assert prompts.distance_of([]) == 0 and prompts.distance_of(["close-up", "bokeh"]) == 0
    assert [prompts.distance_of([i]) for i in ("wide-shot", "very-wide-shot", "far-away", "tiny-in-vast")] == [1, 2, 3, 4]
    assert prompts.distance_of(["far-away", "from-above"]) == 3


def test_a_far_camera_leaves_out_the_character_detail():
    scene = {"scene": "A graveyard at night.", "tags": ["cemetery", "full moon"], "style_tags": ["night"]}
    subs = [{"name": "R", "count_tag": "1boy", "tags": ["brown eyes", "curly hair"], "sentence": "A man with curls."}]
    near = prompts.compose(scene, subjects=subs, direction="warm light", distance=0)
    mid = prompts.compose(scene, subjects=subs, direction="warm light", distance=2)
    far = prompts.compose(scene, subjects=subs, direction="warm light", distance=3)
    assert "brown eyes" in near and "A man with curls" in near and "warm light" in near.split(". ", 1)[1]
    assert "brown eyes" not in mid and "curly hair" in mid and "A man with curls" not in mid and "warm light" in mid       # from a wide shot up the eyes and the looks sentence are not seen
    assert "brown eyes" not in far and "A man with curls" not in far                        # what only a close camera sees (eyes, the looks sentence) is left out
    assert "curly hair" in far and "warm light" in far and "1boy" in far and "cemetery" in far  # who they are and the user's direction stay


def test_the_scene_writer_is_told_the_camera_and_far_tags_lose_close_detail():
    fake = FakeStudio({"scene": "A vast graveyard.", "tags": ["cemetery", "glowing eyes", "sinister grin", "holding a hand up", "fog"], "style_tags": []})
    out = prompts.write_scene({"name": "Zombie", "type_line": "Creature"}, fake, direction="big ears", subjects=[{"name": "R", "sentence": "curls", "tags": ["curls"]}], distance=4)
    ask = fake.asked[0][0]
    assert "Camera: Very far away" in ask and "big ears" in ask and "curls" not in ask       # the user's direction is still offered; the person is only "a figure" (their looks are added by compose)
    assert out["tags"] == ["cemetery", "fog"]
    near = FakeStudio({"scene": "x", "tags": ["a", "b"], "style_tags": []})
    prompts.write_scene({"name": "Zombie", "type_line": "Creature"}, near, direction="big ears", subjects=[], distance=0)
    assert "Camera" not in near.asked[0][0] and "big ears" in near.asked[0][0]


def test_reframe_keeps_the_prompt_and_asks_for_another_camera():
    fake = FakeStudio({"scene": "A tiny dancer in a graveyard.", "tags": ["cemetery", "fog", "face", "tombstones"]})
    r = prompts.reframe("masterpiece, best quality, safe, 1boy, graveyard, zombie pose. A zombie dances.", fake, 3, name="Zombie")
    assert r == {"scene": "A tiny dancer in a graveyard.", "tags": ["cemetery", "fog", "tombstones"], "style_tags": []}
    assert "A zombie dances." in fake.asked[0][0] and "Camera: Far away" in fake.asked[0][0]
    assert prompts.reframe("p", FakeStudio(fail=True), 3) is None and prompts.reframe("p", fake, 0) is None and prompts.reframe("p", FakeStudio({"scene": "", "tags": []}), 3) is None


def test_a_wide_reframe_drops_what_only_a_close_camera_sees():
    """Tried on a real card: a prompt that says "clawed hands, glowing eyes, a grin" is drawn close up whatever the camera tags say; without them the same figure stands at about half the height."""
    bad = {"scene": "A zombie dances in a graveyard, arms outstretched with clawed hands, glowing yellow eyes, and a sinister grin. Mist covers the tombstones.", "tags": ["cemetery", "glowing eyes", "fog"]}
    good = {"scene": "A zombie dances in a graveyard with his arms outstretched. Mist covers the tombstones.", "tags": ["cemetery", "fog"]}
    fake = FakeStudio([bad, good])
    r = prompts.reframe("a prompt", fake, 2, name="Zombie")
    assert len(fake.asked) == 2 and "still mentioned: clawed, eyes, grin, hands" in fake.asked[1][0]        # asked again, naming what was left in
    assert r["scene"] == good["scene"] and r["tags"] == ["cemetery", "fog"]
    stubborn = FakeStudio(bad)                                                                         # a writer that will not: the clauses are cut out instead
    r = prompts.reframe("a prompt", stubborn, 2, name="Zombie")
    assert "eyes" not in r["scene"] and "grin" not in r["scene"] and "Mist covers the tombstones." in r["scene"] and r["tags"] == ["cemetery", "fog"]
    assert "Camera: A very wide shot" in fake.asked[0][0] and "never mention the eyes" in fake.asked[0][0]
    assert prompts._trim_close("A man stands, waving big hands. Fog.") == "A man stands. Fog."
    small = FakeStudio([{"scene": "A forest. In the distance, a figure stands.", "tags": ["forest"]}, {"scene": "A forest. A man stands in the middle.", "tags": ["forest"]}])
    assert prompts.reframe("p", small, 2)["scene"] == "A forest. A man stands in the middle." and len(small.asked) == 2     # a wide shot is not told "in the distance"
    assert len(FakeStudio({"scene": "A forest. In the distance, a figure.", "tags": ["forest"]}).asked) == 0
    far = FakeStudio({"scene": "A forest. In the distance, a figure stands.", "tags": ["forest"]})
    prompts.reframe("p", far, 3)
    assert len(far.asked) == 1                                                                                     # but for Far away that is what is asked
    assert "The whole figure is seen from head to toe" in prompts.with_shots("safe, 1boy, full bleed illustration, filling the entire frame. A graveyard.", ["very-wide-shot"])


def test_a_card_keeps_a_prompt_for_each_distance(env):
    eng, _ = env
    u = {**unit("Zombie", "o-z"), "art_source": "forge", "prompt": "the written prompt", "art": "", "status": "prompted"}
    did = make_deck(eng, u)
    k = u["key"]
    deck = lambda: store.get_deck(did)
    far = {"shots": ["far-away"]}
    assert eng.prompts_to_write(did, deck(), {}, [k], False) == []                                   # as written: nothing to do
    assert eng.prompts_to_write(did, deck(), far, [k], False) == [k]                                 # a far camera: this prompt was not written for it
    eng.keep_prompt(did, k, "the far prompt", {"scene": "x"}, 3)
    d = deck()["units"][k]
    assert d["prompt"] == "the far prompt" and d["prompt_distance"] == 3 and d["prompts"] == {"0": "the written prompt", "3": "the far prompt"}
    store.update_deck(did, lambda x: x["units"][k].update(prompt="the far prompt, edited by hand"))
    assert eng.prompts_to_write(did, deck(), {}, [k], False) == []                                   # back to as written: the old prompt returns, nothing is written
    d = deck()["units"][k]
    assert d["prompt"] == "the written prompt" and d["prompt_distance"] == 0 and d["prompts"]["3"] == "the far prompt, edited by hand"
    assert eng.prompts_to_write(did, deck(), far, [k], False) == []                                  # and the far one, edits included, comes back too
    assert deck()["units"][k]["prompt"] == "the far prompt, edited by hand"
    assert eng.prompts_to_write(did, deck(), far, [k], True) == [k]                                   # "rewrite prompts" writes again
    eng.keep_prompt(did, k, "fresh", {"scene": "x"}, 3, fresh=True)
    assert deck()["units"][k]["prompts"] == {"3": "fresh"}
