"""`| art: <words>` at the end of a deck-list line: the owner's own picture prompt for that card. It replaces whatever would have been written for it (the language model's scene, the style
direction, the people's looks), and the LoRAs still apply: the style LoRA's words are in the prompt and its file is on the drawing, the people's LoRAs are stacked as for any card."""
from PIL import Image

from proxy_forge import config, deck as decklist, picklist, prompts, store
from proxy_forge.engine import Engine, Job

import test_archive as ta
from test_update_deck import engine

CARD = {"trigger": "genjitsu", "series": "", "artist": "fuyuyuki"}


# ----------------------------------------------------------------------------------------------------------------------------------------------------------------- reading the list
def test_a_line_may_end_with_art_words_and_reads_as_before():
    es = {e.name: e for e in decklist.parse("Deck\n1 Sol Ring | art: a glowing ring on velvet\n2x Lightning Bolt (M10) 146 | ART : red lightning, storm clouds\n4 Island\n")}
    assert (es["Sol Ring"].qty, es["Sol Ring"].art) == (1, "a glowing ring on velvet")
    b = es["Lightning Bolt"]
    assert (b.qty, b.set, b.number, b.art) == (2, "m10", "146", "red lightning, storm clouds")          # the set and number are still read, and the words are not part of the name
    assert es["Island"].art == ""


def test_the_words_follow_any_category_tag_and_foil_marker_and_an_empty_one_is_nothing():
    es = {e.name: e for e in decklist.parse("1 Counterspell [Instant] | art: blue ripple\nSB: 1 Negate | art:\n1 Command Tower (CMM) 420 *F* | art: a tower at dusk\n")}
    assert es["Counterspell"].art == "blue ripple" and es["Counterspell"].section == "main"
    assert es["Negate"].section == "sideboard" and es["Negate"].art == ""
    assert (es["Command Tower"].set, es["Command Tower"].art) == ("cmm", "a tower at dusk")


def test_one_card_on_lines_with_other_words_is_several_cards_and_a_pipe_in_the_words_is_kept():
    e = decklist.parse("1 Island\n2 Island | art: a calm lake | at dawn\n1 Island | art: something else\n1 Island | art:  A calm  LAKE | at dawn\n")
    assert [(x.qty, x.art) for x in e] == [(1, ""), (3, "a calm lake | at dawn"), (1, "something else")]     # other words, other card; the same words (case and spacing aside) one card


def test_art_words_survive_writing_picks_into_the_list_and_taking_them_out_again():
    original = "Deck\n1 Sol Ring | art: a glowing ring\n4 Lightning Bolt [Instant] | art: red sky\n"
    groups = [{"names": {"sol ring"}, "whole": True, "picks": [{"set": "cmm", "number": "410", "main": 1, "sb": 0}]},
              {"names": {"lightning bolt"}, "whole": False, "picks": [{"set": "sld", "number": "9", "main": 1, "sb": 0}]}]
    text, _, origin = picklist.apply_origin(original, groups)
    assert text == "Deck\n1 Sol Ring (CMM) 410 | art: a glowing ring\n1 Lightning Bolt (SLD) 9 [Instant] | art: red sky\n3 Lightning Bolt [Instant] | art: red sky\n"
    back = {(e.name, e.set): e.art for e in decklist.parse(text)}
    assert back == {("Sol Ring", "cmm"): "a glowing ring", ("Lightning Bolt", "sld"): "red sky", ("Lightning Bolt", ""): "red sky"}
    assert picklist.unpick(original, text, origin, text + "1 Island\n") == original + "1 Island\n"


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- the prompt
def test_the_prompt_is_the_quality_words_the_style_loras_words_and_the_owners_words_only():
    p = prompts.compose_override("a glowing ring on velvet,   moonlight", lora=CARD)
    assert p == f"{config.QUALITY}, safe, genjitsu, @fuyuyuki, full bleed illustration, filling the entire frame. a glowing ring on velvet, moonlight"
    assert prompts.compose_override("x").startswith(f"{config.QUALITY}, safe, full bleed")                    # no style LoRA: nothing of it
    out = prompts.with_triggers(p, [{"lora": {"trigger": "kofa"}}])                                           # a person's LoRA word still goes in at draw time, after the rating
    assert out.startswith(f"{config.QUALITY}, safe, kofa, illustration, genjitsu")


# ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- drawing it
class Studio:
    """Records what it is asked: the language model's questions and the pictures' parameters."""
    url = "http://studio.invalid"

    def __init__(self):
        self.asked, self.drawn = [], []

    def info(self, fresh=False):
        return {"picture": {"model": "m", "unet": "u.safetensors", "steps": 10, "cfg": 1.0, "ready": True}}

    def lora_card(self, file):
        return CARD if file else None

    def reachable(self):
        return None

    def release(self):
        pass

    def chat_json(self, prompt, **kw):
        self.asked.append(prompt)
        return {"scene": "A written scene.", "tags": ["written tag"], "style_tags": []}

    def draw(self, params, cancelled=lambda: False):
        self.drawn.append(params)
        return Image.new("RGB", (64, 64), "red")


def setup(tmp_path, monkeypatch, text):
    eng = engine(tmp_path, monkeypatch)
    eng.studio = Studio()
    prof = store.new_profile("p")
    store.update_profile(prof["id"], {"direction": "warm watercolor", "lora": "style.safetensors", "lora_strength": 0.7})
    did = store.new_deck("t", prof["id"], "classic", True)["id"]
    eng._import(Job("import", did), did, text)
    return eng, did


def unit_of(did, name):
    return next(u for u in store.get_deck(did)["units"].values() if u["name"] == name)


def test_a_card_with_art_words_is_drawn_from_them_with_the_style_lora_and_no_scene_is_written(tmp_path, monkeypatch):
    eng, did = setup(tmp_path, monkeypatch, "2 Necron Warrior | art: a skeleton knight made of green light, ruined temple\n1 Insect\n")
    assert unit_of(did, "Necron Warrior")["art_override"] == "a skeleton knight made of green light, ruined temple" and unit_of(did, "Insect")["art_override"] == ""
    eng._generate(Job("generate", did), did, None, False, False)
    w, i = unit_of(did, "Necron Warrior"), unit_of(did, "Insect")
    assert w["prompt"] == prompts.compose_override("a skeleton knight made of green light, ruined temple", lora=CARD)
    assert "warm watercolor" not in w["prompt"] and "written" not in w["prompt"]                              # the owner's words replace the direction and the scene
    assert len(eng.studio.asked) == 1 and "Insect" in eng.studio.asked[0]                                      # the language model was asked about the other card only
    assert "warm watercolor" in i["prompt"] and "written tag" in i["prompt"]                                  # and an ordinary card is written as ever
    mine = next(p for p in eng.studio.drawn if "skeleton knight" in p["positive"])
    assert mine["positive"] == w["prompt"] and mine["lora"] == "style.safetensors" and mine["lora_strength"] == 0.7      # drawn as written, through the style LoRA
    assert w["art"] and w["status"] == "drawn" and w["override_applied"].startswith(w["art_override"]) and w["override_text"] == w["prompt"]


def test_the_camera_tags_of_the_style_are_not_added_to_the_owners_words(tmp_path, monkeypatch):
    eng, did = setup(tmp_path, monkeypatch, "1 Necron Warrior | art: a skeleton knight\n1 Insect\n")
    store.update_profile(store.get_deck(did)["profile"], {"shots": ["wide-shot"]})
    eng._generate(Job("generate", did), did, None, False, False)
    assert prompts.SHOT_TAGS["wide-shot"].split(",")[0] not in next(p for p in eng.studio.drawn if "skeleton knight" in p["positive"])["positive"]
    assert prompts.SHOT_TAGS["wide-shot"].split(",")[0] in next(p for p in eng.studio.drawn if "skeleton knight" not in p["positive"])["positive"]


