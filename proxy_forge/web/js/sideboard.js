// Sleeves (in the Source step): any sideboard card or token can be printed double-sided, with another sideboard card or token on its back, whether or not Scryfall ever paired them. The pair is one sheet slot, so both share a sleeve.
// `livePairs` is the same arithmetic as the server's sideboard.live_pairs: the Press preview must show what the PDF will print.
import { $, S, h, api, pic, fail, toast, emit, on, ck } from "./core.js";

const splitOn = (d) => !!(d && d.back && d.back.split);                           // "I hate double-sided cards": every face is a card, a back face is like a token
const dfcOn = (d) => !(d && d.back && (d.back.dfc === false || d.back.split));
const backFace = (u) => (u.faces || 1) > 1 && u.face === 1;
// how many copies of a unit can go on a sleeve: the sideboard's copies, or every copy of a token or (with the split setting) of a back face (the server's sideboard.pairable)
const sbOf = (u, d = S.deck) => (!u ? 0 : u.is_token || (splitOn(d) && backFace(u)) ? u.copies || 0 : u.sb || 0);

// a card that can be one side of a sleeve: a sideboard card, a token or a back face (split setting), and it is not a double-faced card whose other side is already its back
const eligible = (d, k, dfc = dfcOn(d)) => { const u = d.units[k]; return !!u && d.order.includes(k) && sbOf(u, d) > 0 && !(dfc && !splitOn(d) && (u.faces || 1) > 1); };
export const sideboardKeys = (d) => (d ? d.order.filter((k) => eligible(d, k)) : []);

export function livePairs(d, copies = true, dfc = dfcOn(d)) {
  const out = [], used = new Set();
  for (const [f, b] of Object.entries((d && d.sb_pairs) || {})) {
    if (f === b || used.has(f) || used.has(b) || !eligible(d, f, dfc) || !eligible(d, b, dfc)) continue;
    const uf = d.units[f], ub = d.units[b];
    const n = Math.min(Math.min(sbOf(uf, d), copies ? uf.copies : 1), Math.min(sbOf(ub, d), copies ? ub.copies : 1));
    if (n > 0) { out.push({ front: f, back: b, n }); used.add(f); used.add(b); }
  }
  return out;
}

// for the Gallery: which card is on whose back
export function pairMap(d) {
  const front = {}, back = {};
  for (const p of livePairs(d)) { front[p.front] = p.back; back[p.back] = p.front; }
  return { front, back };
}

let picking = null, lastDeck = null;                                                    // the card that is choosing its back right now (a screen state, never saved)
const turned = new Set();                                              // pairs shown back-side up
let shown = "";

const thumb = (k, cls = "") => {
  const d = S.deck, u = d.units[k], p = u.printing;
  const v = encodeURIComponent([u.art, d.template, u.status, p && p.id, u.locked].join("|"));
  return pic(`/api/decks/${d.id}/cards/${ck(k)}.jpg?v=${v}`, { alt: u.name, loading: "lazy", class: cls });
};
const frontOf = (u) => { const f = S.deck.units[(u.key || "").replace(/-1$/, "-0")]; return f ? f.name : ""; };
const countText = (u) => (u.is_token ? `Token · ×${u.copies}` : splitOn(S.deck) && backFace(u) ? `Back face${frontOf(u) ? " of " + frontOf(u) : ""} · ×${u.copies}` : `×${sbOf(u)} in the sideboard` + (u.copies > sbOf(u) ? ` · ${u.copies - sbOf(u)} in the main deck` : ""));

async function save(next, msg) {
  try {
    const r = await api(`/api/decks/${S.deck.id}/sideboard-pairs`, { method: "PUT", json: { pairs: next } });
    S.deck.sb_pairs = r.pairs; picking = null;
    if (msg) toast(msg);
    render(true); emit("deck", S.deck);
  } catch (e) { fail(e); }
}

const unpair = (front, pairs) => { const rest = { ...pairs }; delete rest[front]; save(rest); };

function toggle(on_, label, onchange) {
  const box = h("input", { type: "checkbox", role: "switch", checked: on_ });
  box.addEventListener("change", () => onchange(box.checked));
  return h("label", { class: "switch" }, box, h("i", {}), h("span", {}, label));
}

function freeTile(d, k, pairs) {
  const u = d.units[k];
  return h("div", { class: "sleeve" },
    h("div", { class: "sl-card" }, thumb(k), h("span", { class: "sl-qty" }, `×${sbOf(u)}`)),
    h("div", { class: "sl-meta" }, h("b", {}, u.name), h("small", {}, countText(u))),
    toggle(false, "Double-sided", (on_) => {
      if (!on_) return;
      const free = sideboardKeys(d).filter((x) => x !== k && !(x in pairs) && !Object.values(pairs).includes(x));
      if (!free.length) { toast("No other sideboard card or token is free to go on the back.", "bad"); render(true); return; }
      picking = k; render(true);
    }));
}

