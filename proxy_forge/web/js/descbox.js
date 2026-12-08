// The description box (the rules text box) of tokens and AI-art cards: as tall as its text (the default: no text, no box; one line, a thin box), a height of your own, or the template's own
// box. One control, used twice: in the Source step for the whole deck, and in the Loupe for one card (which may follow the deck instead).
import { $, S, h, api, pic, fail, follow, emit, on, debounce } from "./core.js";

const MAX = 420;

// value: {mode, height} or null; inherit: a card may follow the deck; onChange({mode, height?}) is called when it is changed (the slider waits for a pause)
export function boxControl({ value, inherit, onChange }) {
  const mode0 = value ? value.mode : (inherit ? "deck" : "fit");
  const opts = [...(inherit ? [["deck", "Same as the deck"]] : []), ["fit", "Fit to the text"], ["custom", "A height I choose"], ["template", "The template's size"]];
  const sel = h("select", { "aria-label": "Description box size" }, opts.map(([v, l]) => h("option", { value: v, selected: v === mode0 }, l)));
  const range = h("input", { type: "range", min: 0, max: MAX, step: 4, value: value && value.height != null ? value.height : 120, "aria-label": "Description box height" });
  const out = h("span", { class: "mute db-val" });
  const row = h("div", { class: "db-range" }, range, out);
  const show = () => { row.hidden = sel.value !== "custom"; out.textContent = +range.value === 0 ? "no box" : range.value + " px"; };
  const send = () => onChange(sel.value === "custom" ? { mode: "custom", height: +range.value } : { mode: sel.value });
  const later = debounce(send, 450);
  sel.onchange = () => { show(); send(); };
  range.oninput = () => { show(); later(); };
  show();
  return h("div", { class: "db" }, sel, row);
}

let shownSig = "";
function renderDeckBox() {
  const d = S.deck, host = $("db-deck");
  if (!host) return;
  const sig = d ? d.id + JSON.stringify(d.desc_box || null) : "";
  if (sig === shownSig) return;
  shownSig = sig;
  if (!d) { host.replaceChildren(); return; }
  host.replaceChildren(boxControl({ value: d.desc_box || null, inherit: false, onChange: async (box) => {
    try {
      const r = await api(`/api/decks/${d.id}`, { method: "PATCH", json: { desc_box: box } });
      d.desc_box = box; shownSig = d.id + JSON.stringify(box);
      follow(r.job, () => emit("deck", S.deck));
    } catch (e) { fail(e); }
  } }));
}

// The token frame: which border tokens wear (a printed token's black, white or silver border, borderless), or the deck's own template.
let frames = null, shownFrame = "";
async function renderTokenFrame() {
  const d = S.deck, host = $("tf-deck");
  if (!host) return;
  const sig = d ? d.id + "|" + (d.token_frame || "black") : "";
  if (sig === shownFrame) return;
  shownFrame = sig;
  if (!d) { host.replaceChildren(); return; }
  if (!frames) { try { frames = await api("/api/token-frames"); } catch (_) { return; } }
  const now = d.token_frame || "black";
  host.replaceChildren(...frames.map((f) => h("button", { class: "tf-tile" + (f.id === now ? " on" : ""), "aria-pressed": f.id === now ? "true" : "false", title: f.label, onclick: async () => {
    try {
      const r = await api(`/api/decks/${d.id}`, { method: "PATCH", json: { token_frame: f.id } });
      d.token_frame = f.id; shownFrame = ""; renderTokenFrame();
      follow(r.job, () => emit("deck", S.deck));
    } catch (e) { fail(e); }
  } }, f.id === "deck" ? h("div", { class: "tf-none" }, "Deck template") : pic(`/api/token-frames/${f.id}/preview.jpg`, { alt: "" }), h("span", {}, f.label))));
}

export function wireDescBox() {
  on("deck", () => { renderDeckBox(); renderTokenFrame(); });
  renderDeckBox(); renderTokenFrame();
}
