// The Loupe: one card, large, with a magnifier, where its picture came from, a filmstrip of every art variant, and the AI-art editor.
import { $, S, h, api, pic, setSrc, fail, follow, emit, on, policyOf, money, ck, toast } from "./core.js";
import { boxControl } from "./descbox.js";
import { shotsControl } from "./shots.js";
import { liveCrop, loadFrame } from "./crop.js";

let key = null, variants = [], sel = null, tab = "official", seq = 0, info = {}, lastBoxDrawn = "", lastShots = "", lastCrop = "", lastToken = "";
const expanded = new Set();                                        // art variants whose full list of printings is open
const unit = () => S.deck && S.deck.units[key];

export function openLoupe(k) {
  key = k; sel = null; expanded.clear();
  $("l-filter").value = "";                                           // a filter left over from the last card must not hide this card's art
  const u = unit();
  tab = (u.art_source || "forge") === "forge" && policyOf(S.deck).source === "forge" ? "ai" : "official";
  draw(); showTab(tab);
  if (!$("loupe").open) $("loupe").showModal();
  loadVariants();
}

function pretty(t) { return t.split("-").map((x) => x[0].toUpperCase() + x.slice(1)).join(" · ").replace("Regular · ", "Regular "); }

function draw() {
  const d = S.deck, u = unit();
  if (!u) return;
  const p = u.printing;
  const v = encodeURIComponent([u.art, d.template, u.status, p && p.id, policyOf(d).print, u.locked, JSON.stringify(u.desc_box || null), JSON.stringify(d.desc_box || null), d.token_frame || "", JSON.stringify(u.crop || null), u.desc_stamp || "", JSON.stringify(u.token_edit || null)].join("|"));
  setSrc($("l-img"), `/api/decks/${d.id}/cards/${ck(key)}.png?v=${v}`);
  $("l-name").textContent = u.name + (u.faces > 1 ? ` (side ${u.face + 1})` : "");
  const pills = [];
  if ((u.art_source || "forge") === "forge") pills.push(h("span", { class: "pill" }, "✦ AI art"), u.note ? h("span", { class: "pill warn" }, u.note) : null);
  else {
    pills.push(h("span", { class: "pill good" }, `${p.set.toUpperCase()} · #${p.cn}`), h("span", { class: "pill" }, p.label || p.treatment));
    if (p.artist) pills.push(h("span", { class: "pill" }, "Illus. " + p.artist));
    if (p.fallback) pills.push(h("span", { class: "pill warn" }, p.why));
    if (p.pin_missing) pills.push(h("span", { class: "pill warn" }, "the (SET) number in the list was not found"));
    if (u.price) pills.push(h("span", { class: "pill gilt" }, `${money(u.price.amount, u.price.currency)} · ${u.price.finish} · ${u.price.provider} via ${u.price.via}${u.price.as_of ? " · " + u.price.as_of : ""}`));
  }
  if (u.locked) pills.push(h("span", { class: "pill" }, "◆ pinned by hand"));
  $("l-prov").replaceChildren(...pills.filter(Boolean));                                           // (an AI card with no note pushed a null, which showed as the word "null")
  drawToken(d, u);
  $("l-ai").querySelector("#m-prompt").value = u.prompt || "";
  $("m-seed").value = u.seed; $("m-error").textContent = u.error || "";
  const k0 = key, boxSig = d.id + "|" + key + "|" + JSON.stringify(u.desc_box || null);
  if (boxSig !== lastBoxDrawn || !$("m-box").firstChild)                                           // a progress tick must not rebuild the slider while it is being dragged
     $("m-box").replaceChildren(boxControl({ value: u.desc_box || null, inherit: true, onChange: async (box) => {
    try {
      await api(`/api/decks/${d.id}/units/${ck(k0)}`, { method: "PATCH", json: { desc_box: box } });
      S.deck = await api(`/api/decks/${d.id}`);
      emit("deck", S.deck);
    } catch (e) { fail(e); }
  } }));
  lastBoxDrawn = boxSig;
  renderCrop(d, u); renderShots(d, u);
  const ai = S.deck.ai && S.deck.ai[key];
  $("m-drawn").replaceChildren(...(ai ? [h("b", {}, ai.stale ? "↻ Drawn with other settings than the current ones. " : "✓ Drawn with the current settings. "), ai.uses] : []));
  $("m-subjects").replaceChildren(S.profile && S.profile.subjects.length ? h("label", { title: "A person the card's | art: words name (robin_bear is Robin) is ticked for you; tick or untick by hand to decide yourself." }, "Who is in this picture") : "",
    ...(S.profile ? S.profile.subjects : []).map((s) => h("label", { class: "check" }, h("input", { type: "checkbox", value: s.id, checked: (u.subjects || []).includes(s.id) }), s.name + (s.tags.length ? "" : " (not described yet)"))));
}

