"""
Turning a card into a picture prompt for Anima, which reads Danbooru-style tags and plain sentences.

The studio's language model reads the card and writes the scene; the subjects the user assigned to the card (friends, described from their photos: references.py) are put in
verbatim, so their hair, glasses and so on are always in the prompt; the style profile's verbal direction is carried through. With no language model, a plain fallback is used.

The finished prompt follows the order Anima was trained on (the same as the LoRA captions: `safe, 1girl, <names>, <series>, @<artist>, <what changes>`): quality words, the rating, who is in it,
the people's own LoRA trigger words, the style LoRA's series and artist (its card), the scene's tags, the style direction as tags, the people's looks; then the sentences. So the three
sources of look (the written style, the people's descriptions, the LoRAs) are in one prompt and none contradicts the others.
"""
from __future__ import annotations

import logging
import re

from . import config
from .studio import Studio

log = logging.getLogger("prompts")

SYSTEM = (
    "You write picture prompts for an anime-style illustration model that reads Danbooru tags and plain English sentences. You are given a Magic: The Gathering card; "
    "write the scene for its artwork: what the picture shows, not the card's rules. Rules: show the card's own subject (a creature, a person, an object, a place) clearly and "
    "dramatically; for a land or a place show the scenery with no characters; for a spell show the moment it happens; never write card names as text in the picture, never mention "
    "cards, frames, borders, mana or game terms; keep it safe for work. If the user lists characters that must appear, the picture's main character IS that person: use their "
    "description exactly and fit them into the card's role (dress and pose them as the creature type or the spell's caster). Follow the style direction if one is given. "
    "The picture model may carry a style LoRA (a look learned from an artist's pictures): never write tags that fight it, and put the user's style direction, turned into tags (medium, palette, "
    "lighting, linework, mood), in style_tags, separate from the scene: only how the picture looks, never a person's name, the LoRA's own words, or layout instructions "
    "(put those in the scene and its tags). "
    'Answer with JSON only: {"scene": "one or two plain sentences", "tags": ["10 to 16 short Danbooru-style tags: subject, pose, clothing, setting, lighting, mood"], '
    '"style_tags": ["3 to 8 short Danbooru-style tags for the style direction only; an empty list when there is none"]}'
)


def _count_tags(subjects: list[dict]) -> list[str]:
    boys = sum(1 for s in subjects if s.get("count_tag") in ("1boy", "boy"))
    girls = sum(1 for s in subjects if s.get("count_tag") in ("1girl", "girl"))
    out = []
    if girls:
        out.append("1girl" if girls == 1 else f"{girls}girls")
    if boys:
        out.append("1boy" if boys == 1 else f"{boys}boys")
    return out


GAME_WORDS = ("mana", "upkeep", "deathtouch", "lifelink", "trample", "life", "card", "spell", "token", "graveyard", "battlefield", "counter", "cmc")


def _clean_tags(raw) -> list[str]:
    """The writer's tags with hyphens as spaces, game words dropped (the picture should not try to draw rules), and no repeats."""
    out, seen = [], set()
    for t in raw:
        t = re.sub(r"[-_]+", " ", str(t)).strip().lower()
        if t and t not in seen and len(t.split()) <= 4 and not set(t.split()) & set(GAME_WORDS):
            seen.add(t)
            out.append(t)
    return out[:16]


def _fallback_scene(unit: dict) -> dict:
    t = unit.get("type_line", "")
    name = unit.get("name", "")
    if "Land" in t:
        return {"scene": f"A sweeping fantasy landscape: {name}.", "tags": ["scenery", "no humans", "fantasy", "landscape", "wide shot", "detailed background", "atmospheric lighting"]}
    if "Creature" in t:
        kind = t.split("—")[-1].strip().lower() if "—" in t else "creature"
        return {"scene": f"A {kind} named {name}, in a dramatic pose.", "tags": ["solo", "fantasy", kind, "dynamic pose", "detailed background", "dramatic lighting"]}
    return {"scene": f"{name}: a dramatic fantasy scene.", "tags": ["fantasy", "dramatic lighting", "detailed background", "magic", "scenery"]}


