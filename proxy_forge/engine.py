"""
The work, one job at a time (one GPU): importing a deck, describing a person from their photos, writing prompts and drawing art, and re-drawing the cards.

All of the models' work is the studio's (studio.py -> its /v1/ai API). Generating a deck is two phases, so the language model and the picture model take turns on the card: first every
missing prompt is written, then every missing picture is drawn (Anima-Turbo). Art is cached on disk by what was asked for (prompt, seed, size, model, LoRA),
so a re-run only draws what changed; the card is then drawn around the art by the template (render.py), which needs no GPU, so changing the template is instant.
"""
from __future__ import annotations

import hashlib
import json
import logging
import queue
import re
import threading
import time
import uuid
from pathlib import Path

from PIL import Image

from . import backs, config, deck as decklist, export, lora_train, picklist, prompts, references, render, resolver, scans, sideboard, stamps, store, tokens
from .printings import TOKEN_LAYOUTS, Printings
from .scryfall import Scryfall, units as card_units
from .studio import Cancelled, Studio

log = logging.getLogger("engine")
SKIP_SECTIONS = {"maybe"}


class Job:
    def __init__(self, kind: str, deck: str | None, queue: str = "gpu"):
        self.id = uuid.uuid4().hex[:10]
        self.kind, self.deck, self.queue = kind, deck, queue
        self.state = "queued"                           # queued | running | done | error | cancelled
        self.done, self.total, self.msg, self.error = 0, 0, "queued", ""
        self.cancel = False
        self.created = time.time()

    def public(self) -> dict:
        return {"id": self.id, "kind": self.kind, "queue": self.queue, "deck": self.deck, "state": self.state, "done": self.done, "total": self.total, "message": self.msg, "error": self.error}


def art_dir() -> Path:
    return config.folder("art")


def card_dir(did: str) -> Path:
    return store.deck_dir(did) / "cards"


def safe(key: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in key)


def art_path(art: str) -> Path:
    return art_dir() / Path(art).name


def card_png(did: str, key: str) -> Path:
    return card_dir(did) / f"{safe(key)}.png"


def card_thumb(did: str, key: str) -> Path:
    return card_dir(did) / f"{safe(key)}.thumb.jpg"


