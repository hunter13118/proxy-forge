// The Vault's ranking steps ("a Secret Lair art if there is one, else the priciest") and the Force panel that rewrites chosen cards of the deck to match them.
import { $, S, h, api, pic, fail, follow, emit, toast, money, remember, recall } from "./core.js";

let rank = [];                                                     // [{kind: "set", sets: ["sld"]}, {kind: "price", dir: "high"}, ...]; empty = plain Vault / Budget
let plan = null;                                                   // the last preview: {changes: [...], skipped: {...}}
const LOOKS = ["regular", "borderless", "showcase", "extended", "etched", "inverted", "fullart", "textless"];
const KINDS = [["set", "A set comes first…"], ["price-high", "Priciest"], ["price-low", "Cheapest"], ["newest", "Newest printing"], ["oldest", "Oldest printing"], ["treatment", "A look comes first…"]];

export const getRank = () => rank;
export function setRank(list) { rank = (list || []).map((c) => ({ ...c })); renderRank(); }

const words = (c) => ({
  set: () => `In ${c.sets.map((s) => s.toUpperCase()).join(", ")} first`, price: () => (c.dir === "low" ? "Cheapest" : "Priciest"),
  newest: () => "Newest printing", oldest: () => "Oldest printing", treatment: () => `The ${c.value} look first`, avoid: () => `Not ${c.looks.join("/")} if possible`, looks: () => `Formats in order: ${c.order.map((o) => (typeof o === "string" ? o : o.look + (o.sets && o.sets.length ? ` (${o.sets.join("/")})` : ""))).join(" > ")}`,
})[c.kind]();

export const describeRank = (list) => list.map((c) => words(c).toLowerCase()).join(", then ");

function renderRank() {
  const box = $("v-rank");
  if (!box) return;
  box.replaceChildren(...(rank.length ? rank.map((c, i) => h("div", { class: "rank-step" },
    h("small", {}, i + 1), h("span", {}, words(c)),
    h("button", { class: "ghost", "aria-label": "Move up", disabled: i === 0, onclick: () => { [rank[i - 1], rank[i]] = [rank[i], rank[i - 1]]; renderRank(); } }, "↑"),
    h("button", { class: "ghost", "aria-label": "Move down", disabled: i === rank.length - 1, onclick: () => { [rank[i + 1], rank[i]] = [rank[i], rank[i + 1]]; renderRank(); } }, "↓"),
    h("button", { class: "ghost", "aria-label": "Remove step", onclick: () => { rank.splice(i, 1); renderRank(); } }, "×")))
    : [h("div", { class: "empty-chain" }, "No steps: every card gets the single priciest (or cheapest) art, as chosen above. Add a step to put a set, a look or a date first.")]));
  $("v-kind").disabled = rank.length > 0;
  $("v-kind").title = rank.length ? "The steps below decide; remove them to use this" : "";
  renderKindInput();
}

function renderKindInput() {
  const kind = $("v-add").value;
  $("v-add-sets").hidden = kind !== "set";
  $("v-add-val").hidden = kind !== "treatment";
  if (kind === "treatment" && !$("v-add-val").children.length) $("v-add-val").replaceChildren(...LOOKS.map((l) => h("option", { value: l }, l)));
}

function addStep() {
  const kind = $("v-add").value;
  if (kind === "set") {
    const sets = $("v-add-sets").value.split(/[\s,]+/).map((s) => s.toLowerCase()).filter(Boolean);
    if (!sets.length) return toast("Type a set code, e.g. sld", "bad");
    rank.push({ kind: "set", sets });
    $("v-add-sets").value = "";
  } else if (kind === "treatment") rank.push({ kind, value: $("v-add-val").value || "borderless" });
  else if (kind.startsWith("price")) rank.push({ kind: "price", dir: kind.endsWith("low") ? "low" : "high" });
  else rank.push({ kind });
  plan = null; $("force-out").replaceChildren();
  renderRank();
}

export function fillSetList() {
  const dl = $("v-sets");
  if (!dl || !S.sets) return;
  dl.replaceChildren(...S.sets.map((s) => h("option", { value: s.code }, `${s.name} · ${(s.released_at || "").slice(0, 4)}`)));
}

// The Replace panel sits in the main part of the Source step, so the set-code suggestions are loaded when it opens (not only when the Vault door does).
export async function ensureSetList() {
  if (!S.sets) { try { S.sets = await api("/api/sets"); } catch (_) { return; } }       // 409 until the card index is built: the box still takes typed codes
  fillSetList();
}

// ------------------------------------------------------------------------------------------------------------------------------------------------------ the Replace panel (was "Force")
const base = () => (rank.length ? rank : [{ kind: "price", dir: $("v-kind").value === "budget" ? "low" : "high" }]);