def _style_tags(raw, lora: dict | None, subjects: list[dict], scene_tags: list[str]) -> list[str]:
    """The writer's tags for the style direction, without what the prompt already says (the LoRA's own words, the scene's tags), a person's name, a sentence, or a number (a layout hint)."""
    known = {w.lstrip("@") for w in lora_words(lora)} | set(scene_tags)
    names = {w.lower() for s in subjects for w in re.findall(r"[A-Za-z]{3,}", s.get("name", ""))}
    out = []
    for t in _clean_tags(raw):
        if t.lstrip("@") in known or len(t.split()) > 4 or re.search(r"[\d/]", t) or names & set(t.split()):
            continue
        out.append(t)
    return out[:8]


def lora_words(card: dict | None) -> list[str]:
    """What a style LoRA's card says its pictures were captioned with, in Anima's order: its trigger word, the series, then the artist (as `@name`). Its characters are left out: they are
    other people's faces, and this deck's people have their own."""
    out = []
    for key in ("trigger", "series", "artist"):
        v = str((card or {}).get(key) or "").strip().lower()
        if v:
            out.append(("@" + v.lstrip("@")) if key == "artist" else v)
    return out


_DETAIL = re.compile(r"\b(eyes?|face|facial|grin|smile|smiling|expressive|expression|teeth|mouth|close up|portrait|upper body|looking at viewer|pose|hands?|fingers?|holding|pointing|"
                     r"solo focus|cowboy shot|medium shot|medium wide shot|face focus|bust|clenched|outstretched|clawed)\b", re.I)


def _far_tags(tags: list[str]) -> list[str]:
    """For a far camera: the writer's tags without the ones that describe the character up close (a face, a grin, a pose, a hand)."""
    return [t for t in tags if not _DETAIL.search(t)]


def write_scene(unit: dict, studio: Studio, *, direction: str = "", subjects: list[dict] | None = None, lora: dict | None = None, distance: int = 0) -> dict:
    subjects = subjects or []
    colors = {"W": "white", "U": "blue", "B": "black", "R": "red", "G": "green"}
    lines = [f"Card name: {unit.get('name', '')}", f"Type: {unit.get('type_line', '')}"]
    if unit.get("colors"):
        lines.append("Colours: " + ", ".join(colors.get(c, c) for c in unit["colors"]))
    if unit.get("oracle_text"):
        lines.append("Rules text: " + unit["oracle_text"][:600].replace("\n", " / "))
    if unit.get("flavor_text"):
        lines.append("Flavour text: " + unit["flavor_text"][:200])
    if direction.strip():
        lines.append("Style direction from the user: " + direction.strip())
    if distance in CAMERA:
        far = " Write the tags setting-first, then 'small in frame'. Open the scene sentence with the setting." if distance >= 3 else ""
        lines.append("Camera: " + CAMERA[distance] + far + NEAR_BAN + (NOT_SMALL if distance < 3 else ""))
    if lora_words(lora):
        lines.append("The picture model carries a style LoRA, captioned: " + ", ".join(lora_words(lora)) + " (its look is already in the picture: do not repeat these words or the series' story)")
    for s in subjects:
        if distance >= 3:                                                                   # too far to see a face: who they are is the LoRA's work, not the words'
            lines.append("A character must appear as the main character (never write a name for them); from this far away call them only 'a figure' or 'a person', with no description.")
        else:
            lines.append(f"A character that must appear as the main character (never write a name for them) looks like: {s.get('sentence', '')} ({', '.join(s.get('tags', []))})")
    try:
        out = studio.chat_json("\n".join(lines), system=SYSTEM, timeout=240, temperature=0.8)
        tags = _clean_tags(out.get("tags", []))
        scene = str(out.get("scene", "")).strip()
        if distance >= 1:
            tags, scene = _far_tags(tags), _trim_close(scene)
        if scene and tags:
            return {"scene": scene, "tags": tags, "style_tags": _style_tags(out.get("style_tags") or [], lora, subjects, tags)}
    except Exception as e:
        log.warning("scene writer failed for %s: %s", unit.get("name"), e)
    return _fallback_scene(unit)


