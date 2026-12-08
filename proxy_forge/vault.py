"""
Vault: the most expensive art variant of each card (and Budget: the cheapest).

A variant is one illustration in one treatment (printings.variants), so the winner looks different from the others, not just the foil copy of the same card. Prices come from the
printings index (Scryfall's daily `usd`, `usd_foil`, `usd_etched`, `eur`, `eur_foil`: TCGplayer and Cardmarket). Every pick carries its reasoning (price, finish, provider, date); prices
are a daily snapshot and never called live.

Switches (policy["vault"]): currency usd|eur, foil (let foil/etched prices count), serialized (numbered cards may win), odd (oversized/gold-border may win), scope (only variants printed
in the Archive set chain). Unpriced variants are never chosen unless every variant is unpriced.

Priority (policy["priority"]): an ordered list of criteria that replaces the plain "priciest": e.g. [set SLD, price high] picks a Secret Lair art whenever one exists and the priciest
art otherwise. See `normalize` for the kinds. The same ranking drives `force.py` (rewriting chosen cards of a deck).
"""
from __future__ import annotations

import json
import time
from datetime import date

from . import resolver
from .printings import Printings

PROVIDER = {"usd": "tcgplayer", "eur": "cardmarket"}


def printing_price(p: dict, v: dict) -> tuple[float, str] | None:
    """(amount, finish) of one printing: the highest of the finishes that exist and are allowed."""
    cur = v.get("currency", "usd")
    finishes = json.loads(p["finishes"]) if isinstance(p["finishes"], str) else (p["finishes"] or [])
    opts = []
    if cur == "usd":
        if "nonfoil" in finishes and p["usd"] is not None:
            opts.append((p["usd"], "nonfoil"))
        if v.get("foil", True):
            if "foil" in finishes and p["usd_foil"] is not None:
                opts.append((p["usd_foil"], "foil"))
            if "etched" in finishes and p["usd_etched"] is not None:
                opts.append((p["usd_etched"], "etched"))
    else:
        if "nonfoil" in finishes and p["eur"] is not None:
            opts.append((p["eur"], "nonfoil"))
        if v.get("foil", True) and "foil" in finishes and p["eur_foil"] is not None:
            opts.append((p["eur_foil"], "foil"))
    return max(opts) if opts else None


def allowed(p: dict, v: dict) -> bool:
    promos = json.loads(p["promo_types"] or "[]")
    if not v.get("serialized", False) and "serialized" in promos:
        return False
    if not v.get("odd", False) and (p["border_color"] == "gold" or p["oversized"]):
        return False
    return True


KINDS = ("set", "price", "newest", "oldest", "treatment", "looks", "avoid")


def normalize(criteria) -> list[dict]:
    """A ranking recipe as the page sends it, cleaned up. Raises ValueError on anything it does not know.
    {"kind": "set", "sets": ["sld"]}: variants printed in these sets (and their children) first. {"kind": "price", "dir": "high"|"low"}. {"kind": "newest"} / {"kind": "oldest"}.
    {"kind": "treatment", "value": "borderless"}: that look first (`regular`, `showcase`, `borderless`, `extended` ...).
    {"kind": "looks", "order": [{"look": "fullart", "sets": ["pip", "ltr"]}, {"look": "extended"}]}: a priority order of looks: a variant with the first look wins, else one with the
    second, and so on; variants with none of them come last. Each look may carry its own order of sets (a subset rule): among the variants of that look, those printed in the first set win,
    then the second, and so on; the others follow. An order item may also be a bare string (`"extended"`). Put a price step after it to take the priciest within each tie.
    {"kind": "avoid", "looks": ["regular"]}: variants with any of these looks go last, so they are used only when nothing else exists (a veto that yields, not a filter)."""
    out: list[dict] = []
    for c in criteria or []:
        kind = c.get("kind") if isinstance(c, dict) else None
        if kind not in KINDS:
            raise ValueError(f"unknown ranking criterion: {kind!r}")
        if kind == "set":
            sets = [str(s).strip().lower() for s in c.get("sets") or [] if str(s).strip()]
            if not sets:
                raise ValueError("a set criterion needs at least one set")
            out.append({"kind": "set", "sets": sets})
        elif kind == "price":
            out.append({"kind": "price", "dir": "low" if c.get("dir") == "low" else "high"})
        elif kind == "treatment":
            value = str(c.get("value") or "").strip().lower()
            if not value:
                raise ValueError("a treatment criterion needs a treatment")
            out.append({"kind": "treatment", "value": value})
        elif kind == "looks":
            order: dict[str, list[str]] = {}
            for x in c.get("order") or []:
                look, sets = (x.get("look"), x.get("sets")) if isinstance(x, dict) else (x, [])
                look = str(look or "").strip().lower()
                if isinstance(sets, str):
                    sets = sets.replace(",", " ").split()
                if look and look not in order:
                    order[look] = list(dict.fromkeys(str(t).strip().lower() for t in sets or [] if str(t).strip()))
            if not order:
                raise ValueError("a looks criterion needs at least one look")
            out.append({"kind": "looks", "order": [{"look": k, "sets": v} for k, v in order.items()]})
        elif kind == "avoid":
            looks = list(dict.fromkeys(str(x).strip().lower() for x in c.get("looks") or [] if str(x).strip()))
            if not looks:
                raise ValueError("an avoid criterion needs at least one look")
            out.append({"kind": "avoid", "looks": looks})
        else:
            out.append({"kind": kind})
    return out


