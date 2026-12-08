// Framing an AI picture on the card itself. The card without its picture (frame, plates, text) is laid over the picture, so what you drag is the card you will print: drag the card to move
// the picture under the frame, scroll or use the slider to zoom. The card is saved a moment after you stop. The maths is the server's (render.crop_to): x and y place the window in the room
// the picture leaves it, zoom 1 just fills the window.
import { h, api, pic, debounce, fail } from "./core.js";

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

// host: the element over the card image to build the live card in; info: {window, rect, card, source, crop, own, max_zoom}; save(crop | {}) stores it. Returns the controls (slider, reset)
// and `stop()`, which empties the host.
export function liveCrop({ host, did, key, art, overlay, info, save }) {
  const [W, H] = info.window, [rx, ry] = info.rect, [cw, ch] = info.card, [sw, sh] = info.source, maxZoom = info.max_zoom || 6;
  const c = { ...info.crop };
  const base = `/api/decks/${did}/units/${encodeURIComponent(key)}`;
  const img = pic(`${base}/art.jpg?v=${encodeURIComponent(art)}`, { alt: "", draggable: "false" });
  const win = h("div", { class: "live-win", style: `left:${rx / cw * 100}%;top:${ry / ch * 100}%;width:${W / cw * 100}%;height:${H / ch * 100}%` }, img);
  const over = pic(`${base}/overlay.png?v=${encodeURIComponent(overlay)}`, { alt: "", draggable: "false", class: "live-ov" });
  host.replaceChildren(win, over);
  host.hidden = false;

  const slider = h("input", { type: "range", min: 1, max: maxZoom, step: 0.05, value: c.zoom, "aria-label": "Zoom" });
  const out = h("span", { class: "mute crop-val" });
  const reset = h("button", { type: "button", class: "ghost", disabled: !info.own, title: "Back to showing the whole picture" }, "Reset");
  const later = debounce(async () => { try { await save({ ...c }); reset.disabled = false; } catch (e) { fail(e); } }, 450);

  const scale = () => Math.max(W / sw, H / sh) * c.zoom;                          // picture pixels -> card pixels
  const geom = () => {                                                              // in card pixels
    const iw = sw * scale(), ih = sh * scale();
    return { iw, ih, tx: Math.max(0, iw - W), ty: Math.max(0, ih - H) };
  };
  const place = () => {
    const g = geom();
    img.style.width = g.iw / W * 100 + "%"; img.style.height = g.ih / H * 100 + "%";
    img.style.left = -g.tx * c.x / W * 100 + "%"; img.style.top = -g.ty * c.y / H * 100 + "%";
    slider.value = c.zoom; out.textContent = c.zoom.toFixed(2) + "×";
  };
  const setZoom = (z) => {                                                          // around the middle of what is in the window now
    const g = geom(), mx = (g.tx * c.x + W / 2) / g.iw, my = (g.ty * c.y + H / 2) / g.ih;
    c.zoom = clamp(z, 1, maxZoom);
    const n = geom();
    c.x = n.tx > 0 ? clamp((mx * n.iw - W / 2) / n.tx, 0, 1) : 0.5;
    c.y = n.ty > 0 ? clamp((my * n.ih - H / 2) / n.ty, 0, 1) : 0.5;
    place(); later();
  };

  let drag = null;
  const px = () => host.clientWidth / cw;                                           // css pixels per card pixel
  host.onpointerdown = (e) => { drag = { x: e.clientX, y: e.clientY, cx: c.x, cy: c.y }; host.setPointerCapture(e.pointerId); host.classList.add("grab"); };
  host.onpointermove = (e) => {
    if (!drag) return;
    const g = geom(), k = px();
    if (g.tx > 0) c.x = clamp(drag.cx - (e.clientX - drag.x) / k / g.tx, 0, 1);
    if (g.ty > 0) c.y = clamp(drag.cy - (e.clientY - drag.y) / k / g.ty, 0, 1);
    place();
  };
  const end = () => { if (drag) { drag = null; host.classList.remove("grab"); later(); } };
  host.onpointerup = end; host.onpointercancel = end;
  host.onwheel = (e) => { e.preventDefault(); setZoom(c.zoom * (e.deltaY < 0 ? 1.1 : 1 / 1.1)); };
  slider.addEventListener("input", () => setZoom(parseFloat(slider.value)));
  reset.onclick = async () => {
    try { await save({}); } catch (e) { return fail(e); }
    c.x = 0.5; c.y = 0.3; c.zoom = 1; reset.disabled = true; place();
  };
  place();
  const stop = () => { host.hidden = true; host.replaceChildren(); host.onpointerdown = host.onpointermove = host.onpointerup = host.onpointercancel = host.onwheel = null; };
  return { controls: h("div", { class: "crop" }, h("div", { class: "row crop-bar" }, h("label", {}, "Zoom"), slider, out, reset),
    h("p", { class: "mute crop-hint" }, "Drag the card to move its picture, scroll or use the slider to zoom. A new picture starts framed afresh.")), stop };
}

export async function loadFrame(did, key) {
  return api(`/api/decks/${did}/units/${encodeURIComponent(key)}/frame`);
}
