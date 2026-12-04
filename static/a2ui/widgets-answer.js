// The ANSWER-HOST catalog's widgets — D321 step 1, the components the console's own ask surfaces
// are made of and the Basic Catalog has no equivalent for.
//
// Until this module, the renderer had exactly one registry: everything drawable was Basic
// Catalog. Mixable catalogs are the mechanism the whole campaign rests on — a component rides a
// Basic surface by naming itself on `@catalogId` — and this is the first registry that proves it
// end to end, so the console's own vocabulary lives beside the protocol's rather than as special
// cases inside a renderer that must stay catalog-agnostic.
//
// WHY EACH OF THESE, every one for a thing the Basic Catalog cannot express:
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
// - CONSOLE STACK. The Basic `Column` is a flex column WITH A GAP, and this console's panels are
//   block flow whose spacing is a margin class (`mt`) on the part itself. Drawing a converted
//   surface's parts in a `Column` moves every one of them by a gap — which is visible, and which
//   is exactly what a replumbing of a card that already works must not do.
// - CONSOLE TEXT. One line of the console's own prose, inline or as a small line of its own. The
//   Basic `Text` is a block carrying the catalog's type scale; inside a band that already sets
//   the size and colour of its prose (`.flow-note`), a block with its own scale breaks the
//   baseline row the band is built on.
// - CODE BLOCK. A machine's own words as a block — a config patch, read as a whole. `pre.doc` is
//   the console's class for it, and the band's own rule (`.flow-note > pre.doc`) sizes it by
//   being its direct child, which no Basic component can be.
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
  //: The dashed band the console states a FLOW in — what became of an answer, where a patch
  //: would land. It is already a wrapping flex row in the stylesheet, and `.flow-note > pre.doc`
  //: sizes a patch block by being its DIRECT child, which is why the band has to be the row
  //: itself and not a class on something inside it.
  note: "flow-note",
  //: The same band where it is the FIRST thing under something else and has to stand off it —
  //: the config proposal under a question's prose, under an answer's receipt. `mt` is the
  //: console's own margin class, so the gap is the one every other part of a card uses.
  noteSpaced: "flow-note mt",
};

//: `variant` → the console's own BLOCK containers. A2UI's `Column` is a flex column with a gap,
//: and the console's own panels are block flow where the margin classes (`mt`) do the spacing —
//: so a part drawn inside a `Column` sits one gap away from where the hand-built DOM put it.
//: This is the container that lets a converted surface keep the layout it had.
const STACK_CLASSES = { plain: "", spaced: "mt", note: "small faint" };

//: `variant` → the tag and class ONE line of the console's prose is drawn as. The Basic `Text`
//: is a block with its own type scale (`.a2-text`), which is right for an agent's surface and
//: wrong inside a band that already sets the size and colour of the prose it holds: drawn as a
//: block it breaks the band's baseline row, and drawn with the scale it ignores the band.
//: `[tag, class, marginBottom]`. The margin is here because the console's own copy carries it:
//: a band's LABEL is the sentence the block under it belongs to, and the two read as one thing
//: only with that gap. It is a widget-set style rather than a new stylesheet rule, so this
//: catalog keeps adding no colour and no type of its own (tests/test_stylesheet_tokens.py).
const TEXT_TAGS = {
  inline: ["span", "", ""],
  note: ["div", "small faint", ""],
  label: ["div", "small", "4px"],
};

//: A button says what it MEANS, and this catalog decides how it paints. `role` is the meaning —
//: one of these four, nothing else — and `density` is how much room the band gives it. The
//: class-shaped vocabulary this replaces (`primary`, `small`, `smallPrimary`, `default`) made a
//: widget name a LOOK, which has one failure mode and it had already started: every new
//: combination of look needs a new name, so `smallPrimary` arrived as the cross-product of two
//: independent facts and the next band would have earned a fifth name. A role and a density
//: compose instead, so no name is ever added for a combination.
//:
//: - COMMIT — the one act of its band: the send, `save revision`, `approve & apply`,
//:   `allow forever`. At most one per band, and the colour is what says which control does the
//:   thing it is all for.
//: - CHOICE — one of several equivalent picks, where the band's act is choosing: a decision's
//:   numbered options, an access request's narrower grants.
//: - ALTERNATE — an act BESIDE the commit, neither the point of the band nor a way out of it:
//:   `ask back`, `revise`.
//: - DISMISS — backing out of what the band opened, changing nothing: `cancel`.
//:
//: What each role PAINTS is this console's business and deliberately coarser than the vocabulary:
//: only `commit` is coloured today, so three roles draw alike. That is the point of the seam
//: rather than a gap in it — distinguishing `dismiss` from `alternate` later is a change to this
//: map alone, with no surface edited, and that is exactly what naming the look could not do.
const BUTTON_ROLES = { commit: "primary", choice: "", alternate: "", dismiss: "" };