const COLOR_NAMES = { W: "White", U: "Blue", B: "Black", R: "Red", G: "Green" };
// A token's own details (what Scryfall's token of that name says, or what the deck list's `| token:` words made): the owner can change them for the odd token. Rebuilt only when the card or its details
// change, never while typing.
function drawToken(d, u) {
  const box = $("l-token");
  box.hidden = !u.is_token;
  if (!u.is_token) return;
  const sig = d.id + "|" + key + "|" + JSON.stringify(u.token_edit || null) + "|" + (u.token_spec || "");
  if (sig === lastToken) return;
  lastToken = sig;
  const edited = !!u.token_edit;
  $("t-power").value = u.power ?? ""; $("t-tough").value = u.toughness ?? "";
  $("t-type").value = u.type_line || ""; $("t-text").value = u.oracle_text || "";
  $("t-colors").replaceChildren(...Object.entries(COLOR_NAMES).map(([c, n]) => h("label", { class: "check" }, h("input", { type: "checkbox", value: c, checked: (u.colors || []).includes(c) }), n)));
  $("t-note").textContent = edited ? "edited by hand" : (u.custom || (u.oracle_id || "").startsWith("custom-") ? "made from the deck list's words" : "from Scryfall");
  $("t-line").textContent = `${u.copies}x ${u.name} | token: ${u.token_spec || ""}` + (u.token_note ? `   (${u.token_note})` : "");
  $("t-reset").disabled = !edited;
  box.open = box.open || edited;
}
async function saveToken(edit) {
  const d = S.deck, k = key;
  try {
    await api(`/api/decks/${d.id}/units/${ck(k)}`, { method: "PATCH", json: { token_edit: edit } });
    S.deck = await api(`/api/decks/${d.id}`); emit("deck", S.deck);
  } catch (e) { fail(e); }
}

// The framing of the AI picture, on the card itself: the card's frame is laid over its picture in the stage, and dragging the card moves the picture under it. Rebuilt only when the card, its
// picture or its layout changes, never while a drag is saving.
let live = null;
function endLive() { if (live) { live.stop(); live = null; } lastCrop = ""; $("m-crop").replaceChildren(); $("m-crop-wrap").hidden = true; }
async function renderCrop(d, u) {
  const k0 = key, art = u.art || "";
  const layout = [d.template, JSON.stringify(d.desc_box || null), JSON.stringify(u.desc_box || null), d.token_frame || "", u.art_source || "forge"].join("|");
  const mk = (own) => [d.id, k0, art, layout, own ? "own" : "default"].join("|");
  const has = (u.art_source || "forge") === "forge" && !!art && tab === "ai";
  if (!has) { endLive(); return; }
  const sig = mk(!!u.crop);
  if (sig === lastCrop && live) return;
  lastCrop = sig;
  try {
    const f = await loadFrame(d.id, k0);
    if (k0 !== key || !f.source) return;
    if (live) live.stop();
    live = liveCrop({ host: $("l-live"), did: d.id, key: k0, art, overlay: layout, info: f, save: async (crop) => {
      await api(`/api/decks/${d.id}/units/${ck(k0)}`, { method: "PATCH", json: { crop } });
      lastCrop = mk(!!(crop && crop.zoom));
      S.deck = await api(`/api/decks/${d.id}`); emit("deck", S.deck);
    } });
    $("m-crop").replaceChildren(live.controls);
    $("m-crop-wrap").hidden = false;
  } catch (e) { endLive(); $("m-crop").replaceChildren(h("span", { class: "mute" }, "The picture cannot be framed yet: " + e.message)); $("m-crop-wrap").hidden = false; }
}

