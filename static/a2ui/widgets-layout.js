// The Basic Catalog's twelve display and layout components: Text · Image · Icon · Video · AudioPlayer ·
// Divider, each a leaf, and Row · Column · List · Card · Tabs · Modal, each holding children. None of them
// writes the data model or sends anything.

import { registerCatalog, BASIC_CATALOG_ID } from "./render.js";
import { callBasicFunction } from "./functions.js";
import { asText } from "./surface.js";

//: `justify` and `align` as the catalog spells them → the flex values. Anything else is dropped, never
//: passed into a style attribute.
const JUSTIFY = {
  start: "flex-start", center: "center", end: "flex-end",
  spaceBetween: "space-between", spaceAround: "space-around", spaceEvenly: "space-evenly",
};
const ALIGN = { start: "flex-start", center: "center", end: "flex-end", stretch: "stretch" };

//: A flex container of the component's children: Row, Column and List differ only in direction.
function flex(component, api, direction, className) {
  const node = api.el("div", className);
  node.style.display = "flex";
  node.style.flexDirection = direction;
  if (JUSTIFY[component.justify]) node.style.justifyContent = JUSTIFY[component.justify];
  if (ALIGN[component.align]) node.style.alignItems = ALIGN[component.align];
  node.append(...api.children());
  return node;
}

const LAYOUT_WIDGETS = {
  Text: (component, api) => {
    const node = api.el("div", `a2-text a2-text-${component.variant ?? "body"}`);
    node.textContent = api.text("text");
    return node;
  },

  //: `alt` is always set: empty says "decorative", and a missing one says nothing.
  Image: (component, api) => {
    const node = api.el("img", `a2-image a2-fit-${component.fit ?? "contain"}`);
    node.src = api.text("url");
    node.alt = api.text("description");
    if (component.variant) node.classList.add(`a2-image-${component.variant}`);
    return node;
  },

  //: An icon by its name in the catalog's set, hidden from a screen reader.
  Icon: (component, api) => {
    const node = api.el("span", "a2-icon");
    node.dataset.icon = String(component.name ?? "");
    node.setAttribute("aria-hidden", "true");
    return node;
  },

  //: Video and audio always carry `controls`: a surface may not take away the user's ability to pause.
  Video: (component, api) => {
    const node = api.el("video", "a2-video");
    node.src = api.text("url");
    const poster = api.text("posterUrl");
    if (poster) node.poster = poster;
    node.controls = true;
    return node;
  },

  AudioPlayer: (component, api) => {
    const node = api.el("audio", "a2-audio");
    node.src = api.text("url");
    node.controls = true;
    const described = api.text("description");
    if (described) node.setAttribute("aria-label", described);
    return node;
  },

  Divider: (component, api) => api.el(
    "div", `a2-divider a2-divider-${component.axis === "vertical" ? "vertical" : "horizontal"}`),

  Row: (component, api) => flex(component, api, "row", "a2-row"),
  Column: (component, api) => flex(component, api, "column", "a2-column"),

  List: (component, api) => flex(
    component, api, component.direction === "horizontal" ? "row" : "column", "a2-list"),

  //: A card around ONE child.
  Card: (component, api) => {
    const node = api.el("div", "a2-card");
    const child = api.child("child");
    if (child) node.append(child);
    return node;
  },

  //: Tabs of `{title, child}`. Which one is open is the renderer's own state, since the catalog gives it no
  //: data path. The arrow keys move the focus with the selection, as the ARIA tabs pattern asks.
  Tabs: (component, api) => {
    const tabs = Array.isArray(component.tabs) ? component.tabs : [];
    const node = api.el("div", "a2-tabs");
    const strip = api.el("div", "a2-tabstrip");
    strip.setAttribute("role", "tablist");
    const panel = api.el("div", "a2-tabpanel");
    panel.setAttribute("role", "tabpanel");

    const show = (index) => {
      const selected = Math.max(0, Math.min(index, tabs.length - 1));
      api.memory.selected = selected;
      panel.textContent = "";
      for (const [i, button] of [...strip.children].entries()) {
        const current = i === selected;
        button.setAttribute("aria-selected", current ? "true" : "false");
        button.tabIndex = current ? 0 : -1;
        button.classList.toggle("a2-tab-on", current);
      }
      const tab = tabs[selected];
      if (!tab) return;
      panel.setAttribute("aria-label", asText(api.resolve(tab.title)));
      if (tab.child !== undefined) panel.append(api.drawChild(tab.child));
    };
    const step = (by) => {
      show(api.memory.selected + by);
      strip.children[api.memory.selected]?.focus();
    };

    for (const [index, tab] of tabs.entries()) {
      const button = api.el("button", "a2-tab");
      button.type = "button";
      button.setAttribute("role", "tab");
      button.textContent = asText(api.resolve(tab.title));
      button.addEventListener("click", () => show(index));
      button.addEventListener("keydown", (event) => {
        if (event.key === "ArrowRight") step(1);
        if (event.key === "ArrowLeft") step(-1);
      });
      strip.append(button);
    }
    node.append(strip, panel);
    show(api.memory.selected ?? 0);
    return node;
  },

  //: A TRIGGER on the page and CONTENT in a `<dialog>`, whose `showModal` brings the focus trap and the
  //: Escape key. A repaint draws a new dialog, so one that was open is opened again.
  Modal: (component, api) => {
    const node = api.el("div", "a2-modal");
    const dialog = api.el("dialog", "a2-dialog");
    const content = api.child("content");
    if (content) dialog.append(content);
    const close = api.el("button", "a2-dialog-close");
    close.type = "button";
    close.textContent = "Close";
    close.addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => { api.memory.open = false; });
    dialog.append(close);
    const open = () => {
      dialog.showModal();
      api.memory.open = true;
    };
    const trigger = api.child("trigger");
    if (trigger) {
      const opener = api.el("span", "a2-modal-trigger");
      opener.append(trigger);
      opener.addEventListener("click", open);
      node.append(opener);
    }
    node.append(dialog);
    if (api.memory.open) api.afterPaint(() => { if (dialog.isConnected) open(); });
    return node;
  },
};

registerCatalog(BASIC_CATALOG_ID, { ...LAYOUT_WIDGETS, "@functions": callBasicFunction });