# Ready-made camera and picture tags (Danbooru tags, which is what Anima reads; a few also carry a plain sentence, which it reads too), grouped. In a group marked `one`, choosing a tag replaces the others of the group (one framing, one angle);
# the rest can be mixed. Which are on is saved with the style (for every card) and may be set again per card; they go into the prompt at draw time (`with_shots`), so the written prompt
# stays as it is and switching a tag on or off needs no new prompt.
SHOTS = [
    {"id": "framing", "label": "Zoom", "one": True, "items": [
        ["extreme-close-up", "Extreme close-up", "extreme close-up"], ["close-up", "Close-up", "close-up"], ["portrait", "Portrait", "portrait"],
        ["upper-body", "Upper body", "upper body"], ["cowboy-shot", "Cowboy shot (to the thighs)", "cowboy shot"], ["full-body", "Full body", "full body"],
        ["wide-shot", "Wide shot", "wide shot"],
        # The "whole figure with room to crop" one: tried on the real Zombie card at 4 seeds it stands at 45 to 55% of the picture's height, head to toe, with scenery all round (Wide shot comes out
        # about 80%: the model draws bigger than it is told).
        ["very-wide-shot", "Very wide shot (whole figure, room to crop)", "very wide shot",
         "The whole figure is seen from head to toe, a medium distance away, standing among the scenery with space all around; the setting is as important as they are."],
        # Tags alone ("distant", "tiny figure", "extreme long shot") hardly move Anima's camera; a plain sentence about the size of the subject does, so these two add one (tried on the studio's Anima-Turbo).
        ["far-away", "Far away", "very wide shot, from far away, scenery, vast, small in frame", "Seen from far away: the main subject is small in a vast setting."],
        ["tiny-in-vast", "Tiny in a huge place", "very wide shot, from far away, scenery, vast, epic scale, tiny, small in frame",
         "The main subject is tiny and far away, in the middle of an enormous setting that fills the whole picture."]]},
    {"id": "angle", "label": "Camera angle", "one": True, "items": [
        ["from-above", "From above", "from above"], ["from-below", "From below", "from below"], ["from-side", "From the side", "from side"],
        ["from-behind", "From behind", "from behind"], ["dutch-angle", "Tilted (dutch angle)", "dutch angle"], ["pov", "First person (POV)", "pov"],
        ["dynamic-angle", "Dynamic angle", "dynamic angle, foreshortening"]]},
    {"id": "gaze", "label": "Where they look", "one": True, "items": [
        ["looking-at-viewer", "At the viewer", "looking at viewer"], ["looking-away", "Away", "looking away"], ["looking-up", "Up", "looking up"],
        ["looking-down", "Down", "looking down"], ["profile", "In profile", "profile"]]},
    {"id": "lens", "label": "Lens and focus", "one": False, "items": [
        ["depth-of-field", "Depth of field", "depth of field"], ["blurry-background", "Blurred background", "blurry background"], ["bokeh", "Bokeh", "bokeh"],
        ["fisheye", "Fisheye", "fisheye"], ["motion-blur", "Motion blur", "motion blur"], ["lens-flare", "Lens flare", "lens flare"]]},
    {"id": "light", "label": "Light", "one": False, "items": [
        ["backlighting", "Backlit", "backlighting"], ["dramatic-lighting", "Dramatic light", "dramatic lighting"], ["sunlight", "Sunlight", "sunlight"],
        ["moonlight", "Moonlight", "moonlight"], ["sunset", "Sunset", "sunset"], ["night", "Night", "night"], ["glowing", "Glowing", "glowing"]]},
    {"id": "scene", "label": "Scene", "one": False, "items": [
        ["detailed-background", "Detailed background", "detailed background"], ["simple-background", "Simple background", "simple background"],
        ["dynamic-pose", "Dynamic pose", "dynamic pose"], ["speed-lines", "Speed lines", "speed lines"], ["floating-particles", "Floating particles", "floating particles"],
        ["scenery", "Scenery (no people)", "scenery, no humans"]]},
    {"id": "color", "label": "Colour", "one": False, "items": [
        ["colorful", "Colourful", "colorful"], ["muted", "Muted colours", "muted color"], ["high-contrast", "High contrast", "high contrast"],
        ["pastel", "Pastel", "pastel colors"], ["limited-palette", "Limited palette", "limited palette"]]},
]
SHOT_TAGS = {i[0]: i[2] for g in SHOTS for i in g["items"]}
SHOT_SENTENCES = {i[0]: i[3] for g in SHOTS for i in g["items"] if len(i) > 3}

