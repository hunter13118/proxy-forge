// IV. The Press: a to-scale first sheet (front, or the back page as it will print), counts, and the exports.
import { $, S, h, pic, setSrc, saveAs, on, ck, api } from "./core.js";
import { kindOf } from "./gallery.js";
import { wireDuplex, opts, syncDuplex, download, onDuplexChange, layout } from "./duplex.js";
import { livePairs } from "./sideboard.js";

const BASIC = /^(snow-covered )?(plains|island|swamp|mountain|forest)$|^wastes$/i;
const isBasic = (u) => BASIC.test(u.name) || /^Basic/.test(u.type_line || "");
let side = "front";

// How many cards fit and how they sit is the server's call (/api/layout, the same function the PDF uses), so the preview never disagrees with the sheet.
const layouts = new Map();
const PAPER_MM = { letter: [215.9, 279.4], a4: [210, 297] };
async function getLayout(paper, gap, die) {
  const key = `${paper}:${gap}:${die}`;
  if (!layouts.has(key)) {
    try { layouts.set(key, await api(`/api/layout?paper=${paper}&gap=${gap}&die=${die}`)); }
    catch (_) { return { cols: 3, rows: 3, turned: false, per_page: 9, page_mm: PAPER_MM[paper], card_mm: [63, 88], room_mm: [5, 5, 5, 5], gap_mm: gap, gap_y_mm: gap }; }       // server not answering: the plain 3 x 3
  }
  return layouts.get(key);
}
let renderSeq = 0;

// A card as it prints, front or back. Each side of its picture runs past the cut by the amount the server works out (export.py `_bleed_amounts`): the full bleed (up to what the
// printer reaches) on the outside of the block, half the gap or less toward a neighbour across white space, nothing where cards touch. `amounts` are px of the card picture
// (750 wide); `angle` is the PIL rotation (counter-clockwise degrees) the PDF gives this picture; `turned` means the card lies on its side (1050 x 750); `cuts` draws the cut line.
const reflect = (v, n) => (v < 0 ? -v - 1 : v >= n ? 2 * n - 1 - v : v);   // mirror a coordinate that falls outside the card back across its edge

// The colour of a picture's outermost edge on one side when it is plain (a solid border), else null: the outer 6 px, the corners (40 px) left out, colours within a spread of 10.
function edgeColour(d, w, h, side) {
  const k = 6, m = 40;
  const [x0, y0, x1, y1] = { left: [0, m, k, h - m], right: [w - k, m, w, h - m], top: [m, 0, w - m, k], bottom: [m, h - k, w - m, h] }[side];
  const n = (x1 - x0) * (y1 - y0), sum = [0, 0, 0], sq = [0, 0, 0];
  for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) for (let c = 0; c < 3; c++) { const v = d[(y * w + x) * 4 + c]; sum[c] += v; sq[c] += v * v; }
  const mean = sum.map((s) => s / n), sd = sq.map((s, c) => Math.sqrt(Math.max(s / n - mean[c] * mean[c], 0)));
  return Math.max(...sd) <= 10 ? mean.map(Math.round) : null;
}