def test_changed_words_are_a_new_prompt_and_a_new_picture_same_words_are_left_alone(tmp_path, monkeypatch):
    eng, did = setup(tmp_path, monkeypatch, "1 Necron Warrior | art: a skeleton knight\n")
    eng._generate(Job("generate", did), did, None, False, False)
    first = unit_of(did, "Necron Warrior")["art"]
    n = len(eng.studio.drawn)
    eng._import(Job("import", did), did, "1 Necron Warrior | art: a skeleton knight\n", merge=True)           # the list read again, nothing changed
    assert unit_of(did, "Necron Warrior")["prompt"] and unit_of(did, "Necron Warrior")["art"] == first
    eng._generate(Job("generate", did), did, None, False, False)
    assert len(eng.studio.drawn) == n                                                                         # the same picture: not drawn again
    eng._import(Job("import", did), did, "1 Necron Warrior | art: a skeleton queen\n", merge=True)
    assert unit_of(did, "Necron Warrior")["prompt"] == "" and unit_of(did, "Necron Warrior")["art_override"] == "a skeleton queen"      # the old prompt is not carried over
    eng._generate(Job("generate", did), did, None, False, False)
    now = unit_of(did, "Necron Warrior")
    assert "skeleton queen" in now["prompt"] and now["art"] != first and len(eng.studio.drawn) == n + 1


def test_words_taken_away_give_the_card_back_to_the_scene_writer(tmp_path, monkeypatch):
    eng, did = setup(tmp_path, monkeypatch, "1 Necron Warrior | art: a skeleton knight\n")
    eng._generate(Job("generate", did), did, None, False, False)
    assert eng.studio.asked == []
    eng._import(Job("import", did), did, "1 Necron Warrior\n", merge=True)
    w = unit_of(did, "Necron Warrior")
    assert w["art_override"] == "" and w["prompt"] == ""
    eng._generate(Job("generate", did), did, None, False, False)
    assert len(eng.studio.asked) == 1 and "written tag" in unit_of(did, "Necron Warrior")["prompt"]


def test_a_hand_edited_prompt_holds_until_prompts_are_rewritten(tmp_path, monkeypatch):
    eng, did = setup(tmp_path, monkeypatch, "1 Necron Warrior | art: a skeleton knight\n")
    eng._generate(Job("generate", did), did, None, False, False)
    k = next(iter(store.get_deck(did)["units"]))
    store.update_deck(did, lambda d: d["units"][k].update(prompt="my own edit"))
    eng._generate(Job("generate", did), did, None, False, False)
    assert unit_of(did, "Necron Warrior")["prompt"] == "my own edit"
    eng._generate(Job("generate", did), did, None, True, False)                                               # "rewrite prompts": back to the owner's words, still no language model
    assert unit_of(did, "Necron Warrior")["prompt"] == prompts.compose_override("a skeleton knight", lora=CARD) and eng.studio.asked == []


def test_the_new_unit_fields_are_kept_with_a_card_put_on_the_shelf():
    assert {"art_override", "override_applied"} <= set(Engine.KEEP_ART)


def units_named(did, name):
    d = store.get_deck(did)
    return [d["units"][k] for k in d["order"] if d["units"][k]["name"] == name]


def test_the_same_card_with_other_words_is_its_own_card_each_drawn_from_its_own_words(tmp_path, monkeypatch):
    eng, did = setup(tmp_path, monkeypatch, "3 Necron Warrior | art: a knight in a marsh\n3 Necron Warrior | art: a knight on a hill\n2 Necron Warrior | art: A knight  in a marsh\n1 Necron Warrior\n")
    us = units_named(did, "Necron Warrior")
    assert sorted((u["copies"], u["art_override"]) for u in us) == [(1, ""), (3, "a knight on a hill"), (5, "a knight in a marsh")]
    assert len({u["key"] for u in us}) == 3 and len(set(store.get_deck(did)["order"])) == 3 and all(k in store.get_deck(did)["units"] for k in store.get_deck(did)["order"])
    assert len({u["seed"] for u in us}) == 3                                                                   # each its own picture
    eng._generate(Job("generate", did), did, None, False, False)
    us = units_named(did, "Necron Warrior")
    assert all(u["art"] and u["status"] == "drawn" for u in us) and len({u["art"] for u in us}) == 3
    assert sum("a knight in a marsh" in p["positive"] for p in eng.studio.drawn) == 1 and sum("a knight on a hill" in p["positive"] for p in eng.studio.drawn) == 1
    assert len(eng.studio.asked) == 1                                                                           # only the plain line needed the language model
    eng._import(Job("import", did), did, "3 Necron Warrior | art: a knight in a marsh\n3 Necron Warrior | art: a knight on a hill\n", merge=True)      # read again: the two kept, the plain one gone
    assert sorted(u["art_override"] for u in units_named(did, "Necron Warrior")) == ["a knight in a marsh", "a knight on a hill"] and all(u["art"] for u in units_named(did, "Necron Warrior"))