# How far the camera is, 0 (as written) to 4. Tags alone cannot zoom out a prompt that describes a close-up hero shot (a pose, an outfit, a face, a grin: the model draws what is described, and
# tried against a real deck at full LoRA strength the figure still filled the frame), so from level 1 the scene itself is written for the distance (`write_scene`, `compose`) and the engine
# writes it again when a card's distance changes (kept per distance, so going back loses nothing).
SHOT_DISTANCE = {"wide-shot": 1, "very-wide-shot": 2, "far-away": 3, "tiny-in-vast": 4}
CAMERA = {
    1: "A wide shot: the whole body is in view and the character fills about half of the picture's height, with some of the setting around them.",
    2: "A very wide shot: the whole character is in view from head to toe, standing among the scenery with clear space around them on every side; they fill about a third of the picture's height (the model draws "
       "them bigger than it is told) and the setting matters as much as they do.",
    3: "Far away: the character is a small figure, about a fifth of the picture's height. Describe the SETTING first and in the most detail (place, sky, ground, light, mood); the character is only "
       "a small part of it. Give no detail of their face, eyes, expression or hands; what they wear and what they are doing stay, as short phrases.",
    4: "Very far away: the character is tiny, a tenth of the picture's height or less, lost in an enormous setting that fills the picture. The scene is mostly environment (sky, ground, "
       "architecture, weather). The character is one short clause (what they wear and are doing), with no face, expression or hands.",
}


NEAR_BAN = (" From this distance the face and the hands cannot be seen: never mention the eyes, an expression, a grin, a smile, teeth, a mouth, hands, fingers or claws, neither in the tags nor "
            "in the sentences. What the body does (dancing, arms out, praying) and what they wear stay.")
NOT_SMALL = (" Do not call the character small, tiny, distant, far away or barely visible, and do not put them in the background or seen from behind: they are the clear subject, "
             "shown whole, only with room around them.")
_CLOSE = re.compile(r"\b(eyes?|grin|grinning|smile|smiling|teeth|mouth|hands?|fingers?|claws?|clawed|expressions?|facial)\b", re.I)


_SMALL = re.compile(r"\b(in the distance|distant|far away|far off|barely visible|small figure|tiny|in the background|from behind|silhouette)\b", re.I)


def _close_words(text: str, wide: bool = False) -> list[str]:
    """What a scene says that does not fit the camera: close-up detail (always), and for a wide shot (the whole figure, not a small one) words that make the character small or far."""
    return sorted({m.group(1).lower() for m in _CLOSE.finditer(text)} | ({m.group(1).lower() for m in _SMALL.finditer(text)} if wide else set()))


_PHRASE = re.compile(r"\s*(?:,\s*)?\b(?:and|with)\s+(?:(?:his|her|their|the|a|an|clawed|big|large|glowing|sinister|wide|bright|[a-z]+ed)\s+){0,3}(?:hands?|fingers?|claws?|eyes?|grin|smile|teeth|mouth)\b", re.I)