function bledCard(src, amounts, angle, turned, cuts, alt) {
  const bw = turned ? 1050 : 750, bh = turned ? 750 : 1050;
  const [l, t, r, b] = amounts;
  const W = bw + l + r, H = bh + t + b;
  const wrap = document.createElement("div");
  wrap.className = "bcell";
  wrap.style.aspectRatio = `${bw} / ${bh}`;
  const cv = document.createElement("canvas");
  cv.width = W; cv.height = H;
  cv.style.width = `${(W / bw) * 100}%`;                           // the card keeps its cell; the bleed hangs out past it into the margin or the gap
  cv.style.left = `${(-l / bw) * 100}%`;
  cv.style.top = `${(-t / bh) * 100}%`;
  cv.setAttribute("role", "img");
  cv.setAttribute("aria-label", alt || "");
  wrap.append(cv);
  const im = new Image();
  im.onload = () => {
    const base = document.createElement("canvas");
    base.width = bw; base.height = bh;
    const bc = base.getContext("2d");
    bc.translate(bw / 2, bh / 2);
    if (angle) bc.rotate((-angle * Math.PI) / 180);                  // canvas turns clockwise, PIL counter-clockwise
    bc.drawImage(im, -375, -525, 750, 1050);
    const src8 = bc.getImageData(0, 0, bw, bh).data;
    const ctx = cv.getContext("2d");
    const out = ctx.createImageData(W, H), od = out.data;
    // an outer edge that is a plain border is carried on as that colour (export.py `edge_colour`); anything else is mirrored
    const cl = l ? edgeColour(src8, bw, bh, "left") : null, cr = r ? edgeColour(src8, bw, bh, "right") : null;
    const ct = t ? edgeColour(src8, bw, bh, "top") : null, cb = b ? edgeColour(src8, bw, bh, "bottom") : null;
    for (let y = 0; y < H; y++) {
      const cy = reflect(y - t, bh), inT = y < t, inB = y >= t + bh;
      for (let x = 0; x < W; x++) {
        const cx = reflect(x - l, bw), inL = x < l, inR = x >= l + bw;
        const oi = (y * W + x) * 4;
        let solid = null;
        if ((inL || inR) && (inT || inB)) { const sx = inL ? cl : cr, sy = inT ? ct : cb; if (sx && sy) solid = sy; }   // a corner is solid only when both its sides are
        else if (inL) solid = cl; else if (inR) solid = cr; else if (inT) solid = ct; else if (inB) solid = cb;
        if (solid) { od[oi] = solid[0]; od[oi + 1] = solid[1]; od[oi + 2] = solid[2]; od[oi + 3] = 255; continue; }
        const si = (cy * bw + cx) * 4;
        od[oi] = src8[si]; od[oi + 1] = src8[si + 1]; od[oi + 2] = src8[si + 2]; od[oi + 3] = 255;
      }
    }
    ctx.putImageData(out, 0, 0);
    if (cuts) {
      ctx.setLineDash([10, 7]); ctx.lineWidth = 3; ctx.strokeStyle = "rgba(0,0,0,.6)";
      ctx.strokeRect(l + 1.5, t + 1.5, bw - 3, bh - 3);             // the cut line
    }
  };
  setSrc(im, src);                                                  // through the tunnel the picture is fetched with the sign-in token (a bare img src carries none)
  return wrap;
}

const backCfg = () => { const c = { mode: "none", dfc: true, ...((S.deck && S.deck.back) || {}) }; return c.split ? { ...c, dfc: false } : c; };      // the split setting ends dfc
const duplexOn = () => opts().mode !== "none";

// What prints, one entry per sheet slot: [key, unit, the card on its back or null]. A sideboard pair is one slot (Press needs two-sided printing on for that: otherwise every card prints on its own).
// Mirrors Engine.print_pairs.
function cards() {
  const d = S.deck; if (!d) return [];
  const skip = $("skip-basics").checked, copies = $("p-copies").checked, dfc = backCfg().dfc && duplexOn(), out = [];
  const sleeves = new Map(), onBack = new Map();
  if (duplexOn()) for (const p of livePairs(d, copies, backCfg().dfc)) { if (skip && (isBasic(d.units[p.front]) || isBasic(d.units[p.back]))) continue; sleeves.set(p.front, p); onBack.set(p.back, p.n); }
  for (const k of d.order) {
    const u = d.units[k];
    if (skip && isBasic(u)) continue;
    if (dfc && (u.faces || 1) > 1 && u.face === 1 && d.order.includes(k.replace(/-1$/, "-0"))) continue;       // printed as the back of its front face
    let left = copies ? u.copies : 1;
    if (sleeves.has(k)) { const p = sleeves.get(k); for (let i = 0; i < p.n; i++) out.push([k, u, p.back]); left -= p.n; }
    else if (onBack.has(k)) left -= onBack.get(k);
    for (let i = 0; i < left; i++) out.push([k, u, null]);
  }
  return out;
}