// the card is choosing its back: every sideboard card that is not already on a sleeve is offered
function pickTile(d, k, pairs) {
  const u = d.units[k], cur = pairs[k];
  const taken = new Set([...Object.keys(pairs), ...Object.values(pairs)].filter((x) => x !== cur && x !== k));
  const opts = sideboardKeys(d).filter((x) => x !== k && !taken.has(x));
  return h("div", { class: "sleeve wide picking" },
    h("div", { class: "pick-head" }, h("b", {}, u.name), h("span", { class: "mute" }, "needs a back. Choose the sideboard card or token that goes behind it:")),
    h("div", { class: "pick-body" },
      h("div", { class: "sl-card small" }, thumb(k)),
      h("span", { class: "arrow", "aria-hidden": "true" }, "⇄"),
      h("div", { class: "sb-options" }, opts.map((x) => h("button", { class: "opt" + (x === cur ? " cur" : ""), title: d.units[x].name, onclick: () => save({ ...pairs, [k]: x }, `${u.name} ⇄ ${d.units[x].name}`) }, thumb(x), h("span", {}, d.units[x].name))))),
    h("div", { class: "row" }, h("button", { class: "ghost", onclick: () => { picking = null; render(true); } }, "Cancel")));
}

function pairTile(d, f, b, pairs) {
  const uf = d.units[f], ub = d.units[b], key = f + "|" + b;
  const n = Math.min(sbOf(uf), sbOf(ub));
  const spare = [sbOf(uf) > n ? `${sbOf(uf) - n} spare ${uf.name} print${sbOf(uf) - n === 1 ? "s" : ""} on its own` : "", sbOf(ub) > n ? `${sbOf(ub) - n} spare ${ub.name} print${sbOf(ub) - n === 1 ? "s" : ""} on its own` : ""].filter(Boolean);
  const flip = h("button", { class: "flip" + (turned.has(key) ? " turned" : ""), title: "Turn the card over", "aria-label": `Turn ${uf.name} over to see ${ub.name} on its back`,
    onclick: (e) => { const on_ = e.currentTarget.classList.toggle("turned"); on_ ? turned.add(key) : turned.delete(key); } },
    h("div", { class: "flip-in" }, h("div", { class: "flip-face" }, thumb(f)), h("div", { class: "flip-face back" }, thumb(b))));
  return h("div", { class: "sleeve wide paired" },
    h("div", { class: "stack" }, h("div", { class: "peek" }, thumb(b)), flip),
    h("div", { class: "sl-meta" },
      h("b", {}, uf.name), h("span", { class: "also" }, "⇄ on the back"), h("b", {}, ub.name),
      h("small", {}, `${n} two-sided sleeve${n === 1 ? "" : "s"}` + (spare.length ? ` · ${spare.join(" · ")}` : "")),
      h("div", { class: "row wrap" },
        h("button", { class: "ghost", onclick: () => { picking = f; render(true); } }, "Change the back"),
        h("button", { class: "ghost", onclick: () => unpair(f, pairs) }, "Separate them"))),
    toggle(true, "Double-sided", (on_) => { if (!on_) unpair(f, pairs); }));
}

export function render(force = false) {
  const d = S.deck, box = $("sb-sleeves");
  if (!box) return;
  const sig = d ? [d.id, JSON.stringify(d.sb_pairs || {}), d.order.map((k) => k + sbOf(d.units[k])).join(), dfcOn(d), splitOn(d), picking, d.template].join("|") : "none";
  if (d && d.id !== lastDeck) { lastDeck = d.id; picking = null; turned.clear(); }
  if (!force && sig === shown) return;                                  // progress ticks must not redraw (and reload) the pictures
  shown = sig;
  if (!d) { box.replaceChildren(h("div", { class: "empty", style: "grid-column:1/-1" }, "Open or import a deck first.")); return; }
  const keys = sideboardKeys(d);
  if (!keys.length) {
    const some = d.order.some((k) => sbOf(d.units[k]) > 0);
    box.replaceChildren(h("div", { class: "empty", style: "grid-column:1/-1" }, some
      ? "The sideboard's cards and tokens are double-faced cards, and each already has its other side for a back (the option above). Turn that off to pair them with other cards."
      : "This deck has no sideboard cards, tokens or back faces. Import it again with “include the sideboard” ticked (and a Sideboard section in the list), add tokens to the list, or switch on “I hate double-sided cards” above to pair the back faces of double-faced cards."));
    return;
  }
  const pairs = Object.fromEntries(livePairs(d).map((p) => [p.front, p.back]));
  const onBack = new Set(Object.values(pairs));
  box.replaceChildren(...keys.filter((k) => !onBack.has(k)).map((k) => (picking === k ? pickTile(d, k, pairs) : k in pairs ? pairTile(d, k, pairs[k], pairs) : freeTile(d, k, pairs))));
}

export function wireSideboard() {
  on("deck", () => render());
  on("goto", (v) => { if (v === "source") render(); });
  document.querySelector('.step[data-view="source"]').addEventListener("click", () => render());
  render(true);
}