def _trim_close(scene: str) -> str:
    """A scene's sentences without what only a close camera sees (a grin, the eyes, clawed hands): the fallback when the writer ignored the camera. "and clawed hands" and comma clauses
    are cut out of a sentence; a sentence that still describes a face or hands after that goes, unless it is the only one."""
    sents = []
    for sent in re.split(r"(?<=[.!?])\s+", scene.strip()):
        if not sent:
            continue
        end = sent[-1] if sent[-1] in ".!?" else "."
        body = _PHRASE.sub("", sent.rstrip(".!?"))
        parts = body.split(", ")
        sents.append(", ".join([parts[0]] + [q for q in parts[1:] if not _CLOSE.search(q)]) + end)
    clean = [x for x in sents if not _CLOSE.search(x)]
    return " ".join(clean or sents)


REFRAME = (
    "You adjust picture prompts for an anime-style illustration model that reads Danbooru tags and plain English sentences. You are given a picture prompt that the user has already written and "
    "a camera instruction. Write the same picture seen from that camera. KEEP everything the prompt puts in the picture: the place and every thing in it (props, objects, creatures, weather, "
    "time of day, light), what the character is doing and the idea or reference behind it, their clothes (as short phrases, with colours), who they are (skin, hair, ears as short tags), the mood, "
    "and any words about the look of the picture. Nothing is dropped because it is small: a far camera still shows it, only small. Change only the size of the character and the fine detail of "
    "them that cannot be seen from there (face, eyes, expression, teeth, hands, fingers, pose geometry): leave that out. Leave out the quality words (masterpiece, best quality), the rating "
    "tag, the number-of-people tag, a series name and any @artist, the card's name and game words: they are added again. "
    'Answer with JSON only: an object with a "scene" key (two or three plain sentences that keep the whole scene) and a "tags" key (a list of 12 to 16 Danbooru-style tags, each one to three words).'
)


def reframe(prompt: str, studio: Studio, distance: int, *, name: str = "") -> dict | None:
    """The scene of an existing prompt written again for another camera distance (see CAMERA), keeping what it shows: {"scene", "tags"} for `compose`, or None when the language model could
    not do it (the caller then writes the scene from the card instead)."""
    if distance not in CAMERA:
        return None
    far = " Write the tags setting-first, then 'small in frame'. Open the scene sentence with the setting, and keep every scene element and story idea of the prompt." if distance >= 3 else ""
    ask = f"Picture prompt as it is now:\n{prompt}\n\nCamera: {CAMERA[distance]}{far}{NEAR_BAN}{NOT_SMALL if distance < 3 else ''}"
    try:
        out = studio.chat_json(ask, system=REFRAME, timeout=240, temperature=0.6)
        scene = str(out.get("scene", "")).strip()
        bad = _close_words(scene, wide=distance < 3)
        if bad:                                                                       # the writer kept a close-up detail (they do: the prompt is full of them): once more, naming it
            out = studio.chat_json(ask + f"\n\nYour first answer still mentioned: {', '.join(bad)}. Write it again without any of those words, in the scene or the tags.", system=REFRAME, timeout=240, temperature=0.6)
            scene = str(out.get("scene", "")).strip()
        tags = _far_tags(_clean_tags(out.get("tags", [])))
        scene = _trim_close(scene)
        return {"scene": scene, "tags": tags, "style_tags": []} if scene and tags else None
    except Exception as e:
        log.warning("could not reframe the prompt of %s: %s", name, e)
        return None


def distance_of(ids) -> int:
    """How far away the camera is for a choice of shot tags (the largest of those chosen)."""
    return max([SHOT_DISTANCE.get(i, 0) for i in clean_shots(ids)] or [0])
_SHOT_GROUP = {i[0]: g["id"] for g in SHOTS for i in g["items"]}
_SHOT_ONE = {g["id"] for g in SHOTS if g["one"]}
_SHOT_ORDER = [i[0] for g in SHOTS for i in g["items"]]


def clean_shots(ids) -> list[str]:
    """A choice of shot tags as it may be saved: only known ones, in catalogue order, and at most one from each single-choice group (the last one given wins)."""
    seen: dict[str, str] = {}
    for i in ids or []:
        if i in SHOT_TAGS:
            g = _SHOT_GROUP[i]
            if g in _SHOT_ONE:
                seen = {k: v for k, v in seen.items() if _SHOT_GROUP[k] != g}
            seen[i] = i
    return sorted(seen, key=_SHOT_ORDER.index)