// The camera tags of this card: the style's unless it has its own.
async function renderShots(d, u) {
  const k0 = key, own = u.shots != null, style = (S.profile && S.profile.shots) || [];
  const sig = d.id + "|" + k0 + "|" + JSON.stringify(own ? u.shots : null) + "|" + JSON.stringify(style);
  if (sig === lastShots && $("m-shots").firstChild) return;
  lastShots = sig;
  const patch = async (fields) => {
    try { await api(`/api/decks/${d.id}/units/${ck(k0)}`, { method: "PATCH", json: fields }); S.deck = await api(`/api/decks/${d.id}`); emit("deck", S.deck); } catch (e) { fail(e); }
  };
  const follow = h("input", { type: "checkbox", ...(own ? {} : { checked: true }), onchange: () => patch(follow.checked ? { follow_shots: true } : { shots: style }) });
  const ctl = await shotsControl({ value: own ? u.shots : style, readonly: !own, onChange: (ids) => patch({ shots: ids }) });
  if (k0 !== key) return;
  $("m-shots").replaceChildren(h("label", { class: "check" }, follow, "Same as the style"), ctl);
  const ids = own ? u.shots : style, n = ids.length;
  const far = ids.some((i) => ["wide-shot", "very-wide-shot", "far-away", "tiny-in-vast"].includes(i));
  $("m-shots-note").textContent = (own ? "this card's own: " : "from the style: ") + (n ? `${n} on` : "none") + ". Applied when the card is drawn (Save & redraw)" + (far ? "; the prompt is rewritten for the zoom-out." : ".");
}

function showTab(t) {
  tab = t;
  for (const b of document.querySelectorAll(".tab")) b.classList.toggle("on", b.dataset.tab === t);
  $("l-official").hidden = t !== "official"; $("l-ai").hidden = t !== "ai";
  const d = S.deck, u = unit();
  if (d && u) renderCrop(d, u);                                                   // the card is framed live in the AI tab only
}

async function loadVariants() {
  const my = ++seq;
  $("l-strip").replaceChildren(h("span", { class: "mute" }, "Looking through every printing…"));
  $("l-hang").disabled = true; $("l-pick").textContent = "";
  try {
    const r = await api(`/api/decks/${S.deck.id}/units/${ck(key)}/printings`);
    if (my !== seq) return;
    variants = r.variants.map((v) => ({ ...v, currency: r.currency }));
    info = { hidden: (r.hidden && r.hidden.no_image) || 0, date: r.index_date || "", total: variants.reduce((n, v) => n + v.printings.length, 0) };
    renderStrip();
  } catch (e) {
    $("l-strip").replaceChildren(h("span", { class: "mute" }, e.status === 409 ? "Build the card index in the Art step (Archive) to browse printings." : e.message));
  }
}

function renderStrip() {
  const f = $("l-filter").value.trim().toLowerCase();
  const face = unit().face || 0;
  const shown = variants.filter((v) => !f || v.treatment.includes(f) || v.printings.some((p) => p.set.includes(f) || (p.flags || []).some((x) => x.includes(f))));
  const note = h("p", { class: "mute strip-note" }, `${variants.length} art variants · ${info.total} printings` + (info.hidden ? ` · ${info.hidden} left out: Scryfall has no picture of them` : "") + (info.date ? ` · card index of ${info.date}` : ""));
  if (!shown.length) return $("l-strip").replaceChildren(h("span", { class: "mute" }, "No printing matches."), note);
  $("l-strip").replaceChildren(...shown.map((v) => {
    const chosen = sel && v.printings.some((p) => p.id === sel);
    const best = v.printings.find((p) => p.id === v.best) || v.printings[0];
    const vid = v.illustration_id + "|" + v.treatment, open = expanded.has(vid), many = v.printings.length > 8;
    const flags = [...new Set(v.printings.flatMap((p) => p.flags || []))];
    const el = h("div", { class: "var" + (v.current ? " cur" : "") + (chosen ? " sel" : ""), tabindex: 0, role: "button", onclick: () => pick(best.id), onkeydown: (e) => { if (e.key === "Enter") pick(best.id); } },
      pic(`/api/scans/${best.id}/${face}.jpg`, { alt: "", loading: "lazy" }),
      h("div", { class: "t" }, h("b", {}, pretty(v.treatment)), flags.length ? h("span", { class: "pill warn" }, flags.join(" · ")) : null,
        h("span", { class: "mute" }, `${v.printings.length} printing${v.printings.length > 1 ? "s" : ""}`), v.amount != null ? h("div", { class: "px" }, `${money(v.amount, v.currency)} ${v.finish || ""}`) : h("div", { class: "mute" }, "no price")),
      h("div", { class: "sets" }, (open ? v.printings : v.printings.slice(0, 8)).map((p) => h("button", { class: p.id === sel ? "sel" : "", title: `${p.set.toUpperCase()} #${p.cn}, ${p.released}${(p.flags || []).length ? " (" + p.flags.join(", ") + ")" : ""}`, onclick: (e) => { e.stopPropagation(); pick(p.id); } }, `${p.set.toUpperCase()} ${p.cn}`)),
        many ? h("button", { class: "more", title: open ? "Show fewer" : "Show every printing", onclick: (e) => { e.stopPropagation(); open ? expanded.delete(vid) : expanded.add(vid); renderStrip(); } }, open ? "fewer" : `+${v.printings.length - 8} more`) : null));
    return el;
  }), note);
}