// The optional "favor some formats" rule: an ordered list of looks that goes in front of the ranking steps (priciest within each look, by default).
const FORMATS = [["fullart", "Full art"], ["borderless", "Borderless"], ["extended", "Extended art"], ["showcase", "Showcase"], ["etched", "Etched"], ["inverted", "Inverted"], ["textless", "Textless"], ["regular", "Regular"]];
const formatName = (v) => (FORMATS.find((f) => f[0] === v) || [v, v])[1];
let looks = [];                                                    // [{look: "fullart", sets: ["pip", "ltr"]}, ...]: the formats in order, each with its own set order
try {
  looks = JSON.parse(recall("replace-looks") || "[]").map((x) => (typeof x === "string" ? { look: x, sets: [] } : { look: x.look, sets: x.sets || [] })).filter((x) => typeof x.look === "string");
} catch (_) { looks = []; }

let avoid = [];                                                    // formats the user does not want, where there is any other choice
try { avoid = JSON.parse(recall("replace-avoid") || "[]").filter((v) => typeof v === "string"); } catch (_) { avoid = []; }

const effective = () => [
  ...($("f-avoid-on").checked && avoid.length ? [{ kind: "avoid", looks: [...avoid] }] : []),
  ...($("f-looks-on").checked && looks.length ? [{ kind: "looks", order: looks.map((x) => ({ look: x.look, sets: [...x.sets] })) }] : []),
  ...base(),
];

// A rule's controls show only while its box is ticked, so it is plain which rules are in force.
const syncRules = () => { for (const r of ["avoid", "looks"]) $(`f-${r}-body`).hidden = !$(`f-${r}-on`).checked; };

function renderAvoid() {
  $("f-avoid").replaceChildren(...FORMATS.map(([v, l]) => h("button", { class: "chip" + (avoid.includes(v) ? " on" : ""), "aria-pressed": avoid.includes(v) ? "true" : "false",
    onclick: () => {
      avoid = avoid.includes(v) ? avoid.filter((x) => x !== v) : [...avoid, v];
      if (avoid.length) { $("f-avoid-on").checked = true; remember("replace-avoid-on", "1"); syncRules(); }
      remember("replace-avoid", JSON.stringify(avoid)); plan = null; $("force-out").replaceChildren(); renderAvoid(); syncForce();
    } }, avoid.includes(v) ? "✕ " + l : l)));
}

function setChips(i, touch) {
  const l = looks[i];
  const input = h("input", { class: "inline-num", list: "v-sets", placeholder: "set code", "aria-label": `Add a set to ${formatName(l.look)}`, size: 8 });
  const add = () => { const v = input.value.trim().toLowerCase(); if (!v || l.sets.includes(v)) return; l.sets.push(v); touch(); };
  input.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); add(); } };
  input.onchange = add;
  return h("div", { class: "look-sets" },
    h("small", { class: "mute" }, l.sets.length ? `${formatName(l.look)}: favor the set` : `${formatName(l.look)}: no set preference (priciest)`),
    ...l.sets.map((t, j) => h("span", { class: "chip on set-chip" }, h("small", {}, j + 1), t.toUpperCase(),
      h("button", { class: "ghost", "aria-label": "Earlier", disabled: j === 0, onclick: () => { [l.sets[j - 1], l.sets[j]] = [l.sets[j], l.sets[j - 1]]; touch(); } }, "‹"),
      h("button", { class: "ghost", "aria-label": "Later", disabled: j === l.sets.length - 1, onclick: () => { [l.sets[j + 1], l.sets[j]] = [l.sets[j], l.sets[j + 1]]; touch(); } }, "›"),
      h("button", { class: "ghost", "aria-label": "Remove set", onclick: () => { l.sets.splice(j, 1); touch(); } }, "×"))),
    input);
}

function renderLooks() {
  const sel = $("f-looks-add");
  const left = FORMATS.filter((f) => !looks.some((x) => x.look === f[0]));
  sel.replaceChildren(...left.map(([v, l]) => h("option", { value: v }, l)));
  sel.disabled = $("f-looks-btn").disabled = !left.length;
  const touch = () => { remember("replace-looks", JSON.stringify(looks)); plan = null; $("force-out").replaceChildren(); renderLooks(); syncForce(); };
  const swap = (i, j) => { [looks[i], looks[j]] = [looks[j], looks[i]]; touch(); };
  $("f-looks").replaceChildren(...(looks.length ? looks.map((x, i) => h("div", { class: "look-row" }, h("div", { class: "rank-step" },
    h("small", {}, i + 1), h("span", {}, formatName(x.look)),
    h("button", { class: "ghost", "aria-label": "Move up", disabled: i === 0, onclick: () => swap(i - 1, i) }, "↑"),
    h("button", { class: "ghost", "aria-label": "Move down", disabled: i === looks.length - 1, onclick: () => swap(i, i + 1) }, "↓"),
    h("button", { class: "ghost", "aria-label": "Remove format", onclick: () => { looks.splice(i, 1); touch(); } }, "×")),
    setChips(i, touch)))
    : [h("div", { class: "empty-chain" }, "No formats chosen: the rule does nothing. Add one below.")]));
}