def criteria_of(pol: dict) -> list[dict]:
    """The ranking in force: the policy's `priority` list, else plain Vault (priciest) or Budget (cheapest)."""
    return normalize(pol.get("priority")) or [{"kind": "price", "dir": "low" if pol.get("source") == "budget" else "high"}]


def describe(crit: list[dict]) -> str:
    words = []
    for c in crit:
        k = c["kind"]
        words.append({"set": lambda: "in " + "/".join(s.upper() for s in c["sets"]), "price": lambda: "priciest" if c["dir"] == "high" else "cheapest", "newest": lambda: "newest",
                      "oldest": lambda: "oldest", "treatment": lambda: c["value"] + " look",
                      "looks": lambda: " > ".join(o["look"] + (f" ({'/'.join(t.upper() for t in o['sets'])})" if o["sets"] else "") for o in c["order"]) + " looks",
                      "avoid": lambda: "not " + "/".join(c["looks"])}[k]())
    return " then ".join(words)


def _ord(s: str | None) -> int | None:
    try:
        return date.fromisoformat(s).toordinal()
    except (TypeError, ValueError):
        return None


def _key(c: dict, e: dict, hits: dict[int, bool], i: int) -> float:
    """One criterion as a number: smaller is better."""
    k = c["kind"]
    if k == "set":
        return 0 if hits[i] else 1
    if k == "price":
        if e["amount"] is None:
            return float("inf")                                     # unpriced variants never beat a priced one on price
        return -e["amount"] if c["dir"] == "high" else e["amount"]
    if k == "treatment":
        return resolver._pref_rank({"treatment": e["treatment"]}, c["value"])
    if k == "avoid":
        return 1 if any(resolver._pref_rank({"treatment": e["treatment"]}, look) == 0 for look in c["looks"]) else 0
    if k == "looks":
        return e["looks"][i]                                         # (which look, which of its sets): both smaller is better
    rel = [x for x in (_ord(p["released_at"]) for p in e["pool"]) if x is not None]
    if not rel:
        return float("inf")
    return -max(rel) if k == "newest" else min(rel)


