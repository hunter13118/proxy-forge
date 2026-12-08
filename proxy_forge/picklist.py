"""
Writing the art the owner chose back into the deck list. A card hung by hand (Loupe, or Replace cards by rule) is `locked` on a printing; this puts that printing's set and collector number on
the card's line(s) of the list (`1 Sol Ring` -> `1 Sol Ring (CMM) 410`), so importing the list again honors the choice ("Honor the set stated in the deck list"). The list is rebuilt from the
original text every time (`deck["text_original"]`), so a card put back on other art gets its old line back, and running it twice changes nothing more.

A card that was split (some copies on one printing, some on another) has its line split the same way, and sideboard and main-deck copies of one card are kept apart: only the copies that were
hung are changed. Lines that already name a different set are left alone in that case: they belong to another printing.
"""
from __future__ import annotations

import re

from . import deck as decklist

_FOIL = re.compile(r"\s*(\*[A-Za-z]+\*)\s*$")
_NUMBER = re.compile(r"^[\w\-★]+$")


def scan(text: str) -> list[dict]:
    """Every line of the list as a record. Card lines carry what `deck.parse` would read from them (and what is needed to write them again); the rest only their text."""
    section, out = "main", []
    for raw in text.splitlines():
        rec: dict = {"raw": raw, "card": False}
        out.append(rec)
        line = raw.strip().lstrip("﻿")
        if not line or line.startswith(("//", "#")):
            continue
        head = line.rstrip(":").strip().lower()
        if head in decklist._SECTIONS and not line[0].isdigit():
            section = decklist._SECTIONS[head]
            continue
        line, _art, _stamp, _token, art_tail = decklist.split_extras(line)               # `| art: ...`, `| stamp: ...` and `| token: ...` are carried along untouched, as part of the line's tail
        tag = decklist._TAG.search(line)
        body, tail = (line[:tag.start()].rstrip(), line[tag.start():]) if tag else (line, "")
        tail += art_tail
        m = decklist._LINE.match(body)
        if not m:
            continue
        name = m.group("name").strip()
        if not name or name.lower() in decklist._SECTIONS:
            continue
        sec = "sideboard" if m.group("sb") else section
        if tag and tag.group(1).lower().startswith("commander"):
            sec = "commander"
        elif tag and tag.group(1).lower().startswith("token"):
            sec = "tokens"
        elif tag and tag.group(1).lower().startswith(("sideboard", "maybeboard")):
            sec = "sideboard" if tag.group(1).lower().startswith("side") else "maybe"
        foil = _FOIL.search(body)
        rec.update(card=True, name=name, qty=int(m.group("qty") or 1), section=sec, sb=sec == "sideboard", set=(m.group("set") or "").lower(), num=(m.group("num") or ""),
                   prefix="SB: " if m.group("sb") else "", tail=tail, foil=(" " + foil.group(1)) if foil else "")
    return out


def _line(r: dict, set_: str, num: str, qty: int) -> str:
    stated = f" ({set_.upper()})" + (f" {num}" if num else "") if set_ else ""
    return f"{r['prefix']}{qty} {r['name']}{stated}{r['foil']}{r['tail']}"


def _same(r: dict, set_: str, num: str) -> bool:
    return r["set"] == set_.lower() and r["num"].lower() == num.lower()


def apply(text: str, groups: list[dict]) -> tuple[str, int]:
    """The list with every group's picks written in, and how many lines changed (see `apply_origin`)."""
    out, changed, _ = apply_origin(text, groups)
    return out, changed