def test_the_key_of_a_card_with_words_keeps_its_face_number_last():
    assert Engine._art_key("abc-def-0", "x").rsplit("-", 1)[1] == "0" and Engine._art_key("abc-def-1", "x") == Engine._art_key("abc-def-0", "X ").rsplit("-", 1)[0] + "-1"
    assert Engine._art_key("abc-def-0", "x") != Engine._art_key("abc-def-0", "y")


def robin_setup(tmp_path, monkeypatch, text):
    eng = engine(tmp_path, monkeypatch)
    eng.studio = Studio()
    prof = store.new_profile("p")
    store.update_profile(prof["id"], {"direction": "warm watercolor", "lora": "style.safetensors", "lora_strength": 0.7})
    s = store.add_subject(prof["id"], "Robin")
    store.update_subject(prof["id"], s["id"], {"count_tag": "1boy", "lora": {"name": "pf_robin", "trigger": "tasokin", "file": "pf_robin-final.safetensors", "checkpoints": ["pf_robin-final.safetensors"], "strength": 1.0}})
    did = store.new_deck("t", prof["id"], "classic", True)["id"]
    eng._import(Job("import", did), did, text)
    return eng, did, s


def test_a_person_the_words_name_is_ticked_in_who_is_in_this_picture_and_their_lora_is_used(tmp_path, monkeypatch):
    eng, did, g = robin_setup(tmp_path, monkeypatch, "1 Necron Warrior | art: robin_bear as a knight, Robin's ears up\n1 Insect | art: a Robinson-like hunter, robinsville\n1 Necron Warrior\n")
    knight, hunter = (next(u for u in units_named(did, n) if u["art_override"]) for n in ("Necron Warrior", "Insect"))
    assert knight["subjects"] == [g["id"]] and hunter["subjects"] == []                                       # `robin_bear` and "Robin's" are Robin; "Robinson-like" and "robinsville" are not
    assert next(u for u in units_named(did, "Necron Warrior") if not u["art_override"])["subjects"] == []     # a card with no words of its own is ticked by hand as before
    eng._generate(Job("generate", did), did, None, False, False)
    mine = next(p for p in eng.studio.drawn if "the main character as a knight" in p["positive"])
    assert "1boy, tasokin" in mine["positive"] and "robin_bear" not in mine["positive"] and mine["extra_loras"] == [["pf_robin-final.safetensors", 1.0]] and mine["lora"] == "style.safetensors"
    other = next(p for p in eng.studio.drawn if "Robinson-like" in p["positive"])
    assert "tasokin" not in other["positive"] and other["extra_loras"] == []


def test_a_tick_made_by_hand_is_not_undone_by_the_words_and_survives_reading_the_list_again(tmp_path, monkeypatch):
    eng, did, g = robin_setup(tmp_path, monkeypatch, "1 Necron Warrior | art: robin_bear as a knight\n")
    k = store.get_deck(did)["order"][0]
    store.update_deck(did, lambda d: d["units"][k].update(subjects=[], subjects_manual=True))                  # unticked in the Loupe
    eng._generate(Job("generate", did), did, None, False, False)
    assert units_named(did, "Necron Warrior")[0]["subjects"] == [] and "tasokin" not in eng.studio.drawn[-1]["positive"]
    eng._import(Job("import", did), did, "1 Necron Warrior | art: robin_bear as a knight\n", merge=True)
    assert units_named(did, "Necron Warrior")[0]["subjects"] == [] and units_named(did, "Necron Warrior")[0]["subjects_manual"] is True


def test_the_manual_flag_is_kept_with_a_card_put_on_the_shelf():
    assert "subjects_manual" in Engine.KEEP_ART


