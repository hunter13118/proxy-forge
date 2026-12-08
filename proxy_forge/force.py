"""
Force new art onto chosen cards of a deck.

You pick the cards to rework (worth less than a price, printed outside some sets, or all of them) and the ranking the new art must satisfy (`vault.normalize`: "a Secret Lair art if
there is one, else the priciest"). `plan` is a pure local query: it says which cards would change, from what to what, and why the others stay. Nothing is written. The engine then hangs
the printings of the plan (engine.force_art), locking each card so a later re-resolve of the deck leaves it alone, like a printing chosen by hand.

A card is only reworked when the best art under the ranking is strictly better than what it hangs on now: art that already ties the best one is left alone, so asking for "a Secret Lair
art" on a card with none changes nothing.

Rules: tokens are never touched; cards hung by hand (`locked`) and AI-art cards only when asked; "worth less than" looks at the printing the card hangs on now (its best allowed finish,
Vault's switches), and a printing without a price counts as worth nothing.
"""
from __future__ import annotations

from . import resolver, vault
from .printings import Printings


class ForceError(ValueError):
    pass


def _ppl(p: dict, price: tuple | None, cur: str) -> dict:
    return {**resolver.brief(p), "amount": price[0] if price else None, "finish": price[1] if price else None, "currency": cur}


def plan(pr: Printings, deck: dict, pol: dict, target: dict, priority: list[dict]) -> dict:
    """{"changes": [{key, name, copies, from, to, why}], "skipped": {reason: n}, "checked": n}. `target`: below (a price), outside (sets), everything, include_locked, include_ai, keys."""
    crit = vault.normalize(priority)
    if not crit:
        raise ForceError("say what the new art should be: add at least one ranking step")
    below, outside = target.get("below"), [s.lower() for s in target.get("outside") or [] if s]
    if below is None and not outside and not target.get("everything"):
        raise ForceError("choose which cards to rework: below a price, outside some sets, or every card")
    vpol = {**pol.get("vault", {}), "scope": False}
    cur = vpol.get("currency", "usd")
    fam = set(pr.family(outside)) if outside else set()
    ask = {**pol, "source": "vault", "priority": crit, "vault": vpol}
    only = set(target["keys"]) if target.get("keys") is not None else None
    changes: list[dict] = []
    skipped: dict[str, int] = {}

    def skip(why: str):
        skipped[why] = skipped.get(why, 0) + 1

    checked = 0
    for k in deck["order"]:
        u = deck["units"][k]
        if only is not None and k not in only:
            continue
        checked += 1
        if u.get("is_token"):
            skip("token")
            continue
        if u.get("locked") and not target.get("include_locked"):
            skip("hung by hand")
            continue
        now = pr.by_id((u.get("printing") or {}).get("id") or "") if (u.get("art_source", "forge") != "forge") else None
        if now is None and not target.get("include_ai"):
            skip("AI art")
            continue
        price = vault.printing_price(now, vpol) if now else None
        hit = bool(target.get("everything")) or (below is not None and (price is None or price[0] < below)) or (bool(outside) and (now is None or now["set_code"] not in fam))
        if not hit:
            skip("not a target")
            continue
        oid = resolver.oracle_of(pr, u)
        ranked = vault.appraise(pr, oid, ask) if oid else []
        if not ranked:
            skip("no printing to use")
            continue
        top = ranked[0]
        have = next((e for e in ranked if now and vault.variant_of(now) == (e["illustration_id"], e["treatment"])), None)
        if have is not None and (have is top or top["key"] >= have["key"]):
            skip("already as good as it gets")
            continue
        if now is not None and top["printing"]["id"] == now["id"]:
            skip("already as good as it gets")
            continue
        tp = (top["priced_printing"] if any(c["kind"] == "price" for c in crit) else None) or top["printing"]      # the printing that holds the price the ranking saw
        tprice = vault.printing_price(tp, vpol)
        changes.append({"key": k, "name": u["name"], "copies": u.get("copies", 1), "from": _ppl(now, price, cur) if now else None, "to": _ppl(tp, tprice, cur),
                        "why": vault.describe(crit)})
    return {"changes": changes, "skipped": skipped, "checked": checked, "currency": cur}