//: How much room the band gives a control. `compact` is the console's `small` class — the size
//: used inside a card's own row, where a full-height button would break the baseline the row is
//: built on. It is the only one of the two that DEFAULTS: a density is a property of the band a
//: control sits in, so most controls simply take the regular one, while a role is the one thing
//: only the surface knows and therefore must always be said.
const BUTTON_DENSITY = { regular: "", compact: "small" };
const DEFAULT_DENSITY = "regular";

//: The class string for one role at one density, in the order this console's stylesheet reads
//: them (`btn small primary`). A role or density the vocabulary does not carry is REFUSED rather
//: than drawn as a default: this catalog is the host's own and every caller is in this repo, so
//: an unknown name is a defect in a surface, and silently painting it as a plain button is how a
//: look-shaped vocabulary grows a fifth member without anyone deciding to. A MISSING role is
//: refused by the same rule — a control whose meaning no surface stated is the defect the
//: vocabulary exists to catch, and it is the shape every converted call site had before it.
function buttonClass(role, density) {
  const given = { role, density: density ?? DEFAULT_DENSITY };
  for (const [name, table] of [["role", BUTTON_ROLES], ["density", BUTTON_DENSITY]]) {
    if (!Object.hasOwn(table, given[name])) {
      throw new A2uiRenderError(
        `ActionButton ${name} ${JSON.stringify(given[name] ?? null)} is not one of `
        + Object.keys(table).join(", "), "UNKNOWN_BUTTON_ROLE");
    }
  }
  return ["btn", BUTTON_DENSITY[given.density], BUTTON_ROLES[given.role]]
    .filter(Boolean).join(" ");
}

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
  //: answer goes dead on the repaint, with no widget knowing why. `role` says what the button
  //: MEANS and `density` how much room its band gives it; this catalog turns the pair into a
  //: class, so a surface never names a look.
  ActionButton: (component, api) => {
    const node = api.el("button", buttonClass(component.role, component.density));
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

  //: A BLOCK container of this console's own layout. Unlike `Column` it sets no flex and no gap:
  //: the parts it holds carry their own margins, which is how every panel in this console is
  //: spaced and therefore the only way a converted surface draws where the DOM it replaced did.
  ConsoleStack: (component, api) => {
    const node = api.el("div", STACK_CLASSES[component.variant] ?? STACK_CLASSES.plain);
    node.append(...api.children());
    return node;
  },

  //: ONE line of the console's prose, inline or as its own small line. `text` is `Dynamic`, so a
  //: surface can state what became of an answer from its data model and a repaint re-reads it —
  //: which is what lets a receipt restate itself without being recomposed.
  ConsoleText: (component, api) => {
    const [tag, className, below] = TEXT_TAGS[component.variant] ?? TEXT_TAGS.inline;
    const node = api.el(tag, className);
    if (below) node.style.marginBottom = below;
    node.textContent = api.text("text");
    return node;
  },

  //: A block of literal text, as the console spells a machine's own words: a config patch, a
  //: payload, a diff. `pre.doc` is the console's class for it; the wrap is the rule that keeps a
  //: patch readable in a phone-width column (views.css `.flow-note > pre.doc`), and it is set
  //: here rather than in a stylesheet because this element is the one the band's rule selects.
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

//: Registered exactly as the Basic catalog is — same function, same merge, so nothing in the
//: renderer has to learn that a second catalog exists. That is the whole claim of mixable
//: catalogs: resolution is per component via `@catalogId`, and this one resolves beside basic on
//: the same surface. The basic FUNCTIONS are catalog-agnostic computations, so this catalog
//: serves them too rather than shipping a copy.
registerCatalog(ANSWER_HOST_CATALOG_ID,
                { ...ANSWER_WIDGETS, "@functions": callBasicFunction });
