"""Reading a deck list: the plain-text export every deck site offers ("4 Lightning Bolt", "4x Lightning Bolt (M10) 146", "SB: 2 Negate", section headings).

A line may end with `| art: <words>`: the owner's own picture prompt for that card (`1 Sol Ring | art: a glowing ring on a velvet cushion`). It replaces the prompt the language model would have
written for the card (see `prompts.compose_override`); the rest of the line reads as it always did. And/or `| stamp: <mark>` (`| stamp: A`, `| stamp: core`): a rubber stamp printed in the card's
bottom-left corner (see `stamps.py`); the two can come in either order (`| art: words | stamp: A`). On a token line, `| token: 1/1 green and white` says which token of that name it is (see `tokens.py`)."""
from __future__ import annotations

import re
from dataclasses import dataclass

_LINE = re.compile(r"^(?:(?P<sb>SB:)\s*)?(?:(?P<qty>\d+)\s*x?\s+)?(?P<name>.+?)\s*(?:\((?P<set>[A-Za-z0-9]{2,6})\)\s*(?P<num>[\w\-★]+)?)?\s*(?:\*[A-Za-z]+\*)?\s*$")
_TAG = re.compile(r"\s*\[([A-Za-z][^\]]*)\]\s*$")
_ART = re.compile(r"\s*\|\s*art\s*:\s*(.*?)\s*$", re.I)                                     # `| art: your own picture prompt`, to the end of the line
_STAMP = re.compile(r"\s*\|\s*stamp\s*:\s*([^|]*?)\s*(?=\||$)", re.I)                                  # `| stamp: A`, up to the next `|` or the end of the line
_TOKEN = re.compile(r"\s*\|\s*token\s*:\s*([^|]*?)\s*(?=\||$)", re.I)                                      # `| token: 1/1 green and white`, up to the next `|` or the end of the line
_EXTRA = re.compile(r"\s*\|\s*(?:art|stamp|token)\s*:", re.I)                                              # where the line's own extras begin
_SECTIONS = {"deck": "main", "main": "main", "mainboard": "main", "maindeck": "main", "commander": "commander", "commanders": "commander", "companion": "sideboard",
             "sideboard": "sideboard", "side": "sideboard", "maybeboard": "maybe", "considering": "maybe", "tokens": "tokens"}


def split_extras(line: str) -> tuple[str, str, str, str, str]:
    """(the line without its extras, the `| art:` words, the `| stamp:` mark, the `| token:` words, the extras as written). The extras start at the first `| art:`, `| stamp:` or `| token:`
    and run to the end of the line."""
    m = _EXTRA.search(line)
    if not m:
        return line, "", "", "", ""
    tail = line[m.start():]
    stamp = token = ""
    rest = tail
    sm = _STAMP.search(rest)
    if sm:
        stamp, rest = sm.group(1).strip(), rest[:sm.start()] + rest[sm.end():]
    tm = _TOKEN.search(rest)
    if tm:
        token, rest = tm.group(1).strip(), rest[:tm.start()] + rest[tm.end():]
    am = _ART.search(rest)
    return line[:m.start()].rstrip(), (am.group(1).strip() if am else ""), stamp, token, tail


@dataclass
class Entry:
    qty: int
    name: str
    section: str = "main"
    set: str = ""
    number: str = ""
    art: str = ""                                                                # the owner's own picture prompt for the card (`| art: ...`), or ""
    stamp: str = ""                                                              # the rubber stamp for its bottom-left corner (`| stamp: A`), or ""
    token: str = ""                                                              # which token a token line means (`| token: 1/1 green and white`), or ""


def parse(text: str) -> list[Entry]:
    """Every card line in the list, merged by (name, section, printing, art words, stamp): a card on two lines with different `| art:` words is two cards. Blank lines, // comments and headings are not cards; a blank line after a sideboard heading stays in it."""
    out: dict[tuple, Entry] = {}
    section = "main"
    for raw in text.splitlines():
        line = raw.strip().lstrip("﻿")
        if not line or line.startswith(("//", "#")):
            continue
        head = line.rstrip(":").strip().lower()
        if head in _SECTIONS and not line[0].isdigit():
            section = _SECTIONS[head]
            continue
        line, art, stamp, token, _ = split_extras(line)                          # `| art: ...` / `| stamp: ...` / `| token: ...` end the line (after any category): cut off before the card is read
        tag = _TAG.search(line)                                                  # Archidekt's text export ends a line with its category: `[Creature]`, `[Commander{top}]`
        if tag:
            line = line[:tag.start()].rstrip()
        m = _LINE.match(line)
        if not m:
            continue
        name = m.group("name").strip()
        if not name or name.lower() in _SECTIONS:
            continue
        sec = "sideboard" if m.group("sb") else section
        if tag and tag.group(1).lower().startswith("commander"):
            sec = "commander"
        elif tag and tag.group(1).lower().startswith("token"):
            sec = "tokens"
        elif tag and tag.group(1).lower().startswith(("sideboard", "maybeboard")):
            sec = "sideboard" if tag.group(1).lower().startswith("side") else "maybe"
        qty = int(m.group("qty") or 1)
        set_, num = (m.group("set") or "").lower(), m.group("num") or ""
        key = (name.lower(), sec, set_, num, " ".join(art.lower().split()), stamp.lower(), " ".join(token.lower().split()))       # the same card from different printings stays separate: `10x Swamp (40k) 310` and `10x Swamp (40k) 312`; so do different `| art:` words (six Forests, six pictures)
        if key in out:
            out[key].qty += qty
        else:
            out[key] = Entry(qty=qty, name=name, section=sec, set=set_, number=num, art=art, stamp=stamp, token=token)
    return list(out.values())
