"""LoRA and cartoon strengths reach the studio's request, change the picture's cache name, and the strength comparison draws one test per strength."""
from proxy_forge.engine import Engine
from proxy_forge.studio import Studio


class FakeStudio:
    url = "http://studio.invalid"

    def info(self, fresh=False):
        return {"picture": {"model": "anima-turbo", "unet": "u.safetensors", "steps": 10, "cfg": 1.0, "ready": True}}


def person(strength):
    return {"lora": {"file": "pf_x-final.safetensors", "strength": strength, "trigger": "kofa"}}


def loras_of(params):
    return {(l["file"], l["strength"]): l["restyle"] for l in Studio.image_request(params)["loras"]}


def test_each_strength_goes_into_the_request_and_into_the_pictures_name():
    eng = Engine(studio=FakeStudio(), start=False)
    unit = {"prompt": "masterpiece, 1boy, forest", "seed": 5}
    prof = {"lora": "style.safetensors", "lora_strength": 0.7, "cartoon_pass": True, "cartoon_strength": 0.3}
    a = eng.graph_params(unit, prof, 832, 1216, [person(0.4)])
    b = eng.graph_params(unit, prof, 832, 1216, [person(1.0)])
    assert loras_of(a) == {("style.safetensors", 0.7): True, ("pf_x-final.safetensors", 0.4): False}
    assert loras_of(b)[("pf_x-final.safetensors", 1.0)] is False
    c = eng.graph_params(unit, {**prof, "cartoon_strength": 0.8}, 832, 1216, [person(0.4)])
    d = eng.graph_params(unit, {**prof, "lora_strength": 0.2}, 832, 1216, [person(0.4)])
    assert Studio.image_request(a)["restyle"]["denoise"] == 0.3 and Studio.image_request(c)["restyle"]["denoise"] == 0.8
    assert len({eng.art_name(x) for x in (a, b, c, d)}) == 4                                          # every setting is a new picture, never the old one served again


def test_the_strength_comparison_tests_one_fixed_prompt_at_each_strength():
    eng = Engine(studio=FakeStudio(), start=False)
    prof = {"lora": "style.safetensors", "lora_strength": 0.9, "cartoon_pass": False}
    s = {"count_tag": "1boy", **person(1.0)}
    asked = [eng.lora_test_params(prof, s, "pf_x-final.safetensors", st) for st in eng.TEST_STRENGTHS]
    assert [p["extra_loras"][0][1] for p in asked] == list(eng.TEST_STRENGTHS) and eng.TEST_STRENGTHS[0] == 0.0
    assert len({p["positive"] for p in asked}) == 1 and len({p["seed"] for p in asked}) == 1             # only the strength differs
    assert "kofa" in asked[0]["positive"] and "restyle_denoise" not in asked[0]
    with_cartoon = eng.lora_test_params({**prof, "cartoon_pass": True, "cartoon_strength": 0.5}, s, "pf_x-final.safetensors", 0.4)
    assert with_cartoon["restyle_denoise"] == 0.5                                                      # a test shows what a card would get