class Engine:
    def __init__(self, scry: Scryfall | None = None, studio: Studio | None = None, start: bool = True, printings: Printings | None = None, scan_transport=None):
        self.scry = scry or Scryfall()
        self.prt = printings or Printings()
        self.scan_transport = scan_transport
        self.studio = studio or Studio()
        self.jobs: dict[str, Job] = {}
        self._ai_seen: tuple = (None, {})
        self._qs: dict[str, queue.Queue] = {"gpu": queue.Queue(), "net": queue.Queue()}       # "net": Scryfall and image downloads, which never wait behind a LoRA training
        if start:
            for name in self._qs:
                threading.Thread(target=self._worker, args=(name,), daemon=True, name=f"proxy-forge-{name}").start()

    # ------------------------------------------------------------------------------------------------------------------------------------------------- the queue
    def submit(self, kind: str, deck: str | None, fn, queue: str = "gpu") -> Job:
        job = Job(kind, deck, queue)
        self.jobs[job.id] = job
        for old in sorted(self.jobs.values(), key=lambda j: j.created)[:-60]:
            if old.state in ("done", "error", "cancelled"):
                self.jobs.pop(old.id, None)
        self._qs[queue].put((job, fn))
        return job

    def _worker(self, name: str = "gpu") -> None:
        while True:
            job, fn = self._qs[name].get()
            if job.cancel:
                job.state, job.msg = "cancelled", "cancelled"
                continue
            job.state, job.msg = "running", "starting"
            try:
                fn(job)
                job.state, job.msg = ("cancelled", "cancelled") if job.cancel else ("done", job.msg if job.msg not in ("starting", "queued") else "done")
            except Cancelled:
                job.state, job.msg = "cancelled", "cancelled"
            except Exception as e:
                log.exception("job %s failed", job.kind)
                job.state, job.error, job.msg = "error", str(e), str(e)

    # ------------------------------------------------------------------------------------------------------------------------------------------------- importing
    def import_deck(self, did: str, text: str) -> Job:
        return self.submit("import", did, lambda job: self._import(job, did, text))

    def update_deck_list(self, did: str, text: str, include_sideboard: bool | None = None, name: str | None = None) -> Job:
        """The deck's list changed (cards added, removed or recounted): read it again into this same deck, keeping the art of every card that is still in it (see `_import`)."""
        return self.submit("import", did, lambda job: self._import(job, did, text, merge=True, include_sideboard=include_sideboard, name=name))

    # what a card keeps when the list is read again: the drawn picture and what made it, and (for a card hung by hand) the printing it hangs on. A card taken out of the list is put on a shelf
    # (`deck["shelf"]`) with the same, so putting it back brings its art back.
    KEEP_ART = ("art", "art_shape", "prompt", "scene", "seed", "subjects", "status", "error", "desc_box", "desc_stamp", "crop", "art_size", "shots", "prompts", "prompt_distance", "art_override", "override_applied", "override_text", "subjects_manual", "token_edit", "token_base")
    KEEP_HUNG = ("locked", "art_source", "printing", "price", "note")

    @staticmethod
    def _art_key(key: str, art: str, mark: str = "") -> str:
        """The key of a card read from a line with `| art:` words and/or a `| stamp:`: the card's own key plus a short hash of them, so the same card with other words or another stamp is another unit
        (and keeps its face number last)."""
        stamp = hashlib.sha1((" ".join(art.lower().split()) + "|" + mark.strip().lower()).encode("utf8")).hexdigest()[:6]
        base, dash, face = key.rpartition("-")
        return f"{base}~{stamp}-{face}" if dash else f"{key}~{stamp}"

    @staticmethod
    def link_people(u: dict, profile: dict | None) -> bool:
        """Tick, in "Who is in this picture", the people a card's `| art:` words name (`robin_bear` is Robin): their LoRA and trigger word then go into the drawing. Untouched once the owner has ticked by hand."""
        words = (u.get("art_override") or "").strip()
        if not words or u.get("subjects_manual") or not profile:
            return False
        ids = [s["id"] for s in profile.get("subjects") or [] if (s.get("name") or "").strip() and re.search(r"(?<![A-Za-z0-9])" + re.escape(s["name"].strip()) + r"(?![A-Za-z0-9])", words, re.I)]
        if ids == (u.get("subjects") or []):
            return False
        u["subjects"] = ids
        return True

    @classmethod
    def _kept(cls, o: dict) -> dict:
        out = {f: o[f] for f in cls.KEEP_ART if f in o}
        if o.get("locked"):
            out.update({f: o[f] for f in cls.KEEP_HUNG if f in o})
        return out

    def _import(self, job: Job, did: str, text: str, merge: bool = False, include_sideboard: bool | None = None, name: str | None = None) -> None:
        deck = store.get_deck(did)
        if merge:
            self.sync_list(did)                                                   # so the list the owner edited (the one on screen) is the one the picks were written into
            deck = store.get_deck(did)
            if include_sideboard is not None:
                deck["include_sideboard"] = bool(include_sideboard)
        entries = [e for e in decklist.parse(text) if e.section not in SKIP_SECTIONS and (deck["include_sideboard"] or e.section != "sideboard")]
        if not entries:
            raise RuntimeError("no card lines found in the deck list")
        job.total = len(entries)
        try:
            job.msg = "checking the Scryfall card data"
            self.scry.refresh_bulk(progress=lambda m: setattr(job, "msg", m))
        except Exception as e:
            log.warning("bulk data unavailable (%s); looking cards up one by one", e)
        units: dict[str, dict] = {}
        order: list[str] = []
        out_entries, missing = [], []
        for i, e in enumerate(entries):
            if job.cancel:
                raise Cancelled()
            job.done, job.msg = i, f"looking up {e.name}"
            want = tokens.parse_spec(e.token) if e.token else None                       # `| token: 1/1 green and white`: which token of that name the line means
            is_tok = e.section == "tokens" or want is not None
            card = self._token_card(deck, e, want) if is_tok else self.scry.lookup(e.name)
            if card is None and not is_tok:                                              # not a card: maybe a token listed without a Tokens heading
                card = self._token_card(deck, e)
                is_tok = card is not None
            elif card is not None and not is_tok and card.get("layout") in TOKEN_LAYOUTS:
                # Scryfall's name lookup answered with a token (a fuzzy "Treasure" lands on "Vampire // Treasure", by a face name): the line names a token, so it is looked up as one, by its
                # whole name: "Treasure" is a Treasure token, "Vampire // Treasure" the double-faced one.
                card, is_tok = self._token_card(deck, e) or card, True
            if card is None:
                missing.append(e.name)
                out_entries.append({"qty": e.qty, "name": e.name, "section": e.section, "found": False, "keys": []})
                continue
            keys = []
            for u in card_units(card):
                if e.art or e.stamp:                                                 # the same card with other `| art:` words or another `| stamp:` is another card: six Forests, six pictures
                    u = {**u, "key": self._art_key(u["key"], e.art, e.stamp)}
                k = u["key"]
                keys.append(k)
                sb = e.qty if e.section == "sideboard" else 0                          # how many of this line's copies are the sideboard's
                pin = {"set": e.set, "number": e.number, "qty": e.qty, "sb": sb} if e.set else None
                if k in units:
                    units[k]["copies"] += e.qty
                    units[k]["sb"] += sb
                    if pin:
                        same = next((x for x in units[k]["pins"] if (x["set"], x["number"]) == (pin["set"], pin["number"])), None)
                        if same:
                            same["qty"] += pin["qty"]
                            same["sb"] = same.get("sb", 0) + sb
                        else:
                            units[k]["pins"].append(pin)
                        units[k]["pin"] = units[k]["pin"] or {"set": pin["set"], "number": pin["number"]}
                    continue
                seed = int(hashlib.sha1((did + k).encode()).hexdigest()[:8], 16)
                if is_tok:
                    u = {**u, "token_spec": tokens.spec_of(u), **({"token_note": "did not understand: " + ", ".join(want["unknown"])} if want and want["unknown"] else {})}
                units[k] = {**u, "is_token": is_tok, "copies": e.qty, "sb": sb, "prompt": "", "art_override": e.art, "stamp": e.stamp, "seed": seed, "subjects": [], "art": "", "art_shape": "", "status": "new", "error": "", "pin": ({"set": e.set, "number": e.number} if e.set else None), "pins": [pin] if pin else []}
                order.append(k)
            out_entries.append({"qty": e.qty, "name": card.get("name", e.name), "section": e.section, "found": True, "keys": keys})

        order = [k for k in order if not units[k]["is_token"]] + [k for k in order if units[k]["is_token"]]      # tokens print last, together, wherever the list put them: the two-sided ones then fill as few pages as possible
        extra: dict = {}
        prof = store.get_profile(deck["profile"]) if deck.get("profile") else None
        for u in units.values():                                                       # the people a card's `| art:` words name are ticked in its "Who is in this picture"
            self.link_people(u, prof)
        if merge:
            old, shelf = deck.get("units") or {}, dict(deck.get("shelf") or {})
            for k, u in units.items():
                o = old.get(k) or shelf.pop(k, None)
                if o and not o.get("split"):                                       # a card split over printings is re-split from the list's own lines; every other card keeps its art
                    words = u.get("art_override") or ""                              # what the list says now (the list is the owner's word, not what was kept)
                    kept = self._kept(o)
                    kept.pop("token_base", None)                                        # the card's own details come fresh from the list; the owner's edits go back over them
                    u.update(kept)
                    if u.get("token_edit") and u.get("is_token"):
                        tokens.apply_edit(u)
                        u["token_spec"] = tokens.spec_of(u)
                    u["art_override"] = words
                    if (o.get("art_override") or "") != words:                      # the card's `| art:` words were added, changed or taken away: the kept prompt was written for the old ones
                        for f in ("prompt", "scene", "prompts", "prompt_distance", "override_applied"):
                            u.pop(f, None)
                        u["prompt"] = ""
            for k, o in old.items():
                if k not in units and not o.get("split") and not o.get("split_of") and (o.get("art") or o.get("locked") or o.get("prompt")):
                    shelf[k] = self._kept(o)
            for u in units.values():
                self.link_people(u, prof)
            extra = {"shelf": shelf, "include_sideboard": bool(deck["include_sideboard"]), "text": text}
            if deck.get("text_original") and deck.get("text"):
                extra["text_original"] = picklist.unpick(deck["text_original"], deck["text"], deck.get("text_origin") or [], text)
            else:
                extra["text_original"] = text
            if name:
                extra["name"] = name

        def apply(d):
            d.update(entries=out_entries, missing=missing, units=units, order=order, status="ready", **extra)
        store.update_deck(did, apply)
        if merge:
            self.sync_list(did)                                                   # a pick whose line the owner edited away is written back
        job.done = job.total
        job.msg = f"{len(units)} cards" + (f", {len(missing)} not found" if missing else "")
        if resolver.policy_of(store.get_deck(did))["source"] != "forge":
            self.apply_policy(did)                                              # the official art is fetched on the network worker, not behind a drawing

    def _token_card(self, deck: dict, e, spec: dict | None = None) -> dict | None:
        """The token a deck-list line means (None when the printings index has no token of that name). Builds the index if it is not there yet. With `| token:` words (`spec`, see tokens.py) it is the
        Scryfall token of that name that has all of them; when there is none, a token made from the words (the commonest token of the name, if any, supplies what they leave out)."""
        indexed = True
        try:
            self.ensure_index()
        except Exception as ex:
            log.warning("printings index unavailable for tokens: %s", ex)
            indexed = False
            if spec is None:
                return None
        chain = (deck.get("art_policy") or {}).get("sets") or []
        if spec is None:
            return self.prt.token_card(e.name, e.set, e.number, chain)
        card = self.prt.token_card(e.name, e.set, e.number, chain, tokens.matcher(spec)) if indexed and not spec["custom"] else None
        if card is None:
            card = tokens.custom_card(e.name, spec, self.prt.token_card(e.name, e.set, e.number, chain) if indexed else None)
        return card

    # ------------------------------------------------------------------------------------------------------------------------------------------------ references
    def describe_subject(self, pid: str, sid: str) -> Job:
        return self.submit("describe", None, lambda job: self._describe(job, pid, sid))

    def _describe(self, job: Job, pid: str, sid: str) -> None:
        p = store.get_profile(pid)
        s = store.get_subject(p, sid) if p else None
        if s is None or not s["photos"]:
            raise RuntimeError("add at least one photo first")
        job.total, job.msg = 1, f"looking at {len(s['photos'])} photo(s)"
        d = references.describe([store.photo_dir(pid, sid) / n for n in s["photos"]], self.studio)
        store.update_subject(pid, sid, {**d, "described": True})
        job.done, job.msg = 1, "described"

    # ------------------------------------------------------------------------------------------------------------------------------------------------- person LoRAs
    def train_subject(self, pid: str, sid: str, steps: int | None = None) -> Job:
        return self.submit("train", None, lambda job: self._train(job, pid, sid, steps))

    def _train(self, job: Job, pid: str, sid: str, steps: int | None) -> None:
        p = store.get_profile(pid)
        s = store.get_subject(p, sid) if p else None
        if s is None:
            raise RuntimeError("no such person")
        photos = [store.photo_dir(pid, sid) / n for n in s["photos"]]
        record = lora_train.train(job, self.studio, s, photos, steps or lora_train.TARGET_STEPS)
        store.update_subject(pid, sid, {"lora": record})
        job.done, job.total, job.msg = 1, 1, f"trained: {record['images']} photos, {record['epochs']} epochs, {len(record['checkpoints'])} checkpoints"

    TEST_STRENGTHS = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)                                   # a person's LoRA is a steep dial (a small one: most of it happens below 0.6): the strength comparison lays them side by side

    def lora_test_params(self, p: dict, s: dict, file: str, strength: float) -> dict:
        """The drawing a LoRA test is: one fixed prompt and seed, the person's `file` at `strength`, the style LoRA and cartoon pass as the profile has them, so a test shows what a card would get."""
        lo = s["lora"]
        prompt = f"{config.QUALITY}, safe, {s.get('count_tag', '1other')}, {lo['trigger']}, illustration, upper body, looking at viewer, smile, fantasy adventurer, forest background"
        extra = {}
        if p.get("cartoon_pass", True):
            tags = p.get("cartoon_tags") or config.CARTOON_TAGS
            extra = {"restyle_positive": prompts.with_tags(prompt.replace(f"{lo['trigger']}, ", ""), tags), "restyle_denoise": float(p.get("cartoon_strength", config.CARTOON_STRENGTH))}
            prompt = prompts.with_tags(prompt, tags)
        pic = self.studio.info()["picture"]
        return {"positive": prompt, "negative": config.NEGATIVE, "width": 832, "height": 1216, "seed": 20240601, "steps": pic["steps"], "cfg": pic["cfg"],
                "lora": p.get("lora") or "", "lora_strength": float(p.get("lora_strength", 0.8)), "extra_loras": [[file, float(strength)]], **extra}

    def preview_lora(self, pid: str, sid: str, strengths: bool = False) -> Job:
        """One picture per saved checkpoint, same prompt and seed, so the best epoch can be chosen by eye; with `strengths`, one per strength of the chosen checkpoint, to see where the dial bites."""
        def run(job: Job):
            p = store.get_profile(pid)
            s = store.get_subject(p, sid) if p else None
            if s is None or not s.get("lora"):
                raise RuntimeError("train this person's LoRA first")
            why = self.studio.reachable()
            if why:
                raise RuntimeError(why)
            lo = s["lora"]
            out = store.preview_dir(pid, sid)
            out.mkdir(parents=True, exist_ok=True)
            tests = [(f"strength_{Path(lo['file']).stem}_{st:g}", lo["file"], st, f"drawing a test at strength {st:g}") for st in self.TEST_STRENGTHS] if strengths else                     [(Path(f).stem, f, float(lo.get("strength", 0.8)), f"drawing a test with {f}") for f in lo["checkpoints"]]
            job.total = len(tests)
            for n, (name, f, st, msg) in enumerate(tests):
                if job.cancel:
                    raise Cancelled()
                job.done, job.msg = n, msg
                img = self.studio.draw(self.lora_test_params(p, s, f, st), cancelled=lambda: job.cancel)
                img.thumbnail((520, 760))
                img.convert("RGB").save(out / (name + ".jpg"), quality=88)
            job.done, job.msg = job.total, "tests drawn"
        return self.submit("lora-preview", None, run)

    # ------------------------------------------------------------------------------------------------------------------------------------------------ generating
    def generate(self, did: str, keys: list[str] | None = None, rewrite_prompts: bool = False, force: bool = False) -> Job:
        return self.submit("generate", did, lambda job: self._generate(job, did, keys, rewrite_prompts, force))

    def _generate(self, job: Job, did: str, keys, rewrite: bool, force: bool) -> None:
        deck = store.get_deck(did)
        profile = store.get_profile(deck["profile"]) if deck.get("profile") else None
        profile = profile or {"direction": "", "subjects": [], "lora": "", "lora_strength": 0.8}
        if profile["subjects"] and any((u.get("art_override") or "").strip() for u in deck["units"].values()):          # people named in a card's `| art:` words are ticked for it
            def link(d):
                for u in d["units"].values():
                    self.link_people(u, profile)
            store.update_deck(did, link)
            deck = store.get_deck(did)
        canvas = config.CANVASES.get(profile.get("canvas") or config.DEFAULT_CANVAS, config.ROOMY)

        def shape_of(u: dict) -> tuple[str, int, int]:                                  # a card with no rules text has a taller picture window
            sh = render.art_shape(self.tpl_for(deck, u), self.card_unit(deck, u))
            return (sh, *canvas[sh])
        targets = [k for k in deck["order"] if (keys is None or k in keys) and deck["units"][k].get("art_source", "forge") == "forge"]
        if not targets:
            raise RuntimeError("nothing to draw: every card uses official art (switch a card to AI art in its Loupe, or change the deck's source)")

        # phase 1: the prompts (the style LoRA's own words go in with the style direction and the people: one prompt for all three)
        try:
            lora = self.studio.lora_card(profile.get("lora") or "")
        except Exception as e:
            log.warning("style LoRA card unavailable: %s", e)
            lora = None
        own = [k for k in targets if (deck["units"][k].get("art_override") or "").strip()]      # cards whose deck-list line says `| art: ...`: no scene is written for them
        for k in own:
            self.keep_override(did, k, deck["units"][k]["art_override"].strip(), lora, rewrite, prompts.distance_of(self.shots_of(deck["units"][k], profile)),
                               [s for s in profile["subjects"] if s["id"] in deck["units"][k].get("subjects", [])])
        need = [k for k in self.prompts_to_write(did, deck, profile, targets, rewrite) if k not in own]
        job.total = len(need) + len(targets)
        wants = {k: prompts.distance_of(self.shots_of(deck["units"][k], profile)) for k in targets}
        for n, k in enumerate(need):
            if job.cancel:
                raise Cancelled()
            u = deck["units"][k]
            subs = [s for s in profile["subjects"] if s["id"] in u.get("subjects", [])]
            job.done, job.msg = n, f"writing the prompt for {u['name']}"
            dist = wants[k]
            has = bool(u.get("prompt")) and not rewrite                                  # a prompt that is there is reframed (what it shows is kept), not written afresh from the card
            source = (u.get("prompts") or {}).get("0") or u.get("prompt")
            scene = (prompts.reframe(source, self.studio, dist, name=u["name"]) if has else None) or prompts.write_scene(u, self.studio, direction=profile.get("direction", ""), subjects=subs, lora=lora, distance=dist)
            text = prompts.compose(scene, subjects=subs, direction=profile.get("direction", ""), shape=shape_of(u)[0], lora=lora, distance=dist)
            self.keep_prompt(did, k, text, scene, dist, fresh=rewrite)
        if need:
            self.studio.release()                                                          # the language model holds ~11 GB of commit memory that ComfyUI needs for the pictures

        # phase 2: the pictures (the studio frees the language model itself when the card is short of memory)
        why = self.studio.reachable()
        if why:
            raise RuntimeError(why)
        deck = store.get_deck(did)
        failed = 0
        for n, k in enumerate(targets):
            if job.cancel:
                raise Cancelled()
            u = deck["units"][k]
            job.done, job.msg = len(need) + n, f"drawing {u['name']} ({n + 1}/{len(targets)})"
            try:
                subs = [s for s in profile["subjects"] if s["id"] in u.get("subjects", [])]
                shape, width, height = shape_of(u)
                art = self._draw(job, u, profile, width, height, force, subs)
                def drawn(d, k=k, art=art, shape=shape, size=[width, height]):
                    d["units"][k].update(art=art, art_shape=shape, art_size=size, status="drawn", error="")
                    d["units"][k].pop("crop", None)                                      # a new picture is framed afresh
                store.update_deck(did, drawn)
            except Cancelled:
                raise
            except Exception as e:
                failed += 1
                log.warning("drawing %s failed: %s", u["name"], e)
                store.update_deck(did, lambda d, k=k, e=e: d["units"][k].update(status="error", error=str(e)[:300]))
            self.render_unit(did, k)
        job.done = job.total
        job.msg = f"drew {len(targets) - failed} of {len(targets)}" + (f" ({failed} failed)" if failed else "")
        if failed == len(targets):
            raise RuntimeError(job.msg + ": " + (store.get_deck(did)["units"][targets[0]].get("error") or "see the log"))

    def prompts_to_write(self, did: str, deck: dict, profile: dict, targets: list[str], rewrite: bool) -> list[str]:
        """The cards whose prompt must be written now: those with none, all of them when asked, and those whose camera distance (the zoom shots of the card or its style) is not the one their
        prompt was written for, unless that distance was written before: a card's prompts are kept per distance, so going back to one brings back that prompt (hand edits too) and costs nothing."""
        need = []
        for k in targets:
            u = deck["units"][k]
            want, have = prompts.distance_of(self.shots_of(u, profile)), int(u.get("prompt_distance") or 0)
            if rewrite or not u.get("prompt"):
                need.append(k)
            elif want != have:
                saved = dict(u.get("prompts") or {})
                saved[str(have)] = u["prompt"]                                                       # what is in the box now, edits included
                if saved.get(str(want)):
                    store.update_deck(did, lambda d, k=k, saved=saved, want=want: d["units"][k].update(prompts=saved, prompt=saved[str(want)], prompt_distance=want))
                else:
                    need.append(k)
        return need

    def keep_override(self, did: str, k: str, words: str, lora: dict | None, rewrite: bool, dist: int, subjects: list[dict] | None = None) -> None:
        """The prompt of a card with `| art: words` in its list line (`prompts.compose_override`). Written when the card has none, when the words changed since it was written, and when prompts
        are rewritten on request; otherwise the prompt is left alone, so a hand edit of it in the Loupe holds."""
        u = store.get_deck(did)["units"][k]
        mark = words + "\x01" + "|".join(sorted(f"{s['id']}:{s.get('count_tag', '')}" for s in subjects or []))          # the words and who is ticked: either changing is a new prompt
        if u.get("prompt") and not rewrite and (u.get("override_applied") == mark or (u.get("override_text") and u["prompt"] != u["override_text"])):      # unchanged, or edited by hand
            return
        text = prompts.compose_override(words, lora=lora, subjects=subjects)
        def put(d):
            x = d["units"][k]
            x.update(prompt=text, override_text=text, scene={"scene": words, "tags": [], "override": True}, prompts={str(dist): text}, prompt_distance=dist, override_applied=mark,
                     status="prompted" if not x["art"] else x["status"])
        store.update_deck(did, put)

    def keep_prompt(self, did: str, k: str, text: str, scene: dict, dist: int, fresh: bool = False) -> None:
        """A newly written prompt becomes the card's, remembered for its camera distance next to the ones written for other distances."""
        def put(d):
            u = d["units"][k]
            saved = {} if fresh else dict(u.get("prompts") or {})
            if not fresh and u.get("prompt"):
                saved[str(int(u.get("prompt_distance") or 0))] = u["prompt"]
            saved[str(dist)] = text
            u.update(prompt=text, scene=scene, prompts=saved, prompt_distance=dist, status="prompted" if not u["art"] else u["status"])
        store.update_deck(did, put)

    def graph_params(self, unit: dict, profile: dict, width: int, height: int, subjects: list[dict] | None = None) -> dict:
        subjects = subjects or []
        extra = [[s["lora"]["file"], float(s["lora"].get("strength", 0.8))] for s in subjects if s.get("lora") and s["lora"].get("file")]       # the people's own LoRAs, stacked on the style LoRA
        base = unit["prompt"] if unit.get("art_override") else prompts.with_shots(unit["prompt"], self.shots_of(unit, profile))      # the camera tags the style (or this card) asks for; a card with the owner's own `| art:` words is taken as written
        positive = prompts.with_triggers(base, subjects)
        pic = self.studio.info()["picture"]                                          # the studio's picture model sets the model, steps and CFG; they are part of what the art is cached by
        params = {"positive": positive, "negative": config.NEGATIVE, "width": width, "height": height, "seed": int(unit["seed"]), "steps": pic["steps"],
                  "cfg": pic["cfg"], "unet": pic["unet"], "lora": profile.get("lora") or "", "lora_strength": float(profile.get("lora_strength", 0.8)), "extra_loras": extra}
        if extra and profile.get("cartoon_pass", True):                           # a person's LoRA was trained on photos: keep the picture a cartoon (words, then a second pass without it)
            tags = profile.get("cartoon_tags") or config.CARTOON_TAGS
            params["positive"] = prompts.with_tags(positive, tags)
            params["restyle_positive"] = prompts.with_tags(base, tags)
            params["restyle_denoise"] = float(profile.get("cartoon_strength", config.CARTOON_STRENGTH))
        return params

    @staticmethod
    def shots_of(unit: dict, profile: dict) -> list[str]:
        """The shot tags (zoom, camera angle ...) in force for a card: its own choice, else the style's."""
        own = unit.get("shots")
        return prompts.clean_shots(own if own is not None else (profile or {}).get("shots"))

    @staticmethod
    def art_name(params: dict) -> str:
        """The file a drawing is kept in: named by everything it was asked for (prompt, seed, size, model, every LoRA and its strength, the cartoon pass), so a changed setting is a new picture."""
        return hashlib.sha1(json.dumps(params, sort_keys=True).encode()).hexdigest()[:20] + ".png"

    def draw_summary(self, profile: dict, subjects: list[dict]) -> str:
        """In words, what a (re)draw of a card with these people would use: the people's LoRA and checkpoint, the style LoRA, the cartoon pass."""
        people = [f"{s['name']}: {s['lora']['file'].rsplit('.', 1)[0]} at {float(s['lora'].get('strength', 0.8)):g}" if s.get("lora") and s["lora"].get("file") else f"{s['name']}: no LoRA (words only)" for s in subjects]
        style = f"{profile['lora'].rsplit('.', 1)[0]} at {float(profile.get('lora_strength', 0.8)):g}" if profile.get("lora") else "none"
        cartoon = f"on, second pass at {float(profile.get('cartoon_strength', config.CARTOON_STRENGTH)):g}" if profile.get("cartoon_pass", True) and any(s.get("lora") and s["lora"].get("file") for s in subjects) else "off"
        return " · ".join([("People: " + "; ".join(people)) if people else "People: nobody is assigned to this card (no person LoRA)", "Style LoRA: " + style, "Cartoon pass: " + cartoon])

    def ai_status(self, deck: dict) -> dict:
        """For each AI-art card that has a picture: what a redraw would use, and whether the picture was drawn with other settings than those now (a LoRA, checkpoint, strength, cartoon pass or prompt
        changed since). {} when the studio cannot be asked."""
        profile = (store.get_profile(deck["profile"]) if deck.get("profile") else None) or {"direction": "", "subjects": [], "lora": "", "lora_strength": 0.8}
        sig = (deck["id"], json.dumps(profile, sort_keys=True), json.dumps([(k, u.get("art"), u.get("prompt"), u.get("seed"), u.get("subjects"), u.get("shots")) for k, u in deck["units"].items()]), int(time.time() // 10))
        if self._ai_seen[0] == sig:
            return self._ai_seen[1]                                               # the page asks on every progress tick
        out = {}
        try:
            for k in deck["order"]:
                u = deck["units"][k]
                if u.get("art_source", "forge") != "forge" or not u.get("art") or not u.get("prompt"):
                    continue
                subs = [s for s in profile["subjects"] if s["id"] in u.get("subjects", [])]
                w, h = u.get("art_size") or config.SIZES[u.get("art_shape") or render.art_shape(self.tpl_for(deck, u), self.card_unit(deck, u))]      # the size it was drawn at
                out[k] = {"stale": self.art_name(self.graph_params(u, profile, w, h, subs)) != u["art"], "uses": self.draw_summary(profile, subs)}
        except Exception as e:
            log.warning("cannot tell which pictures are out of date: %s", e)
            return {}
        self._ai_seen = (sig, out)
        return out

    def _draw(self, job: Job, unit: dict, profile: dict, width: int, height: int, force: bool, subjects: list[dict] | None = None) -> str:
        params = self.graph_params(unit, profile, width, height, subjects)
        name = self.art_name(params)
        path = art_dir() / name
        if force or not path.exists():
            img = self.studio.draw(params, cancelled=lambda: job.cancel)
            tmp = path.with_suffix(".part")
            img.save(tmp, "PNG")
            tmp.replace(path)
        return name

    # ------------------------------------------------------------------------------------------------------------------------------------------- official art (Archive)
    def ensure_index(self, progress=lambda m: None, max_age: float | None = None) -> None:
        """Build the printings index when there is none (or, for prices, when it is over a day old)."""
        if not self.prt.ready() or (max_age is not None and self.prt.stale(max_age)):
            self.prt.build(progress)

    def apply_policy(self, did: str, policy: dict | None = None) -> Job:
        """Save the art policy (when given) and resolve every card to a printing, fetch the scans and redraw the cards. Runs on the network worker."""
        return self.submit("art", did, lambda job: self._apply(job, did, policy), queue="net")

    def _apply(self, job: Job, did: str, policy: dict | None) -> None:
        if policy is not None:
            store.update_deck(did, lambda d: d.update(art_policy=policy))
        pol = resolver.policy_of(store.get_deck(did))
        if pol["source"] != "forge":
            job.msg = "checking the printings index"
            self.ensure_index(lambda m: setattr(job, "msg", m), 86400 if pol["source"] in ("vault", "budget") else None)
        changes = resolve_deck(self.prt, store.get_deck(did), pol) if pol["source"] == "forge" or self.prt.ready() else None
        store.update_deck(did, lambda d: d.update(units=changes["units"], order=changes["order"]))
        deck = store.get_deck(did)
        want = []
        for k in deck["order"]:
            u = deck["units"][k]
            if u.get("art_source", "forge") != "forge" and u.get("printing"):
                full = self._printing_row(u["printing"]["id"])
                want.append((full, int(u.get("face", 0)), "png"))
                if pol["print"] == "template":
                    want.append((full, int(u.get("face", 0)), "art_crop"))
        want = list({(w[0]["id"], w[1], w[2]): w for w in want}.values())
        job.total, job.done = len(want) + len(deck["order"]), 0
        job.msg = f"fetching {len(want)} card images"
        errors = scans.fetch_many(want, lambda d, t: setattr(job, "done", d), transport=self.scan_transport)
        for n, k in enumerate(deck["order"]):
            if job.cancel:
                raise Cancelled()
            job.done, job.msg = len(want) + n, f"drawing {deck['units'][k]['name']}"
            self.render_unit(did, k)
        n_fb = sum(1 for k in deck["order"] if (deck["units"][k].get("printing") or {}).get("fallback"))
        job.done = job.total
        job.msg = f"{len(deck['order'])} cards" + (f", {n_fb} not in the chosen sets" if n_fb else "") + (f", {len(errors)} images failed" if errors else "")
        if errors:
            log.warning("scan errors: %s", errors[:5])

    def _printing_row(self, pid: str) -> dict:
        with self.prt._db() as db:
            row = db.execute("select * from printings where id=?", (pid,)).fetchone()
        if row is None:
            raise RuntimeError("no such printing")
        return dict(row)

    def _hang(self, job: Job, did: str, key: str, printing_id: str, why: str = "chosen by hand", price: dict | None = None, sync: bool = True) -> None:
        """Hang one card on a printing and lock it (a later re-resolve of the deck leaves it alone). Fetches the scan and redraws the card."""
        deck = store.get_deck(did)
        u = deck["units"][key]
        p = self._printing_row(printing_id)
        pb = {**resolver.brief(p), "why": why, "fallback": False}
        job.msg = "fetching the image"
        scans.fetch(p, int(u.get("face", 0)), "png", self.scan_transport)
        if resolver.policy_of(deck)["print"] == "template":
            scans.fetch(p, int(u.get("face", 0)), "art_crop", self.scan_transport)
        if u.get("is_token") and p["oracle_id"] != u.get("oracle_id"):               # a different token of the same name: the card's own text follows it (and edits made to the old one end)
            store.update_deck(did, lambda d: [d["units"][key].pop(f, None) for f in ("token_edit", "token_base")])
            fresh = card_units(json.loads(p["json"]))
            side = fresh[min(int(u.get("face", 0)), len(fresh) - 1)]
            keep = {k: u[k] for k in ("key", "copies", "prompt", "seed", "subjects", "art", "art_shape", "status", "error", "pin", "pins", "is_token", "locked") if k in u}
            store.update_deck(did, lambda d: d["units"][key].update({**side, **keep}))
        src = u.get("art_source", "forge")
        src = src if src != "forge" else (resolver.policy_of(deck)["source"] if resolver.policy_of(deck)["source"] != "forge" else "archive")
        store.update_deck(did, lambda d: d["units"][key].update(art_source=src, printing=pb, locked=True, note="", price=price))
        self.render_unit(did, key)
        if sync:
            self.sync_list(did)

    def sync_list(self, did: str) -> dict:
        """Write the art chosen by hand into the deck's list (picklist.py), so importing the list again honors it. Rebuilt from the list as first pasted, which is kept as `text_original`.
        Never raises: a list that cannot be rewritten must not stop a card being hung. Returns {"lines": lines that differ from the first list, "cards": cards with a pick, "text": the list, "note": ...}."""
        try:
            deck = store.get_deck(did)
            base = deck.get("text_original") or deck.get("text") or ""
            if not base.strip():
                return {"lines": 0, "cards": 0, "text": "", "note": "this deck was made before its list was kept, so there is no list to write into"}
            gs, ambiguous = picklist.groups(deck)
            text, changed, origin = picklist.apply_origin(base, gs)
            if text != deck.get("text") or "text_original" not in deck or deck.get("text_origin") != origin:
                store.update_deck(did, lambda d: d.update(text=text, text_original=base, text_origin=origin))
            return {"lines": changed, "cards": len(gs), "text": text, "note": f"{ambiguous} name(s) belong to two different cards and were left alone" if ambiguous else ""}
        except Exception:
            log.exception("could not write the chosen art into the deck list")
            return {"lines": 0, "cards": 0, "text": "", "note": "could not rewrite the list (see the log)"}

    def set_printing(self, did: str, key: str, printing_id: str | None) -> Job:
        """Hang one card on a printing chosen by hand (or on AI art when `printing_id` is None). Re-resolving the deck leaves it alone."""
        def run(job: Job):
            if printing_id is None:
                store.update_deck(did, lambda d: d["units"][key].update(art_source="forge", printing=None, locked=True, note="AI art, chosen by hand"))
                self.render_unit(did, key)
                self.sync_list(did)                                                   # the card's line goes back to what the list first said
            else:
                self._hang(job, did, key, printing_id)
            job.done = job.total = 1
            job.msg = "hung"
        return self.submit("pin", did, run, queue="net")

    def force_art(self, did: str, changes: list[dict]) -> Job:
        """Hang every card of a force plan (force.plan's `changes`: key, to, why, price) on its new printing, one by one."""
        from . import vault

        def run(job: Job):
            job.total, job.done = len(changes), 0
            for c in changes:
                if job.cancel:
                    raise Cancelled()
                job.msg = f"hanging {c['name']}"
                to = c["to"]
                price = ({"amount": to["amount"], "currency": to["currency"], "finish": to["finish"], "provider": vault.PROVIDER.get(to["currency"], ""), "via": "scryfall",
                          "as_of": vault.as_of(self.prt)} if to.get("amount") is not None else None)
                self._hang(job, did, c["key"], to["id"], f"forced: {c['why']}", price, sync=False)
                job.done += 1
            self.sync_list(did)
            job.msg = f"{len(changes)} cards given new art"
        return self.submit("pin", did, run, queue="net")

    # ------------------------------------------------------------------------------------------------------------------------------------------------------------ backs
    def back_cfg(self, deck: dict, raw: bool = False) -> dict:
        """The deck's back settings. `split` ("I hate double-sided cards") ends `dfc`: every face is a card of its own, so a double-faced card's other face is never put on its back (the stored `dfc`
        is kept for when `split` is switched off again)."""
        cfg = {"mode": "none", "funny": "swirl", "dfc": True, "split": False, "prompt": "", "seed": 1, "art": "", **(deck.get("back") or {})}
        return {**cfg, "dfc": False} if cfg["split"] and not raw else cfg

    def back_path(self, did: str) -> Path:
        return store.deck_dir(did) / "back.png"

    def render_back(self, did: str) -> Path | None:
        """Draw the deck's back (750x1050) from its settings and keep it as `back.png`; None when the deck has no back."""
        cfg = self.back_cfg(store.get_deck(did))
        out = self.back_path(did)
        mode = cfg["mode"]
        if mode == "none":
            out.unlink(missing_ok=True)
            return None
        if mode == "mtg":
            im = backs.official(self.scan_transport)
        elif mode == "funny":
            im = backs.funny(cfg["funny"])
        elif mode == "custom":
            f = store.deck_dir(did) / "back-custom.png"
            if not f.exists():
                raise RuntimeError("upload a picture for the back first")
            with Image.open(f) as src:
                im = backs.cover(src)
        elif mode == "ai":
            if not cfg["art"] or not art_path(cfg["art"]).exists():
                raise RuntimeError("draw the AI back first")
            with Image.open(art_path(cfg["art"])) as src:
                im = backs.ai_frame(src.convert("RGB"))
        else:
            raise RuntimeError(f"unknown back {mode!r}")
        out.parent.mkdir(parents=True, exist_ok=True)
        im.save(out, "PNG")
        return out

    def set_back(self, did: str, cfg: dict) -> Job:
        def run(job: Job):
            store.update_deck(did, lambda d: d.update(back={**self.back_cfg(d, raw=True), **cfg}))
            job.msg = "preparing the back"
            self.render_back(did)
            job.done = job.total = 1
            job.msg = "back ready"
        return self.submit("back", did, run, queue="net")

    def draw_back(self, did: str, prompt: str | None = None) -> Job:
        """Draw the AI back with the studio (same style and LoRA as the deck), then frame it."""
        def run(job: Job):
            deck = store.get_deck(did)
            cfg = self.back_cfg(deck)
            profile = store.get_profile(deck["profile"]) if deck.get("profile") else None
            profile = profile or {"direction": "", "subjects": [], "lora": "", "lora_strength": 0.8}
            scene = (prompt if prompt is not None else cfg["prompt"]).strip() or "ornate trading card back design, symmetrical, intricate decorative border, a glowing emblem in the centre, no text"
            text = prompts.compose({"scene": scene, "tags": ["no humans", "symmetry", "ornate border", "card back", "decorative", "centered composition", "intricate pattern"]},
                                   subjects=[], direction=profile.get("direction", ""), shape="portrait", no_humans=True)
            job.total, job.msg = 1, "drawing the back"
            why = self.studio.reachable()
            if why:
                raise RuntimeError(why)
            width, height = config.SIZES["portrait"]
            art = self._draw(job, {"prompt": text, "seed": int(cfg["seed"])}, profile, width, height, True, [])
            store.update_deck(did, lambda d: d.update(back={**self.back_cfg(d, raw=True), "mode": "ai", "art": art, "prompt": scene}))
            self.render_back(did)
            job.done, job.msg = 1, "back drawn"
        return self.submit("back-draw", did, run)

    def print_pairs(self, did: str, copies: bool = True, skip_basics: bool = False, duplex: bool = False) -> list[tuple[Path, Path | None]]:
        """(front, back) for each card in print order. A double-faced card's other face is its back when the deck's `dfc` setting is on (its second face is then not a card of its own);
        every other card gets the deck's back, if it has one."""
        deck = store.get_deck(did)
        cfg = self.back_cfg(deck)
        shared = self.render_back(did) if duplex and cfg["mode"] != "none" else None
        sleeves: dict[str, tuple[str, int]] = {}                                    # sideboard cards printed back to back: front -> (back, how many sleeves)
        if duplex:
            for f, b, n in sideboard.live_pairs(deck, copies, cfg["dfc"]):
                if not (skip_basics and (export.is_basic_land(deck["units"][f]["name"]) or export.is_basic_land(deck["units"][b]["name"]))):
                    sleeves[f] = (b, n)
        on_back = {b: n for b, n in sleeves.values()}
        out: list[tuple[Path, Path | None]] = []
        for k in deck["order"]:
            u = deck["units"][k]
            if skip_basics and export.is_basic_land(u["name"]):
                continue
            left = u["copies"] if copies else 1
            if k in sleeves:
                other, n = sleeves[k]
                out.extend([(self.ensure_card(did, k), self.ensure_card(did, other))] * n)
                left -= n
            elif k in on_back:
                left -= on_back[k]                                                  # these copies are on the back of a sleeve already
            back = shared
            if duplex and cfg["dfc"] and u.get("faces", 1) > 1:
                base = k.rsplit("-", 1)[0]
                sibling = f"{base}-1"
                if u.get("face", 0) == 0 and sibling in deck["units"]:
                    back = self.ensure_card(did, sibling)
                elif u.get("face", 0) == 1 and f"{base}-0" in deck["units"] and f"{base}-0" in deck["order"]:
                    continue                                                    # printed as the back of its front face
            if left <= 0:
                continue
            p = self.ensure_card(did, k)
            out.extend([(p, back)] * left)
        return out

    # --------------------------------------------------------------------------------------------------------------------------------------------------- rendering
    @staticmethod
    def tpl_for(deck: dict, u: dict) -> dict:
        """The template this card is drawn in: the deck's, except that a token wears the printed token frame (with the deck's chosen border) unless the deck says "deck"."""
        frame = deck.get("token_frame") or "black"
        if u.get("is_token") and frame in render.TOKEN_BORDERS:
            return render.token_template(frame)
        return render.get_template(deck["template"])

    @staticmethod
    def card_unit(deck: dict, u: dict) -> dict:
        """The card as it is drawn: with the description-box size the owner chose for it, else for the deck (render.desc_mode)."""
        box = u.get("desc_box") or deck.get("desc_box")
        return {**u, "desc_box": box} if box else u

    def render_unit(self, did: str, key: str) -> None:
        deck = store.get_deck(did)
        u = self.card_unit(deck, deck["units"][key])
        tpl = self.tpl_for(deck, u)
        card = self._official_card(deck, u, tpl)
        if card is None:
            art = None
            if u.get("art") and art_path(u["art"]).exists():
                with Image.open(art_path(u["art"])) as im:
                    art = im.convert("RGB")
            card = render.render(u, art, tpl)
        if deck["units"][key].get("stamp"):                                         # `| stamp:` on the deck-list line: inked over the bottom-left corner
            card = stamps.stamp_card(card, deck["units"][key]["stamp"], seed=key)
        card_dir(did).mkdir(parents=True, exist_ok=True)
        card.save(card_png(did, key), "PNG")
        card.resize((360, 504), Image.LANCZOS).save(card_thumb(did, key), "JPEG", quality=88)

    def art_source_image(self, u: dict) -> Image.Image | None:
        """A card's AI picture with its blank margins trimmed: what the crop frames. None when it has none."""
        if not u.get("art") or not art_path(u["art"]).exists():
            return None
        with Image.open(art_path(u["art"])) as im:
            return render.trim_margins(im.convert("RGB"))

    def _official_card(self, deck: dict, u: dict, tpl: dict) -> Image.Image | None:
        """The card from Scryfall's picture (the whole scan, or its art in the template), or None when the card is AI art or its image has not arrived."""
        pr = u.get("printing")
        if u.get("art_source", "forge") == "forge" or not pr:
            return None
        face = int(u.get("face", 0))
        if resolver.policy_of(deck)["print"] == "template":
            crop = scans.path_for(pr, face, "art_crop")
            if not crop.exists():
                return None
            with Image.open(crop) as im:
                art = im.convert("RGB")
            return render.render(u, art, tpl, footer_text=f"Illus. {pr.get('artist') or '?'}  |  TM & (c) Wizards of the Coast  |  PROXY, not for sale")
        scan = scans.path_for(pr, face, "png")
        return scans.official(scan) if scan.exists() else None

    def ensure_card(self, did: str, key: str, thumb: bool = False) -> Path:
        """The card's picture, drawn now if it is missing or older than the drawing code and templates."""
        png, small = card_png(did, key), card_thumb(did, key)
        want = small if thumb else png
        deck = store.get_deck(did)
        stamp = max(render.stamp(), float(deck.get("desc_stamp") or 0), float(((deck.get("units") or {}).get(key) or {}).get("desc_stamp") or 0))      # a changed description box is as good as a changed template
        if not (png.exists() and small.exists()) or min(png.stat().st_mtime, small.stat().st_mtime) < stamp:
            self.render_unit(did, key)
        return want

    def render_deck(self, did: str) -> Job:
        def run(job: Job):
            deck = store.get_deck(did)
            job.total = len(deck["order"])
            for n, k in enumerate(deck["order"]):
                if job.cancel:
                    raise Cancelled()
                job.done, job.msg = n, f"drawing the card {deck['units'][k]['name']}"
                self.render_unit(did, k)
            job.done, job.msg = job.total, "cards redrawn"
        return self.submit("render", did, run)

    def card_images(self, did: str, copies: bool = True, skip_basics: bool = False) -> list[tuple[str, Path]]:
        """(file name, card picture) for each card in print order, repeated by the number of copies in the deck list when `copies`; basic lands left out when `skip_basics` (saves sheets)."""
        deck = store.get_deck(did)
        out = []
        for k in deck["order"]:
            u = deck["units"][k]
            if skip_basics and export.is_basic_land(u["name"]):
                continue
            p = self.ensure_card(did, k)
            for c in range(u["copies"] if copies else 1):
                out.append((f"{len(out) + 1:03d} {render_safe(u['name'])}.png", p))
        return out


def print_shop_images(eng: "Engine", did: str, copies: bool) -> list[tuple[str, Image.Image]]:
    """822x1122 pictures with 1/8 in bleed, named with where each card's art came from: `001 Sol Ring [CMM 410].png`."""
    deck = store.get_deck(did)
    out = []
    for k in deck["order"]:
        u = deck["units"][k]
        p = u.get("printing") or {}
        tag = f" [{p['set'].upper()} {p['cn']}]" if p else " [AI]"
        full = "borderless" in p.get("treatment", "") or "fullart" in p.get("treatment", "") or (u.get("art_source", "forge") == "forge" and (Engine.tpl_for(deck, u).get("style") == "fullart" or bool(Engine.tpl_for(deck, u).get("bleed"))))
        with Image.open(eng.ensure_card(did, k)) as im:
            bled = export.with_bleed(im, mirror=full)
        for _ in range(u["copies"] if copies else 1):
            out.append((f"{len(out) + 1:03d} {render_safe(u['name'])}{tag}.png".replace("/", "-"), bled))
    return out


def render_safe(name: str) -> str:
    return "".join(c for c in name if c.isalnum() or c in " -_'").strip()[:60]


def resolve_deck(pr: Printings, deck: dict, pol: dict) -> dict:
    """Give every card of the deck its printing under `pol`. Returns {"units", "order"} (the deck's own dicts are not changed). Cards the owner hung by hand (`locked`) keep their pick.
    Basic lands with several copies are spread over the set's different arts: the card is split into `key#a`, `key#b` ... each with its share of the copies."""
    units = {k: dict(u) for k, u in deck["units"].items()}
    order = list(deck["order"])
    for base, u in list(units.items()):                                        # undo an earlier split
        subs = u.get("split")
        if subs:
            at = min((order.index(s) for s in subs if s in order), default=len(order))
            order = [k for k in order if k not in subs]
            order.insert(at, base)
            for s in subs:
                units.pop(s, None)
            u.pop("split", None)
    out_order: list[str] = []
    for k in order:
        u = units[k]
        if u.get("locked"):
            out_order.append(k)
            continue
        if tokens.is_custom(u):                                                    # a token made from the list's words has no printing anywhere: it is always AI art
            u.update(art_source="forge", printing=None, note="a custom token: AI art")
            out_order.append(k)
            continue
        if pol["source"] == "forge":
            u.update(art_source="forge", printing=None, note="")
            out_order.append(k)
            continue
        pins = [x for x in u.get("pins") or [] if pol.get("pins", True)]
        if len(pins) > 1 or (pins and pins[0]["qty"] < u.get("copies", 1)):
            subs, rest = [], u["copies"] - sum(x["qty"] for x in pins)
            plain_sb = max(0, int(u.get("sb", 0)) - sum(int(x.get("sb", 0)) for x in pins))              # the sideboard copies that named no set
            groups = [(x, x["qty"]) for x in pins] + ([({"set": "", "number": "", "sb": plain_sb}, rest)] if rest > 0 else [])
            for i, (x, n) in enumerate(groups):
                sk = f"{k}#{chr(97 + i)}"
                sub = {**u, "key": sk, "copies": n, "sb": min(n, int(x.get("sb", 0))), "split_of": k, "pin": ({"set": x["set"], "number": x["number"]} if x["set"] else None), "pins": []}
                r = resolver.resolve_unit(pr, sub, pol) if x["set"] or pol["source"] == "archive" else None
                if r is None and pol["source"] in ("vault", "budget"):
                    from . import vault
                    r = vault.pick(pr, sub, pol)
                if r.get("printing") is None:
                    sub.update(art_source="forge", printing=None, note=r["why"])
                else:
                    sub.update(art_source=pol["source"], printing={**resolver.brief(r["printing"]), "why": r["why"], "fallback": r["fallback"], "pin_missing": r.get("pin_missing", False)}, note="", price=r.get("price"))
                units[sk] = sub
                subs.append(sk)
            u["split"] = subs
            out_order.extend(subs)
            continue
        res = resolver.resolve_unit(pr, u, pol) if pol.get("pins", True) and (u.get("pin") or {}).get("set") else None      # a set stated in the deck list comes first, whatever the source
        if res is None or not res.get("printing") or not res["why"].startswith("pinned"):
            if pol["source"] in ("vault", "budget"):
                from . import vault
                res = vault.pick(pr, u, pol)
            else:
                res = res if res is not None else resolver.resolve_unit(pr, u, pol)
        if res.get("printing") is None:
            u.update(art_source="forge", printing=None, note=res["why"] + (" (pinned line not found)" if res.get("pin_missing") else ""))
            out_order.append(k)
            continue
        oid = res["printing"]["oracle_id"]
        arts = []
        if pol.get("vary_basics", True) and pol["source"] == "archive" and resolver.is_basic(u) and u.get("copies", 1) > 1 and not res["fallback"] and not res["why"].startswith("pinned"):    # a basic the list names (SET) number is that art, not a spread
            arts = resolver.basic_arts(pr, oid, res["printing"]["set_code"])
        if len(arts) > 1:
            counts = resolver.split_copies(u["copies"], len(arts))
            subs = []
            sb_left = int(u.get("sb", 0))                                           # the sideboard's copies are handed out in order
            for i, (p, n) in enumerate(zip(arts, counts)):
                sk = f"{k}#{chr(97 + i)}"
                share, sb_left = min(n, sb_left), max(0, sb_left - n)
                units[sk] = {**u, "key": sk, "copies": n, "sb": share, "split_of": k, "art_source": pol["source"], "printing": {**resolver.brief(p), "why": res["why"], "fallback": False}, "note": ""}
                subs.append(sk)
            u["split"] = subs
            out_order.extend(subs)
            continue
        u.update(art_source=pol["source"], printing={**resolver.brief(res["printing"]), "why": res["why"], "fallback": res["fallback"], "pin_missing": res.get("pin_missing", False)},
                 note="", price=res.get("price"))
        out_order.append(k)
    return {"units": units, "order": out_order}