def test_a_ticked_persons_name_becomes_the_main_character_with_their_count_tag_and_animal_ears_as_a_tag():
    g = {"name": "Robin", "count_tag": "1boy", "lora": {"trigger": "tasokin"}}
    words, tags = prompts.name_to_character("robin_bear as a king, Robin's crown, a second robin_bear's twin, Robinson watching, robin_smiling", [g])
    assert words == "the main character as a king, the main character's crown, a second the main character's twin, Robinson watching, the main character_smiling" and tags == ["bear ears"]
    p = prompts.compose_override("robin_bear on a throne", lora=CARD, subjects=[g])
    assert p.startswith("masterpiece, best quality, safe, 1boy, ") and ", bear ears, full bleed illustration, filling the entire frame. the main character on a throne" in p and "robin" not in p
    assert prompts.with_triggers(p, [g]).startswith("masterpiece, best quality, safe, 1boy, tasokin, illustration, ")                  # the trigger right after the count tag, as for any card
    assert prompts.compose_override("robin_bear on a throne", lora=CARD) == prompts.compose_override("robin_bear on a throne", lora=CARD, subjects=[])      # nobody ticked: the words are as written


def test_ticking_or_unticking_a_person_rewrites_the_prompt_unless_it_was_edited_by_hand(tmp_path, monkeypatch):
    eng, did, g = robin_setup(tmp_path, monkeypatch, "1 Necron Warrior | art: robin_bear as a knight\n")
    eng._generate(Job("generate", did), did, None, False, False)
    k = store.get_deck(did)["order"][0]
    first = store.get_deck(did)["units"][k]["prompt"]
    assert "1boy" in first and "the main character as a knight" in first and "bear ears" in first
    store.update_deck(did, lambda d: d["units"][k].update(subjects=[], subjects_manual=True))                        # unticked: the words are as written again
    eng._generate(Job("generate", did), did, None, False, False)
    assert "robin_bear as a knight" in store.get_deck(did)["units"][k]["prompt"] and "1boy" not in store.get_deck(did)["units"][k]["prompt"]
    store.update_deck(did, lambda d: d["units"][k].update(prompt="my own edit", subjects=[g["id"]]))                 # ticked again, but the prompt was edited by hand
    eng._generate(Job("generate", did), did, None, False, False)
    assert store.get_deck(did)["units"][k]["prompt"] == "my own edit"


def test_a_persons_always_tags_go_in_the_tag_section_of_every_card_that_ticks_them():
    g = {"name": "Robin", "count_tag": "1boy", "override_tags": ["freckles", "red hair", "bear ears"], "lora": {"trigger": "tasokin"}}
    p = prompts.compose_override("robin_bear on a throne", lora=CARD, subjects=[g])
    assert ", 1boy, " in p and ", freckles, red hair, bear ears, full bleed illustration, filling the entire frame. the main character on a throne" in p
    assert p.count("bear ears") == 1                                                                               # said by the name (`robin_bear`) and by the always tags: once
    assert prompts.with_triggers(p, [g]).startswith("masterpiece, best quality, safe, 1boy, tasokin, illustration, ")
    assert "freckles" not in prompts.compose_override("a throne", lora=CARD, subjects=[{**g, "override_tags": []}])
    assert prompts.compose_override("a throne", lora=CARD, subjects=[{"name": "Pat", "count_tag": "1girl"}]).startswith("masterpiece, best quality, safe, 1girl, ")


def test_always_tags_can_be_stored_on_a_person(tmp_path, monkeypatch):
    eng, did, g = robin_setup(tmp_path, monkeypatch, "1 Necron Warrior | art: robin_bear as a knight\n")
    pid = store.get_deck(did)["profile"]
    store.update_subject(pid, g["id"], {"override_tags": ["freckles", "red hair", "bear ears"]})
    eng._generate(Job("generate", did), did, None, True, False)
    k = store.get_deck(did)["order"][0]
    assert ", freckles, red hair, bear ears, full bleed" in store.get_deck(did)["units"][k]["prompt"]
    assert "1boy, tasokin, illustration" in eng.studio.drawn[-1]["positive"]
