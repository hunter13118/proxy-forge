"""
Which token a deck-list line means, and tokens that are not on Scryfall.

A token line may say what kind it is: `8x Elf Warrior | token: 1/1 green and white`, `3x Beast | token: 4/4 green with trample`, `2x Soldier | token: 2/2 white with vigilance`. The words after
`token:` are read like this:
  - a size (`2/2`, `*/*`),
  - colours (`green and white`, `white`, `colorless`, or the letters `GW`),
  - what it is besides its creature types (`artifact`, `legendary`, `enchantment`, `snow`),
  - `with ...`: its abilities (`with flying and vigilance`), or rules text in quotes (`with "Sacrifice this token: Draw a card."`),
  - `custom`: do not look for it on Scryfall, make it.
The Scryfall token of that name which has all of this is used (so its real data, and its real printings for official art). When there is none, a card is made from the words: a token of
its own, drawn with AI art, that official-art settings leave alone. Anything the words did not say is taken from the token the name alone would give (the commonest one) when one exists.
"""
from __future__ import annotations

import hashlib
import re

COLORS = {"white": "W", "blue": "U", "black": "B", "red": "R", "green": "G"}
LETTER = {v: k for k, v in COLORS.items()}
ORDER = "WUBRG"
TYPE_WORDS = ("legendary", "artifact", "enchantment", "snow")
_SIZE = re.compile(r"(?<![\w/])(\d+|\*|x)\s*/\s*(\d+|\*|x)(?![\w/])", re.I)
_WITH = re.compile(r"\b(?:with|that has|that have|having)\b\s*(.*)$", re.I | re.S)
KEYWORDS = ("flying", "first strike", "double strike", "deathtouch", "haste", "hexproof", "indestructible", "lifelink", "menace", "reach", "trample", "vigilance", "defender", "flash", "ward",
            "shroud", "fear", "intimidate", "skulk", "infect", "wither", "persist", "undying", "changeling", "prowess")


def _norm(s: str) -> str:
    return " ".join((s or "").lower().split())


def colors_of(words: str) -> list[str] | None:
    """The colours a phrase names in WUBRG order (`green and white`, `GW`, `green-white`), [] for colorless, None when it names none."""
    low = words.lower()
    found = {c for w, c in COLORS.items() if re.search(rf"\b{w}\b", low)}
    if re.search(r"\bcolou?rless\b", low):
        return []
    if not found:
        m = re.search(r"(?<![A-Za-z])([WUBRG]{1,5})(?![A-Za-z])", words)                     # the letters as typed (capitals only: `w` is not white)
        if m:
            found = set(m.group(1))
    return [c for c in ORDER if c in found] if found else None


def parse_spec(spec: str) -> dict:
    """What a `| token:` says: {"power", "toughness", "colors" (None = not said), "types" [...], "abilities" (text), "custom" (bool), "unknown" [words it did not understand]}."""
    text = (spec or "").strip()
    out: dict = {"power": None, "toughness": None, "colors": None, "types": [], "abilities": "", "custom": False, "unknown": []}
    m = _WITH.search(text)
    if m:
        out["abilities"] = m.group(1).strip().rstrip(".")
        text = text[:m.start()]
    sm = _SIZE.search(text)
    if sm:
        out["power"], out["toughness"] = sm.group(1).upper(), sm.group(2).upper()
        text = text[:sm.start()] + " " + text[sm.end():]
    out["colors"] = colors_of(text)
    rest = re.sub(r"\b(?:colou?rless|white|blue|black|red|green|and|or|a|an|the|token|creature)\b", " ", text, flags=re.I)
    rest = re.sub(r"(?<![A-Za-z])[WUBRG]{1,5}(?![A-Za-z])", " ", rest) if out["colors"] else rest
    bare = [k for k in sorted(KEYWORDS, key=len, reverse=True) if re.search(rf"\b{k}\b", rest, re.I)]          # `1/1 white flying` is as good as `1/1 white with flying`
    for k in bare:
        rest = re.sub(rf"\b{k}\b", " ", rest, flags=re.I)
    if bare:
        out["abilities"] = ", ".join(bare + ([out["abilities"]] if out["abilities"] else []))
    for w in re.findall(r"[A-Za-z*'-]+", rest):
        lw = w.lower()
        if lw in TYPE_WORDS:
            out["types"].append(lw)
        elif lw == "custom":
            out["custom"] = True
        else:
            out["unknown"].append(w)
    return out