def appraise(pr: Printings, oid: str, pol: dict) -> list[dict]:
    """The card's art variants, best first under the ranking in force (`priority`, or the priciest / cheapest for Vault / Budget). Each carries `key`, its criteria as numbers (smaller is
    better), so two variants can be compared. Unpriced variants lose on price criteria. When a `set` criterion matches, the variant is hung from (and priced by) its printings in that set."""
    v = pol.get("vault", {})
    crit = criteria_of(pol)
    fams = {i: set(pr.family(c["sets"])) for i, c in enumerate(crit) if c["kind"] == "set"}
    chain = set(pr.family([c.lower() for c in pol.get("sets", [])])) if v.get("scope") and pol.get("sets") else None
    lfams = {(i, n): [set(pr.family([t])) for t in o["sets"]] for i, c in enumerate(crit) if c["kind"] == "looks" for n, o in enumerate(c["order"])}
    out = []
    for var in pr.variants(oid):
        ps = [p for p in var["printings"] if allowed(p, v) and resolver.usable(p)]
        if chain is not None:
            ps = [p for p in ps if p["set_code"] in chain]
        if not ps:
            continue
        hits = {i: any(p["set_code"] in fam for p in ps) for i, fam in fams.items()}
        pool = ps
        for i in fams:                                              # the first set criterion this variant meets decides which printings are in play
            if hits[i]:
                pool = [p for p in ps if p["set_code"] in fams[i]]
                break
        looks = {}
        for i, c in enumerate(crit):                                # a look's own set order: which look this variant has, then how early its set comes
            if c["kind"] != "looks":
                continue
            n = next((n for n, o in enumerate(c["order"]) if resolver._pref_rank({"treatment": var["treatment"]}, o["look"]) == 0), len(c["order"]))
            sub = 0
            if n < len(c["order"]) and c["order"][n]["sets"]:
                sub = len(c["order"][n]["sets"])
                for j, fam in enumerate(lfams[(i, n)]):
                    inside = [p for p in pool if p["set_code"] in fam]
                    if inside:
                        sub, pool = j, inside                       # hung from (and priced by) its printings in the favored set
                        break
            looks[i] = (n, sub)
        priced = [(printing_price(p, v), p) for p in pool]
        priced = [(pp, p) for pp, p in priced if pp]
        best_img = sorted(pool, key=lambda p: (-resolver.STATUS_RANK.get(p["image_status"], 0), _desc(p["released_at"])))[0]
        top = max(priced, key=lambda x: x[0][0]) if priced else None
        e = {"treatment": var["treatment"], "illustration_id": var["illustration_id"], "printing": best_img, "amount": top[0][0] if top else None,
             "finish": top[0][1] if top else None, "priced_in": top[1]["set_code"] if top else None, "priced_printing": top[1] if top else None, "n": len(ps), "pool": pool, "looks": looks}
        e["key"] = tuple(_key(c, e, hits, i) for i, c in enumerate(crit))
        out.append(e)
    out.sort(key=lambda e: (e["key"], -resolver.STATUS_RANK.get(e["printing"]["image_status"], 0)))
    return out


def variant_of(p: dict) -> tuple:
    """The (illustration, treatment) pair that names a printing's art variant, as `appraise` reports it."""
    return (p["illustration_id"] or p["id"], p["treatment"])


def _desc(s):
    return tuple(-ord(c) for c in (s or ""))


def as_of(pr: Printings) -> str:
    try:
        with pr._db() as db:
            t = float(db.execute("select v from meta where k='built_at'").fetchone()[0])
        return time.strftime("%Y-%m-%d", time.gmtime(t))
    except Exception:
        return ""


def pick(pr: Printings, unit: dict, pol: dict) -> dict:
    """The Vault (or Budget, or `priority`) choice for one card, as a resolver result with `price` (None when the winning variant has no price)."""
    oid = resolver.oracle_of(pr, unit)
    if oid is None:
        return {"forge": True, "why": "card not in the printings index", "fallback": True}
    ranked = appraise(pr, oid, pol)
    cur = pol.get("vault", {}).get("currency", "usd")
    crit = criteria_of(pol)
    price_only = all(c["kind"] == "price" for c in crit)                      # a set, a look or a date can decide without any price
    if not ranked or (price_only and all(r["amount"] is None for r in ranked)):
        fb = resolver.resolve_unit(pr, unit, {**pol, "source": "archive"}) if pol.get("sets") else {"forge": True, "why": "no price data", "fallback": True}
        fb["why"] = "no price data; " + fb["why"]
        fb["fallback"] = True
        return fb
    top = ranked[0]
    price = ({"amount": top["amount"], "currency": cur, "finish": top["finish"], "provider": PROVIDER[cur], "via": "scryfall", "as_of": as_of(pr),
              "runners_up": [r["printing"]["id"] for r in ranked[1:3] if r["amount"] is not None]} if top["amount"] is not None else None)
    if normalize(pol.get("priority")):
        why = f"{describe(crit)}: top of {len(ranked)} art variants"
    else:
        why = f"{'cheapest' if pol.get('source') == 'budget' else 'priciest'} of {len(ranked)} art variants"
    return {"printing": top["printing"], "why": why, "fallback": False, "price": price}