# Other ways the scene writer (or a hand-written prompt) says the same thing as a single-choice group: a chosen zoom or angle replaces these too, so the prompt never asks for a close-up and a full body.
_SHOT_ALSO = {"framing": ["medium shot", "medium wide shot", "long shot", "closeup", "face focus", "head out of frame", "full shot", "waist up", "bust"],
              "angle": ["low angle", "high angle", "bird's-eye view", "birds eye view", "worm's-eye view", "from above", "from below", "overhead view", "tilted angle"],
              "gaze": ["looking to the side", "looking back", "eye contact", "looking afar"]}


def _norm(t: str) -> str:
    return re.sub(r"[-_\s]+", " ", t.strip().lower())


def with_shots(prompt: str, ids) -> str:
    """The chosen shot tags in a prompt, among its tags (before the "full bleed" tag that ends them, else at the end of the tags). A chosen zoom, angle or gaze takes the place of the ones
    the prompt already has for that group (its own, and their usual synonyms); a tag already there stays and is not added twice."""
    ids = clean_shots(ids)
    if not ids:
        return prompt
    head, sep, tail = prompt.partition(". ")
    parts = [t.strip() for t in head.split(",") if t.strip()]
    drop: set[str] = set()
    for g in {_SHOT_GROUP[i] for i in ids if _SHOT_GROUP[i] in _SHOT_ONE}:
        keep = {_norm(x) for i in ids if _SHOT_GROUP[i] == g for x in SHOT_TAGS[i].split(",")}
        every = {_norm(x) for item in next(gg for gg in SHOTS if gg["id"] == g)["items"] for x in item[2].split(",")} | {_norm(x) for x in _SHOT_ALSO.get(g, [])}
        drop |= every - keep
    parts = [t for t in parts if _norm(t) not in drop]
    have = {_norm(t) for t in parts}
    new = [x.strip() for i in ids for x in SHOT_TAGS[i].split(",") if _norm(x) not in have]
    said = [SHOT_SENTENCES[i] for i in ids if i in SHOT_SENTENCES and SHOT_SENTENCES[i] not in prompt]
    if not new and not said:
        return ", ".join(parts) + (sep + tail if sep else "") if drop else prompt
    at = next((n for n, t in enumerate(parts) if t.lower().startswith("full bleed illustration")), len(parts))
    parts[at:at] = new
    out = ", ".join(parts)
    if said:                                                                          # sentences first among the sentences: the camera, then the scene
        return out + ". " + " ".join(said) + (" " + tail if sep else "")
    return out + sep + tail


_LEAD = re.compile(r"^(safe|sensitive|\d+(girl|boy|other)s?)$")


def with_triggers(prompt: str, subjects: list[dict]) -> str:
    """Put the trigger words of the subjects' trained LoRAs into a prompt (at draw time, so a LoRA trained after the prompt was written still takes effect). 'illustration' keeps the LoRA's photo look out."""
    trig = [s["lora"]["trigger"] for s in subjects if s.get("lora") and s["lora"].get("trigger") and s["lora"]["trigger"] not in prompt]
    if not trig:
        return prompt
    add = ", ".join(trig) + ", illustration"
    head = config.QUALITY + ", "
    if not prompt.startswith(head):
        return add + ", " + prompt
    words = prompt[len(head):].split(", ")
    n = 0
    while n < len(words) and _LEAD.match(words[n]):                                      # after the rating and who is in it, where Anima's captions put the names
        n += 1
    return head + ", ".join(words[:n] + [add] + words[n:])


def with_tags(prompt: str, tags: str) -> str:
    """Style words right after the quality words (where Anima reads them most strongly), unless they are already in."""
    tags = (tags or "").strip().strip(",")
    if not tags or tags in prompt:
        return prompt
    head = config.QUALITY + ", "
    return prompt.replace(head, head + tags + ", ", 1) if prompt.startswith(head) else tags + ", " + prompt


