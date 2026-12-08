// Ready-made camera and picture tags (zoom, angle, where they look, lens, light, scene, colour): chips that are switched on and off. In a group marked "pick one" a chip replaces the others.
// One control, used twice: in the Forge door for the style (every card), and in the Loupe for one card (which may follow the style instead).
import { h, api } from "./core.js";

let catalog = null;
async function loadShots() {
  if (!catalog) catalog = await api("/api/shots");
  return catalog;
}

// value: the ids that are on; onChange(ids) is called with the new list; readonly shows them without letting them be changed
export async function shotsControl({ value, onChange, readonly = false }) {
  const cat = await loadShots();
  let on = [...(value || [])];
  const root = h("div", { class: "shots" + (readonly ? " ro" : "") });
  const toggle = (g, i) => {
    if (on.includes(i.id)) on = on.filter((x) => x !== i.id);
    else on = [...(g.one ? on.filter((x) => !g.items.some((y) => y.id === x)) : on), i.id];
    draw();
    onChange(on);
  };
  const draw = () => root.replaceChildren(...cat.map((g) => h("div", { class: "shot-group" },
    h("span", { class: "shot-label" }, g.label, g.one ? h("small", { class: "mute" }, " pick one") : null),
    h("div", { class: "shot-chips" }, g.items.map((i) => h("button", { type: "button", class: "chip" + (on.includes(i.id) ? " on" : ""), title: i.tags, "aria-pressed": on.includes(i.id) ? "true" : "false",
      disabled: readonly, onclick: () => toggle(g, i) }, i.label))))));
  draw();
  return root;
}