def _has_ability(oracle: str, ability: str) -> bool:
    return _norm(ability) in _norm(oracle)


def abilities_of(text: str) -> list[str]:
    """`flying and vigilance`, `flying, vigilance` -> ["flying", "vigilance"]; quoted or sentence-like rules text stays whole."""
    t = (text or "").strip()
    if not t:
        return []
    if re.search(r"[\":.]", t):
        return [t.strip("\"'")]
    parts = [p.strip() for p in re.split(r",|\band\b|&", t) if p.strip()]
    return parts


def matcher(spec: dict):
    """A function for `Printings.token_card`: does this Scryfall card (a dict) have everything the spec asked for?"""
    want = abilities_of(spec.get("abilities", ""))

    def ok(card: dict) -> bool:
        face = (card.get("card_faces") or [card])[0]
        p, t = face.get("power", card.get("power")), face.get("toughness", card.get("toughness"))
        if spec.get("power") is not None and (str(p).upper(), str(t).upper()) != (spec["power"], spec["toughness"]):
            return False
        if spec.get("colors") is not None and sorted(card.get("colors") or face.get("colors") or []) != sorted(spec["colors"]):
            return False
        tl = _norm(face.get("type_line") or card.get("type_line"))
        if any(w not in tl for w in spec.get("types", [])):
            return False
        oracle = face.get("oracle_text") or card.get("oracle_text") or ""
        return all(_has_ability(oracle, a) for a in want)
    return ok


def custom_card(name: str, spec: dict, base: dict | None = None) -> dict:
    """A Scryfall-shaped card for a token that is not on Scryfall (`base`: the card the name alone gives, whose other details are kept). Its oracle id is made from the name and the words, so
    the same line is always the same card and a different one is a different card."""
    face = ((base or {}).get("card_faces") or [base or {}])[0] if base else {}
    power = spec["power"] if spec.get("power") is not None else face.get("power")
    toughness = spec["toughness"] if spec.get("toughness") is not None else face.get("toughness")
    colors = spec["colors"] if spec.get("colors") is not None else list(face.get("colors") or (base or {}).get("colors") or [])
    creature = power is not None
    base_type = (face.get("type_line") or (base or {}).get("type_line") or "")
    sub = base_type.split("—", 1)[1].strip() if "—" in base_type else name
    words = [w for w in base_type.split("—")[0].split() if w not in ("Token", "Creature")] + [w.capitalize() for w in spec.get("types", [])]
    supers = [w for w in ("Legendary", "Snow") if w in words]
    kind = " ".join(["Token"] + supers + [w for w in dict.fromkeys(words) if w not in supers] + (["Creature"] if creature else []))
    type_line = f"{kind} — {sub}" if (creature or sub) else kind
    abil = abilities_of(spec.get("abilities", ""))
    if abil and re.search(r"[\":.]", spec["abilities"]):
        oracle = abil[0]
    elif abil:
        oracle = ", ".join([abil[0][:1].upper() + abil[0][1:]] + abil[1:])
    else:
        oracle = face.get("oracle_text") or (base or {}).get("oracle_text") or ""
    ident = hashlib.sha1((_norm(name) + "|" + _norm(repr(sorted((k, str(v)) for k, v in spec.items() if k not in ("unknown",))))).encode("utf8")).hexdigest()[:12]
    return {"object": "card", "id": f"custom-{ident}", "oracle_id": f"custom-{ident}", "name": name, "layout": "token", "set": "", "type_line": type_line, "oracle_text": oracle, "mana_cost": "",
            "power": power, "toughness": toughness, "colors": colors, "color_identity": colors, "flavor_text": ""}