_EARS = ("bear", "wolf", "fox", "cat", "dog", "rabbit", "bunny", "elf", "deer", "tiger", "lion", "mouse", "raccoon")


def name_to_character(words: str, subjects: list[dict] | None) -> tuple[str, list[str]]:
    """The owner's words with each ticked person's name put as the picture model reads it: `robin_bear` (or `Robin`, `Robin's`) becomes "the main character" (the name itself means nothing to
    the model; their trigger word and count tag carry who they are), and an animal after the name (`robin_bear`) becomes that animal's ears as a tag (`bear ears`). -> (words, extra tags)"""
    tags: list[str] = []
    for s in subjects or []:
        name = (s.get("name") or "").strip()
        if not name:
            continue
        pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(name) + r"(?:_(" + "|".join(_EARS) + r"))?(?![A-Za-z0-9])", re.I)

        def swap(m):
            if m.group(1):
                tags.append(f"{m.group(1).lower()} ears")
            return "the main character"
        words = pat.sub(swap, words)
    return words, list(dict.fromkeys(tags))


def compose_override(words: str, *, lora: dict | None = None, subjects: list[dict] | None = None) -> str:
    """The prompt of a card whose deck-list line says `| art: <words>`: the owner's words replace everything that would have been written for the card (the scene and its tags, the style
    direction, the people's looks). What stays is what makes the picture model work: the quality words, the rating, the style LoRA's own words (trigger, series, artist: its card), and the
    full-bleed phrase. The LoRAs themselves (style and people) are applied at draw time as for any card, and the people's trigger words are put in then too (`with_triggers`)."""
    words, ears = name_to_character(words, subjects)                                         # the ticked people: their count tag goes in front of their trigger, their name in the words becomes "the main character"
    always = [t.strip() for s in subjects or [] for t in s.get("override_tags") or [] if t.strip()]                  # what the owner wants in every picture of this person (`override_tags`: freckles, red hair, bear ears)
    tags = list(dict.fromkeys(always + [t for t in ears if t.lower() not in {a.lower() for a in always}]))
    parts = [config.QUALITY, "safe"] + _count_tags(subjects or []) + lora_words(lora) + tags + ["full bleed illustration, filling the entire frame"]
    return re.sub(r"\s+", " ", ", ".join(p for p in parts if p) + ". " + words.strip()).strip()


def compose(scene: dict, *, subjects: list[dict] | None = None, direction: str = "", shape: str = "landscape", no_humans: bool = False, lora: dict | None = None, distance: int = 0) -> str:
    """The final prompt, in Anima's caption order: quality words, the rating, who is in it, the style LoRA's series and artist, the writer's scene tags, the style direction as tags, the
    subjects' looks (always), then the scene sentence, the subjects' sentences and the style direction in words. (The people's LoRA trigger words go in at draw time: `with_triggers`.)"""
    subjects = subjects or []
    parts = [config.QUALITY, "safe"] + _count_tags(subjects) + lora_words(lora)
    seen = set(p.lower() for p in parts)
    looks = [t for s in subjects for t in s.get("tags", [])]
    if distance >= 1:
        looks = _far_tags(looks)                                                            # a far camera keeps who they are (hair, skin, ears) and drops what only a close one sees (eyes)
    for t in scene.get("tags", []) + scene.get("style_tags", []) + looks:

        if t.lower() not in seen:
            seen.add(t.lower())
            parts.append(t)
    parts.append("full bleed illustration, filling the entire frame")                  # without this the model sometimes draws a narrow panel on a white page
    text = ", ".join(p for p in parts if p)
    sentences = [scene.get("scene", "")] + [f"The main character looks like this: {s['sentence'].strip().rstrip('.')}." for s in subjects if s.get("sentence") and distance < 1]
    if direction.strip():
        sentences.append(f"Style direction: {direction.strip()}")
    return re.sub(r"\s+", " ", text + ". " + " ".join(x for x in sentences if x)).strip()