function pick(id) {
  sel = id;
  const v = variants.find((x) => x.printings.some((p) => p.id === id)), p = v && v.printings.find((q) => q.id === id);
  $("l-hang").disabled = !!(p && p.current);
  $("l-pick").textContent = p ? (p.current ? "this card already hangs on it" : `${p.set.toUpperCase()} #${p.cn} · ${pretty(v.treatment)}`) : "";
  renderStrip();
}

async function hang() {
  if (!sel) return;
  try {
    const r = await api(`/api/decks/${S.deck.id}/units/${ck(key)}/printing`, { method: "PUT", json: { printing_id: sel } });
    toast("Hanging it…");
    follow(r.job, async () => { draw(); loadVariants(); });
  } catch (e) { fail(e); }
}

const picked = () => [...$("m-subjects").querySelectorAll("input:checked")].map((i) => i.value);
async function saveAI(fields, rewrite) {
  const d = S.deck, k = key;
  try {
    if ((unit().art_source || "forge") !== "forge") {                     // the card changes sides: from official art to AI art
      const j = await api(`/api/decks/${d.id}/units/${ck(k)}/printing`, { method: "PUT", json: { printing_id: null } });
      await new Promise((res) => follow(j.job, res));
    }
    await api(`/api/decks/${d.id}/units/${ck(k)}`, { method: "PATCH", json: fields });
    $("loupe").close();
    S.deck = await api(`/api/decks/${d.id}`); emit("deck", S.deck);
    follow(await api(`/api/decks/${d.id}/generate`, { method: "POST", json: { keys: [k], force: true, rewrite_prompts: !!rewrite } }));
  } catch (e) { fail(e); }
}

export function wireLoupe() {
  const host = $("l-host"), lens = $("lens"), img = $("l-img");
  host.addEventListener("pointermove", (e) => {
    if (!$("l-live").hidden) { lens.hidden = true; return; }                       // while framing, the card moves instead of being magnified
    const r = host.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top, z = 2.4;
    lens.hidden = false;
    lens.style.left = x + "px"; lens.style.top = y + "px";
    lens.style.backgroundImage = `url("${img.src}")`;
    lens.style.backgroundSize = `${r.width * z}px ${r.height * z}px`;
    lens.style.backgroundPosition = `${-(x * z - 95)}px ${-(y * z - 95)}px`;
  });
  host.addEventListener("pointerleave", () => { lens.hidden = true; });
  $("l-close").onclick = () => $("loupe").close();
  $("loupe").addEventListener("click", (e) => { if (e.target === $("loupe")) $("loupe").close(); });
  for (const b of document.querySelectorAll(".tab")) b.onclick = () => showTab(b.dataset.tab);
  $("l-filter").oninput = renderStrip;
  $("t-save").onclick = () => saveToken({ power: $("t-power").value, toughness: $("t-tough").value, type_line: $("t-type").value, oracle_text: $("t-text").value,
                                          colors: [...$("t-colors").querySelectorAll("input:checked")].map((i) => i.value) });
  $("t-reset").onclick = () => saveToken({});
  $("l-hang").onclick = hang;
  $("m-save").onclick = () => saveAI({ prompt: $("m-prompt").value, seed: parseInt($("m-seed").value) || 0, subjects: picked() });
  $("m-reroll").onclick = () => saveAI({ prompt: $("m-prompt").value, seed: Math.floor(Math.random() * 2 ** 32), subjects: picked() });
  $("m-rewrite").onclick = () => saveAI({ seed: parseInt($("m-seed").value) || 0, subjects: picked() }, true);
  document.addEventListener("keydown", (e) => {
    if (!$("loupe").open || /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) return;
    if (tab === "official" && (e.key === "[" || e.key === "]")) {
      const flat = variants.map((v) => v.printings.find((p) => p.id === v.best) || v.printings[0]);
      const i = flat.findIndex((p) => p.id === sel || (sel && variants.find((v) => v.printings.some((q) => q.id === sel)).best === p.id));
      const n = Math.max(0, Math.min(flat.length - 1, (i < 0 ? (e.key === "]" ? -1 : flat.length) : i) + (e.key === "]" ? 1 : -1)));
      if (flat[n]) pick(flat[n].id);
    }
    if (e.key.toLowerCase() === "p" && tab === "official" && !$("l-hang").disabled) hang();
  });
  on("deck", () => { if ($("loupe").open && unit()) draw(); });
}
