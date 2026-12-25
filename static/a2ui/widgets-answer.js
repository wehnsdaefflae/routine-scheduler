// The ANSWER-HOST catalog: what this console's own ask surfaces are made of and the Basic Catalog cannot
// express. Its rows, stacks and lines wear the console's own classes, so an ask drawn through a surface
// keeps the console's layout; the class always comes from a table here, never from the surface.
//
// These widgets only draw. None fetches, none posts, and none knows what a question is.

import { A2uiRenderError, registerCatalog } from "./render.js";
import { callBasicFunction } from "./functions.js";

//: Not `SCHEDULER_CATALOG_ID`: that catalog is published to agents, and `HostSlot` mounts a node of the
//: console's own DOM, which no agent may name. Nothing serves this id to a model.
export const ANSWER_HOST_CATALOG_ID =
  "https://routine-scheduler.local/a2ui/v1_0/catalogs/answer-host/catalog.json";

//: The host nodes a surface may mount, by the key `hostSlot` returned. Keyed per NODE, because two forms
//: for one decision can stand on one page.
const SLOTS = new Map();
let slots = 0;

//: Lend `node` to surfaces and return the key a `HostSlot` names it by. The WeakRef keeps the table from
//: being what holds a dropped form's field alive.
export function hostSlot(node) {
  slots += 1;
  const key = `host-${slots}`;
  SLOTS.set(key, new WeakRef(node));
  return key;
}

//: Forget a slot. A host finished with its surface calls it.
export function dropSlot(key) {
  SLOTS.delete(String(key));
}

//: The node a key names, or null when no host provided it or it has been collected.
export function slotNode(key) {
  return SLOTS.get(String(key))?.deref() ?? null;
}

//: ConsoleRow `variant` → the console's row classes; an unknown one draws a plain row. `note` is the dashed
//: band a flow is stated in, and the row IS the band, because `.flow-note > pre.doc` sizes a direct child.
const ROW_CLASSES = {
  answer: "row mt",
  options: "row mt answer-opts",
  access: "row mt",
  bare: "row",
  note: "flow-note",
  noteSpaced: "flow-note mt",
};

//: ConsoleStack `variant` → the class of a block container.
const STACK_CLASSES = { plain: "", spaced: "mt", note: "small faint" };

//: ConsoleText `variant` → [tag, class, margin below]. A `label` stands over the block it introduces.
const TEXT_TAGS = {
  inline: ["span", "", ""],
  note: ["div", "small faint", ""],
  label: ["div", "small", "4px"],
};

//: What an ActionButton MEANS → how it paints. A surface names the meaning, never the look:
//:   commit    — the one act of its band, and the only coloured one
//:   choice    — one of several equivalent picks
//:   alternate — an act beside the commit
//:   dismiss   — backing out of what the band opened, changing nothing
const BUTTON_ROLES = { commit: "primary", choice: "", alternate: "", dismiss: "" };

//: How much room the band gives the button: `compact` is for a control inside a card's own row.
const BUTTON_DENSITY = { regular: "", compact: "small" };

//: The class string for one role at one density. An unknown name, or a missing role, is refused: every
//: caller is the console's own, so it is a defect in a surface and not a look to fall back from.
function buttonClass(role, density = "regular") {
  const given = { role, density };
  for (const [name, table] of [["role", BUTTON_ROLES], ["density", BUTTON_DENSITY]]) {
    if (!Object.hasOwn(table, given[name])) {
      throw new A2uiRenderError(
        `ActionButton ${name} ${JSON.stringify(given[name] ?? null)} is not one of `
        + Object.keys(table).join(", "), "UNKNOWN_BUTTON_ROLE");
    }
  }
  return ["btn", BUTTON_DENSITY[density], BUTTON_ROLES[role]].filter(Boolean).join(" ");
}

const ANSWER_WIDGETS = {
  //: The host's own node, returned AS ITSELF on every paint: it is moved, never rebuilt, so its value, its
  //: listeners and its attributes outlive a repaint.
  HostSlot: (component) => {
    const node = slotNode(component.slot);
    if (!node) throw new A2uiRenderError(`no host node for slot "${component.slot}"`, "MISSING_SLOT");
    return node;
  },

  ConsoleRow: (component, api) => {
    const node = api.el("div", ROW_CLASSES[component.variant] ?? ROW_CLASSES.bare);
    node.append(...api.children());
    return node;
  },

  //: A button that can be locked and can carry a tooltip. `disabled` is Dynamic, so the host locks every
  //: control of a surface by writing one path.
  ActionButton: (component, api) => {
    const node = api.el("button", buttonClass(component.role, component.density ?? undefined));
    node.type = "button";
    node.textContent = api.text("label");
    const help = api.text("help");
    if (help) node.title = help;
    if (api.bool("disabled")) node.disabled = true;
    node.addEventListener("click", () => api.act());
    return node;
  },

  //: One grant-entity id: a token to match against a config line, so monospace and inline.
  CodeText: (component, api) => {
    const node = api.el("code", "small");
    node.textContent = api.text("text");
    return node;
  },

  //: Block flow, where the Basic `Column` is a flex column with a gap: the parts carry their own margins,
  //: as every panel of the console does.
  ConsoleStack: (component, api) => {
    const node = api.el("div", STACK_CLASSES[component.variant] ?? STACK_CLASSES.plain);
    node.append(...api.children());
    return node;
  },

  //: One line of prose that takes its size and colour from the band it sits in, where the Basic `Text` is a
  //: block with a type scale of its own.
  ConsoleText: (component, api) => {
    const [tag, className, below] = TEXT_TAGS[component.variant] ?? TEXT_TAGS.inline;
    const node = api.el(tag, className);
    if (below) node.style.marginBottom = below;
    node.textContent = api.text("text");
    return node;
  },

  //: A block of literal text, such as a config patch, wrapped so it reads in a phone-width column.
  CodeBlock: (component, api) => {
    const node = api.el("pre", "doc");
    node.style.margin = "0 0 6px";
    node.style.whiteSpace = "pre-wrap";
    node.textContent = api.text("text");
    return node;
  },

  //: A line of hint prose with its own tooltip.
  HintText: (component, api) => {
    const node = api.el("div", `faint small${component.spaced === false ? "" : " mt"}`);
    node.textContent = api.text("text");
    const help = api.text("help");
    if (help) node.title = help;
    return node;
  },
};

registerCatalog(ANSWER_HOST_CATALOG_ID, { ...ANSWER_WIDGETS, "@functions": callBasicFunction });