def apply_origin(text: str, groups: list[dict]) -> tuple[str, int, list[int]]:
    """The list with every group's picks written in, how many lines changed, and for every line of the result the index of the line of `text` it came from (a split line has several).
    A group is {"names": {lowercase names the list may call the card}, "whole": bool, "picks": [{"set", "number", "main", "sb"}]}: `whole` puts the one pick on every line of the card;
    otherwise each pick takes `main` + `sb` copies (see the module note)."""
    recs = scan(text)
    for g in groups:
        mine = [r for r in recs if r["card"] and r["section"] != "maybe" and r["name"].lower() in g["names"]]
        for p in g["picks"]:
            if not _NUMBER.match(p["number"] or ""):
                continue                                                                  # a collector number the list cannot spell: leave the card's lines as they are
            if g["whole"]:
                for r in mine:
                    r["alloc"], r["left"] = [(p["set"], p["number"], r["qty"])], 0
                break
            for pool, n in ((False, p["main"]), (True, p["sb"])):
                cand = [r for r in mine if r["sb"] == pool and r.get("left", r["qty"]) > 0 and not (r["set"] and not (r["set"] == p["set"] and r["num"].lower() in ("", p["number"].lower())))]
                cand.sort(key=lambda r: 0 if _same(r, p["set"], p["number"]) else 1)         # lines that already say so first, then the ones that say nothing
                for r in cand:
                    if n <= 0:
                        break
                    t = min(r.get("left", r["qty"]), n)
                    r.setdefault("alloc", []).append((p["set"], p["number"], t))
                    r["left"] = r.get("left", r["qty"]) - t
                    n -= t
    out, changed, origin = [], 0, []
    for n, r in enumerate(recs):
        alloc = r.get("alloc")
        if not alloc:
            out.append(r["raw"])
            origin.append(n)
            continue
        merged: dict[tuple[str, str], int] = {}
        for s, num, t in alloc:
            merged[(s, num)] = merged.get((s, num), 0) + t
        left = r.get("left", 0)
        if left == 0 and len(merged) == 1 and _same(r, *next(iter(merged))):
            out.append(r["raw"])                                                            # already says so: keep the line exactly as it was written
            origin.append(n)
            continue
        lines = [_line(r, s, num, t) for (s, num), t in merged.items()]
        if left > 0:
            lines.append(_line(r, r["set"], r["num"], left))
        out.extend(lines)
        origin.extend([n] * len(lines))
        changed += 1
    return "\n".join(out) + ("\n" if text.endswith("\n") else ""), changed, origin


def unpick(old_original: str, old_text: str, origin: list[int], submitted: str) -> str:
    """The list the owner edited, as it would have been before any pick was written into it: lines left as they were (the same as in `old_text`) go back to the line of `old_original` they
    came from (`origin`, as `apply_origin` gave it); lines the owner added or changed stay as typed. So a card put back on other art later gets the line the owner wrote, not the pick."""
    import difflib
    orig, old, new = old_original.splitlines(), old_text.splitlines(), submitted.splitlines()
    if len(origin) != len(old) or any(o >= len(orig) for o in origin):
        return submitted
    out: list[str] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            seen = None
            for i in range(i1, i2):
                if origin[i] != seen:                                                       # a line that was split into several comes back as the one line
                    out.append(orig[origin[i]])
                    seen = origin[i]
        elif tag in ("replace", "insert"):
            out.extend(new[j1:j2])
    return "\n".join(out) + ("\n" if submitted.endswith("\n") else "")


def groups(deck: dict) -> tuple[list[dict], int]:
    """The picks of a deck, per card, as `apply` takes them: ([group, ...], how many names belong to two different cards and are left alone). Only cards hung by hand (`locked`) on an official printing count."""
    units = deck.get("units") or {}
    by_keys: dict[tuple, set[str]] = {}
    for e in deck.get("entries") or []:
        if not e.get("found") or not e.get("keys"):
            continue
        tk = tuple(e["keys"])
        names = by_keys.setdefault(tk, set())
        names.add(e["name"].lower())
        names.update(units[k]["name"].lower() for k in tk if k in units)
        if len(tk) > 1:
            names.add(" // ".join(units[k]["name"] for k in tk if k in units).lower())
    claimed: dict[str, int] = {}
    for names in by_keys.values():
        for n in names:
            claimed[n] = claimed.get(n, 0) + 1
    ambiguous = {n for n, c in claimed.items() if c > 1}                                    # two different cards of one name (tokens): which line is whose cannot be told
    out = []
    for tk, names in by_keys.items():
        for k in tk:
            subs = [u for u in units.values() if u.get("split_of") == k]
            pool = subs or ([units[k]] if k in units else [])
            hung = [u for u in pool if u.get("locked") and u.get("printing") and u.get("art_source", "forge") != "forge"]
            if not hung:
                continue
            picks = [{"set": u["printing"]["set"], "number": str(u["printing"]["cn"]), "main": max(0, int(u["copies"]) - int(u.get("sb", 0))), "sb": int(u.get("sb", 0))} for u in hung]
            out.append({"names": names - ambiguous, "whole": not subs, "picks": picks})
            break                                                                           # a double-faced card: its front face's pick is the card's
    return out, len(ambiguous)
