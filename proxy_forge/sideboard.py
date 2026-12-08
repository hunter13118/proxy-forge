"""
The sideboard, as the deck remembers it. A unit's `sb` is how many of its copies came from the sideboard (a card can be in the main deck and the sideboard at once: `copies` is
both). Any sideboard card, and any token, can be made two-sided: `deck["sb_pairs"]` maps a card (the front) to another such card (the back), whether or not Scryfall ever shipped them together. A pair prints as one sheet slot, so the two share a
sleeve. Pairs are by key, and the arithmetic below is mirrored in web/js/sideboard.js (`livePairs`): the Press preview must show what the PDF will print.
"""
from __future__ import annotations


def annotate(deck: dict) -> dict:
    """Fill in `sb` on the units of a deck imported before it was recorded, from the lines of its list (`entries`). Changes the dict in place."""
    units = deck.get("units") or {}
    if all("sb" in u for u in units.values()):
        return deck
    legacy: dict[str, int] = {}
    for e in deck.get("entries") or []:
        if e.get("section") == "sideboard":
            for k in e.get("keys") or []:
                legacy[k] = legacy.get(k, 0) + int(e.get("qty", 1))
    for k, u in units.items():
        u.setdefault("sb", min(legacy.get(k, 0), int(u.get("copies", 0))))
    return deck


def split_on(deck: dict) -> bool:
    """The deck's "I hate double-sided cards" setting (`back.split`): every face of a double-faced card is a card of its own, and a back face is treated like a token."""
    return bool((deck.get("back") or {}).get("split"))


def is_back_face(u: dict) -> bool:
    """The second face of a double-faced card (the units of one card are `<oracle id>-0`, `-1`)."""
    return int(u.get("faces", 1)) > 1 and int(u.get("face", 0)) == 1


def pairable(u: dict, split: bool = False) -> int:
    """How many copies of a unit may go on a sleeve: the sideboard's copies, or every copy of a token (a token goes on the back of anything, wherever the list put it). With the deck's split
    setting a back face is like a token: all its copies may go on a sleeve, with anything."""
    return int(u.get("copies", 0)) if (u.get("is_token") or (split and is_back_face(u))) else int(u.get("sb", 0))


def eligible(deck: dict, key: str, dfc: bool, split: bool | None = None) -> bool:
    """A card that can be one side of a sleeve: a sideboard card or a token (or, with the split setting, a back face), and not a double-faced card that already has its other side for a back
    (the split setting is the end of that: every face is a card of its own)."""
    split = split_on(deck) if split is None else split
    u = (deck.get("units") or {}).get(key)
    return bool(u) and key in (deck.get("order") or []) and pairable(u, split) > 0 and not (dfc and not split and int(u.get("faces", 1)) > 1)


def validate(deck: dict, pairs: dict, dfc: bool) -> dict[str, str]:
    """`pairs` as it may be saved: sideboard cards and tokens only, no card on two sleeves, none on its own back. Raises ValueError saying what is wrong."""
    seen: set[str] = set()
    for front, back in pairs.items():
        if front == back:
            raise ValueError("a card cannot be its own back")
        for k in (front, back):
            if not eligible(deck, k, dfc):
                raise ValueError(f"{(deck.get('units') or {}).get(k, {}).get('name', k)} is not a sideboard card or token that can be two-sided")
            if k in seen:
                raise ValueError(f"{deck['units'][k]['name']} is on two sleeves: a card can only be in one pair")
            seen.add(k)
    return dict(pairs)


def live_pairs(deck: dict, copies: bool = True, dfc: bool = True) -> list[tuple[str, str, int]]:
    """(front key, back key, how many sleeves) for every saved pair that still holds. Only sideboard copies (all copies, for a token) pair up: with 2 sideboard Negate and 1 sideboard Duress there is one
    sleeve, and the second Negate prints on its own. `copies=False` is a print of one of each card."""
    units = deck.get("units") or {}
    split = split_on(deck)
    out, used = [], set()
    for front, back in (deck.get("sb_pairs") or {}).items():
        if front == back or front in used or back in used or not eligible(deck, front, dfc) or not eligible(deck, back, dfc):
            continue
        uf, ub = units[front], units[back]
        nf, nb = (int(uf["copies"]), int(ub["copies"])) if copies else (1, 1)
        n = min(min(pairable(uf, split), nf), min(pairable(ub, split), nb))
        if n > 0:
            out.append((front, back, n))
            used.update((front, back))
    return out
