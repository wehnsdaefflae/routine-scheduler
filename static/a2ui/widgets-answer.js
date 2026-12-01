// The ANSWER-HOST catalog's widgets — D321 step 1, the components the console's own ask surfaces
// are made of and the Basic Catalog has no equivalent for.
//
// Until this module, the renderer had exactly one registry: everything drawable was Basic
// Catalog. Mixable catalogs are the mechanism the whole campaign rests on — a component rides a
// Basic surface by naming itself on `@catalogId` — and this is the first registry that proves it
// end to end, so the console's own vocabulary lives beside the protocol's rather than as special
// cases inside a renderer that must stay catalog-agnostic.
//
// WHY THESE FOUR, each for a thing the Basic Catalog cannot express:
//
// - HOST SLOT. A2UI's own inputs are DRAWN BY THE RENDERER, and the renderer repaints a whole
//   surface on every write — so a two-way-bound `TextField` is a NEW element after each
//   keystroke. The console's answer field cannot be: its identity is the contract six surfaces
//   read (focus order, `data-persist` draft key, the caret, the host's own extra controls). A
//   HostSlot returns the SAME node the host owns on every paint; re-appending a live element
//   moves it rather than rebuilding it, so its value, its listeners and its attributes survive a
//   repaint the protocol causes. This is the component that lets a surface hold something the
//   agent did not draw.
// - CONSOLE ROW. The Basic `Row` is a bare flex container, and this console's answer layout is
//   its own stylesheet rules (`.row > .answer-input` sizes the field, `.answer-opts .btn` wraps a
//   long option label, the phone rule that keeps the send chord readable). `variant` picks from
//   an ALLOWLIST of this console's classes — never a class the surface names, because an
//   arbitrary class from a surface is how a malformed agent silently restyles a page.
// - ACTION BUTTON. The Basic `Button` carries no `disabled` and no help text. Both are load-
//   bearing here: one answer in flight locks every control that could start a second, and an
//   access request's typed decisions are unusable without the sentence that says what each
//   grant does.
// - HINT TEXT. A line of prose with a tooltip — the without-an-answer line, whose title says
//   what it is. The Basic `Text` has no room for the second half.
//
// WHAT THESE DO NOT DO: they draw. None fetches, none posts, none knows what a question is. The
// answer path stays where it already is — one writer, one route — and a widget that posted
// anything would be the thing that breaks that.

import { A2uiRenderError, registerCatalog } from "./render.js";
import { callBasicFunction } from "./functions.js";

//: THIS CATALOG'S OWN ID, and deliberately not `SCHEDULER_CATALOG_ID`. Two reasons, both load-
//: bearing:
//:
//: - The scheduler catalog is a PUBLISHED declaration (`a2ui/scheduler-catalog.json`) whose
//:   three agent-facing components are schema-checked against what it says it carries.
//:   Registering components under that id without declaring them there would make the renderer
//:   accept trees the catalog's own schema rejects — the precise divergence the catalog's tests
//:   exist to prevent.
//: - `HostSlot` must never be vocabulary an AGENT can reach. It mounts a node the host owns, so
//:   a streamed surface naming it would reach into the console's own DOM. A catalog id is a
//:   capability boundary as much as an identifier: this one is the host's, used by the console
//:   composing its own surfaces, and nothing serves it to a model.
export const ANSWER_HOST_CATALOG_ID =
  "https://routine-scheduler.local/a2ui/v1_0/catalogs/answer-host/catalog.json";

//: The host nodes a surface may mount, by the key `hostSlot` handed back. Keyed per NODE rather
//: than per question: two forms for the same decision live on one page (the Decisions card and a
//: form a view mounts itself), and a key they shared would hand both the same field.
const SLOTS = new Map();
let slots = 0;

//: Register `node` as a mountable slot and return the key a `HostSlot` component names. The host
//: keeps the node; this module only lends it to whichever paint asks for it.
//:
//: Held as a WeakRef on purpose. A slot table of strong references would make this module the
//: thing that keeps a dropped form's field alive — a leak no host could see and only an explicit
//: teardown could prevent. With a WeakRef, forgetting to tear down costs a dead string key and
//: nothing else, and the element is collected with the form that owned it.
export function hostSlot(node) {
  slots += 1;
  const key = `host-${slots}`;
  SLOTS.set(key, new WeakRef(node));
  return key;
}

//: Forget a slot. Called by a host that is finished with a surface, so the table does not grow a
//: dead key per form drawn over a long-lived page.
export function dropSlot(key) {
  SLOTS.delete(String(key));
}

//: The node a key names, or null — a slot the host never provided (or one whose node has been
//: collected) is a composition defect, and the widget reports it in place rather than drawing an
//: empty row where the answer field belongs.
export function slotNode(key) {
  return SLOTS.get(String(key))?.deref() ?? null;
}

//: `variant` → the console's own row classes. An unknown variant draws a plain row rather than
//: failing: the layout degrades, the controls still work.
const ROW_CLASSES = {
  answer: "row mt",
  options: "row mt answer-opts",
  access: "row mt",
  bare: "row",
};

//: `variant` → the console's own button classes, so an A2UI-drawn control is indistinguishable
//: from the button it replaces. The look is deliberately unchanged: this step replumbs the one
//: answer form through the protocol, and a redesign of six surfaces at the same time would make
//: it impossible to tell a rendering defect from an intended difference.
const BUTTON_CLASSES = { primary: "btn primary", small: "btn small", default: "btn" };

export const ANSWER_WIDGETS = {
  //: The host's own node, lent to this paint. Returned AS ITSELF: the core puts `data-a2id` on
  //: it, which is what makes the renderer's focus-and-caret restore find a field the host owns.
  HostSlot: (component) => {
    const node = slotNode(component.slot);
    if (!node) {
      throw new A2uiRenderError(
        `no host node for slot "${component.slot}"`, "MISSING_SLOT");
    }
    return node;
  },

  //: A row of this console's own layout, holding its children.
  ConsoleRow: (component, api) => {
    const node = api.el("div", ROW_CLASSES[component.variant] ?? ROW_CLASSES.bare);
    node.append(...api.children());
    return node;
  },

  //: A console button that can be disabled and can carry help. `disabled` is `Dynamic`, so the
  //: lock travels as DATA — the host writes one path and every control that could start a second
  //: answer goes dead on the repaint, with no widget knowing why.
  ActionButton: (component, api) => {
    const node = api.el("button", BUTTON_CLASSES[component.variant] ?? BUTTON_CLASSES.default);
    node.type = "button";
    node.textContent = api.text("label");
    const help = api.text("help");
    if (help) node.title = help;
    if (api.bool("disabled")) node.disabled = true;
    node.addEventListener("click", () => api.act());
    return node;
  },

  //: ONE grant-entity id, as the console spells it: monospace, small, inline. The Basic `Text`
  //: draws a block with a type scale, and an entity id read as prose is unreadable — it is a
  //: token the operator matches against a config line, not a sentence.
  CodeText: (component, api) => {
    const node = api.el("code", "small");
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

//: Registered exactly as the Basic catalog is — same function, same merge, so nothing in the
//: renderer has to learn that a second catalog exists. That is the whole claim of mixable
//: catalogs: resolution is per component via `@catalogId`, and this one resolves beside basic on
//: the same surface. The basic FUNCTIONS are catalog-agnostic computations, so this catalog
//: serves them too rather than shipping a copy.
registerCatalog(ANSWER_HOST_CATALOG_ID,
                { ...ANSWER_WIDGETS, "@functions": callBasicFunction });