def is_custom(unit_or_card: dict) -> bool:
    return str(unit_or_card.get("oracle_id") or "").startswith("custom-")


def color_words(colors: list[str]) -> str:
    names = [LETTER[c] for c in ORDER if c in (colors or [])]
    return "colorless" if not colors else (" and ".join(names) if len(names) < 3 else ", ".join(names[:-1]) + " and " + names[-1])


def spec_of(u: dict) -> str:
    """The `| token:` words that mean this card as it is now (what to paste into the deck list): `1/1 green and white`, `4/4 green with trample`."""
    bits = []
    if u.get("power") is not None and u.get("toughness") is not None:
        bits.append(f"{u['power']}/{u['toughness']}")
    if u.get("colors") or bits:                                                       # a colourless creature says so; a colourless artifact token needs no word for it
        bits.append(color_words(u.get("colors") or []))
    tl = _norm(u.get("type_line"))
    bits += [w for w in TYPE_WORDS if re.search(rf"\b{w}\b", tl)]
    oracle = (u.get("oracle_text") or "").strip().replace("\n", " ")
    if oracle:
        words = abilities_of(oracle.lower()) if not re.search(r"[\":.{]", oracle) else []
        bits.append("with " + (" and ".join(w for w in words) if words else f'"{oracle}"'))
    return " ".join(bits)


EDIT_FIELDS = ("power", "toughness", "colors", "type_line", "oracle_text")


def clean_edit(edit: dict) -> dict:
    """A token edit as it may be saved: only these fields, power and toughness short, colours from WUBRG, the type line and rules text of sensible length. Raises ValueError."""
    out: dict = {}
    for f in ("power", "toughness"):
        if f in edit:
            v = str(edit[f]).strip().upper()
            if v and not re.fullmatch(r"\d{1,2}|\*|X|\d\+\*|\*\+\d", v):
                raise ValueError("power and toughness are numbers, * or X")
            out[f] = v or None
    if "colors" in edit:
        cs = edit["colors"]
        if not isinstance(cs, list) or any(c not in ORDER for c in cs):
            raise ValueError("colours are letters from W U B R G")
        out["colors"] = [c for c in ORDER if c in cs]
    for f, n in (("type_line", 80), ("oracle_text", 500)):
        if f in edit:
            v = str(edit[f]).strip()
            if len(v) > n:
                raise ValueError(f"{f.replace('_', ' ')} is longer than {n} characters")
            out[f] = v
    return out


def set_edit(u: dict, edit: dict, reset: bool = False) -> None:
    """The owner changes a token (`edit`: some of EDIT_FIELDS, already through `clean_edit`) or puts it back as it was (`reset`). Only what differs from the card's own details is kept as an edit."""
    base = u.get("token_base") or {f: u.get(f) for f in EDIT_FIELDS}
    cur = {} if reset else {**(u.get("token_edit") or {}), **edit}
    cur = {f: v for f, v in cur.items() if v != base.get(f) and not (v in (None, "") and base.get(f) in (None, ""))}
    if cur:
        u["token_edit"] = cur
    else:
        u.pop("token_edit", None)
    apply_edit(u)
    u["token_spec"] = spec_of(u)


def apply_edit(u: dict) -> None:
    """Put the owner's edits (`u["token_edit"]`) over the card's own fields, remembering the card's own first so the edit can be undone (`u["token_base"]`)."""
    edit = u.get("token_edit") or {}
    if not edit:
        base = u.pop("token_base", None)
        if base:
            u.update(base)
        return
    u.setdefault("token_base", {f: u.get(f) for f in EDIT_FIELDS})
    u.update(edit)