const cardUrl = (k, u) => `/api/decks/${S.deck.id}/cards/${ck(k)}.jpg?v=${encodeURIComponent((u.printing && u.printing.id) || u.art)}`;

function backOf(k, u, onBack) {
  const d = S.deck, c = backCfg();
  if (onBack) return cardUrl(onBack, d.units[onBack]);                                          // a sideboard card on the back of this one
  if (c.dfc && (u.faces || 1) > 1 && u.face === 0 && d.units[k.replace(/-0$/, "-1")]) return `/api/decks/${d.id}/cards/${ck(k.replace(/-0$/, "-1"))}.jpg`;
  return c.mode !== "none" ? `/api/decks/${d.id}/back.jpg?v=${encodeURIComponent(c.mode + (c.funny || "") + (c.art || ""))}` : null;
}

export async function renderPress() {
  const mine = ++renderSeq;
  const paper = $("p-paper").value, L = layout();
  $("sheet").classList.toggle("letter", paper === "letter");        // the paper's shape does not wait for the layout to come back
  const lay = await getLayout(paper, L.gap, L.die);
  if (mine !== renderSeq) return;                                   // a newer render started while the layout was coming
  const d = S.deck, list = cards();
  const sheet = $("sheet"), o = opts();
  sheet.classList.toggle("letter", paper === "letter");
  // true scale: the card is 63 x 88 mm (or lying down), the gap is in mm, the sheet is the paper (percentages of the sheet's own width and height)
  const [pw, ph] = lay.page_mm, [cw, ch] = lay.card_mm, { cols, rows, turned } = lay;
  sheet.style.gridTemplateColumns = `repeat(${cols}, ${(cw / pw) * 100}%)`;
  sheet.style.columnGap = `${(lay.gap_mm / pw) * 100}%`;                 // the server's gaps: a die has one across and another down
  sheet.style.rowGap = `${(lay.gap_y_mm / ph) * 100}%`;
  const pxPerMm = 750 / Math.min(cw, ch);
  for (const b of ["p-pdf", "p-zip", "p-shop"]) $(b).disabled = !list.length;
  const hasBacks = duplexOn() && list.some(([k, u, ob]) => backOf(k, u, ob));
  $("sheet-side").hidden = !duplexOn();
  if (!duplexOn()) side = "front";
  $("sheet-side").textContent = side === "front" ? "Show the back page" : "Show the front page";
  sheet.classList.toggle("flipshort", side === "back" && o.flip === "short");
  sheet.classList.toggle("nocuts", !L.marks);
  const first = list.slice(0, lay.per_page);
  const blank = () => h("div", { class: "blank-slot", style: turned ? "aspect-ratio: 88 / 63" : "" });
  // how far each side of the picture in slot m (on this page) runs past its cut: outside the block capped by what the printer reaches, toward a neighbour half the gap, touching none
  const slotBleed = (m) => {
    const mr = Math.floor(m / cols), mc = m % cols;
    const edge = (outer, i, gap) => Math.round((outer ? Math.min(L.bleed, lay.room_mm[i]) : Math.min(L.bleed, gap / 2)) * pxPerMm);
    return [edge(mc === 0, 0, lay.gap_mm), edge(mr === 0, 1, lay.gap_y_mm), edge(mc === cols - 1, 2, lay.gap_mm), edge(mr === rows - 1, 3, lay.gap_y_mm)];
  };
  let cells;
  if (side === "front" || !d) cells = first.map(([k, u], n) => bledCard(cardUrl(k, u), slotBleed(n), turned ? 90 : 0, turned, L.marks, u.name));
  else {
    const slots = Array(cols * rows).fill(null);                    // the back page, as it prints: each back in its mirrored slot
    const angle = o.flip === "long" ? (turned ? 270 : 0) : (turned ? 90 : 180);
    first.forEach(([k, u, ob], n) => {
      const r = Math.floor(n / cols), c = n % cols;
      const m = o.flip === "long" ? r * cols + (cols - 1 - c) : (rows - 1 - r) * cols + c;
      const src = backOf(k, u, ob);
      slots[m] = src ? bledCard(src, slotBleed(m), angle, turned, L.marks, "back of " + u.name) : blank();
    });
    cells = slots.map((x) => x || blank());
  }
  sheet.replaceChildren(...cells);
  const fb = d ? d.order.filter((k) => kindOf(d.units[k]) === "fallback").length : 0, ai = d ? d.order.filter((k) => kindOf(d.units[k]) === "ai").length : 0;
  const [rl, rt, rr, rb] = lay.room_mm, capH = Math.min(rl, rr), capV = Math.min(rt, rb);                // outside bleed the printer can reach
  const capNote = L.bleed ? [capH < L.bleed - 0.05 ? `${capH.toFixed(1)} mm left and right` : "", capV < L.bleed - 0.05 ? `${capV.toFixed(1)} mm top and bottom` : ""].filter(Boolean).join(", ") : "";
  const cutsNote = L.die ? " The die cuts every card out of the sheet: line it up with the cards." : L.marks ? " Dashed lines are cuts." : "", bleedNote = L.bleed ? " The picture past the cuts is the bleed: on the outside of the sheet, and in any gap." : "";
  $("sheet-cap").textContent = !list.length ? "" : side === "front" ? `The first sheet, to scale (${lay.per_page} cards a sheet).${cutsNote}${bleedNote}`
    : `The back of the first sheet, as it prints (${o.flip === "long" ? "columns" : "rows"} mirrored so each back lands behind its front).${cutsNote}${bleedNote}`
      + (capNote ? ` The printer cannot reach further out, so the outside bleed is limited to ${capNote}.` : "") + (hasBacks || side === "front" ? "" : " No back chosen yet: pick one in the Art step.");
  const sheets = Math.ceil(list.length / lay.per_page);
  const notes = [];
  if (fb || ai) notes.push(h("small", {}, [fb ? `${fb} still amber (not in the chosen sets)` : "", ai ? `${ai} drawn with AI` : ""].filter(Boolean).join(" · ")));
  const slv = list.filter((c) => c[2]).length, sbPairs = d ? livePairs(d, $("p-copies").checked, backCfg().dfc).length : 0;
  if (slv) notes.push(h("small", { class: "sbp" }, `${slv} two-sided sideboard card/token${slv === 1 ? "" : "s"}, one slot each`));
  else if (sbPairs && !duplexOn()) notes.push(h("small", { class: "sbp" }, "Cards are paired back to back, but two-sided printing is off: each prints on its own. Turn it on under Two-sided printing."));
  if (duplexOn() && !hasBacks) notes.push(h("small", {}, "Two-sided is on but this deck has no back yet: choose one under Source → Card backs."));
  $("press-count").replaceChildren(list.length ? `${sheets} ${o.mode === "none" ? "sheets" : `sheets, ${sheets * 2} pages`} · ${list.length} cards` : "No cards yet", ...notes);
}

export function wirePress() {
  const q = () => `copies=${$("p-copies").checked}`;
  $("p-pdf").onclick = () => download();
  $("p-zip").onclick = () => saveAs(`/api/decks/${S.deck.id}/export.zip?${q()}`, `${S.deck.name}.zip`);
  $("p-shop").onclick = () => saveAs(`/api/decks/${S.deck.id}/export.zip?${q()}&bleed=true`, `${S.deck.name}-print-shop.zip`);
  for (const id of ["p-paper", "p-copies", "skip-basics"]) $(id).onchange = renderPress;
  $("sheet-side").onclick = () => { side = side === "front" ? "back" : "front"; renderPress(); };
  wireDuplex();
  onDuplexChange(renderPress);
  on("deck", renderPress);
}