function body(extra = {}) {
  const below = $("f-below-on").checked ? parseFloat($("f-below").value) : null;
  const outside = $("f-outside-on").checked ? $("f-outside").value.split(/[\s,]+/).map((s) => s.toLowerCase()).filter(Boolean) : [];
  return {
    below: Number.isFinite(below) ? below : null, outside, everything: $("f-all").checked, include_locked: $("f-locked").checked, include_ai: $("f-ai").checked, priority: effective(),
    vault: { currency: $("v-currency").value, foil: $("v-foil").checked, serialized: $("v-serialized").checked }, ...extra,
  };
}

const ready = () => { const b = body(); return !!(S.deck && S.deck.order && S.deck.order.length) && (b.below != null || b.outside.length || b.everything); };
export function syncForce() { $("f-preview").disabled = !ready(); }

function row(c, cur) {
  const side = (p, label) => p ? h("div", { class: "fa-side" }, pic(`/api/scans/${p.id}/0.jpg`, { alt: "", loading: "lazy" }),
    h("div", {}, h("b", {}, `${p.set.toUpperCase()} #${p.cn}`), h("span", { class: "mute" }, p.label || p.treatment), h("span", { class: "px" }, p.amount != null ? `${money(p.amount, cur)} ${p.finish || ""}` : "no price")))
    : h("div", { class: "fa-side" }, h("div", {}, h("b", {}, "AI art"), h("span", { class: "mute" }, label)));
  return h("label", { class: "fa-row" }, h("input", { type: "checkbox", checked: true, value: c.key }), h("div", { class: "fa-name" }, c.name, h("small", {}, c.copies > 1 ? `×${c.copies}` : "")), side(c.from, "now"), h("span", { class: "fa-arrow" }, "→"), side(c.to, "new"));
}

async function preview() {
  if (!ready()) return;
  try {
    plan = await api(`/api/decks/${S.deck.id}/force-art/preview`, { method: "POST", json: body() });
  } catch (e) { return fail(e); }
  const skipped = Object.entries(plan.skipped).map(([why, n]) => `${n} ${why}`).join(" · ");
  const out = $("force-out");
  if (!plan.changes.length) { out.replaceChildren(h("p", { class: "desc" }, `Nothing would change (${plan.checked} cards checked${skipped ? ": " + skipped : ""}).`)); return; }
  out.replaceChildren(
    h("p", { class: "desc" }, `${plan.changes.length} of ${plan.checked} cards would get new art${skipped ? ` · left alone: ${skipped}` : ""}. Untick any you want to keep.`),
    h("div", { class: "fa-list" }, plan.changes.map((c) => row(c, plan.currency))),
    h("div", { class: "row" }, h("button", { id: "f-apply", class: "primary", onclick: apply }, "Give these cards their new art")));
}

async function apply() {
  const keys = [...$("force-out").querySelectorAll(".fa-row input:checked")].map((i) => i.value);
  if (!keys.length) return toast("Nothing is ticked.", "bad");
  try {
    const r = await api(`/api/decks/${S.deck.id}/force-art`, { method: "POST", json: body({ keys }) });
    toast(`Hanging ${r.changes} cards…`);
    plan = null; $("force-out").replaceChildren();
    follow(r.job, async () => { emit("goto", "gallery"); });
  } catch (e) { fail(e); }
}

export function wireRank() {
  $("v-add").onchange = renderKindInput;
  $("v-add-btn").onclick = addStep;
  $("v-add-sets").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); addStep(); } };
  $("f-preview").onclick = preview;
  const box = $("force-box");
  box.open = recall("replace-open") === "1";
  box.addEventListener("toggle", () => { remember("replace-open", box.open ? "1" : "0"); if (box.open) ensureSetList(); });
  if (box.open) ensureSetList();
  for (const id of ["f-below-on", "f-below", "f-outside-on", "f-outside", "f-all", "f-locked", "f-ai", "f-looks-on", "f-avoid-on"]) $(id).addEventListener("input", () => { plan = null; $("force-out").replaceChildren(); syncForce(); });
  $("f-looks-on").checked = recall("replace-looks-on") === "1";
  $("f-avoid-on").checked = recall("replace-avoid-on") === "1";
  $("f-avoid-on").addEventListener("input", () => remember("replace-avoid-on", $("f-avoid-on").checked ? "1" : "0"));
  $("f-looks-on").addEventListener("input", () => remember("replace-looks-on", $("f-looks-on").checked ? "1" : "0"));
  $("f-looks-btn").onclick = () => {
    const v = $("f-looks-add").value;
    if (!v || looks.some((x) => x.look === v)) return;
    ensureSetList();
    looks.push({ look: v, sets: [] }); $("f-looks-on").checked = true; remember("replace-looks-on", "1"); syncRules(); remember("replace-looks", JSON.stringify(looks));
    plan = null; $("force-out").replaceChildren(); renderLooks(); syncForce();
  };
  for (const r of ["avoid", "looks"]) $(`f-${r}-on`).addEventListener("input", syncRules);
  syncRules(); renderAvoid(); renderLooks(); renderRank(); syncForce();
}
