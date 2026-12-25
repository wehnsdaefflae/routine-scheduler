// The A2UI renderer's core: it walks a surface's components and puts nodes on the page. It draws no
// component itself — each is a widget in a REGISTRY that a widgets-*.js module registers for its catalog.
//
// What it owns, once, for every catalog: which catalog a component resolves to, the children and their
// scopes, the `api` that is all a widget sees, actions, validation messages, ARIA, and the repaint. A
// change repaints the whole surface: surfaces are small, and focus, caret and `api.memory` survive it.

import { evaluateChecks } from "./functions.js";
import { asBool, asText, resolveDynamic } from "./surface.js";

//: The id the spec publishes for its Basic Catalog.
export const BASIC_CATALOG_ID =
  "https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json";

//: This console's extension catalog (scheduler-catalog.json). Its id is this instance's own: a catalog id
//: is an identifier, never a claim on the protocol's namespace.
export const SCHEDULER_CATALOG_ID =
  "https://routine-scheduler.local/a2ui/v1_0/catalogs/scheduler/catalog.json";

//: A component that cannot be drawn. Its place takes an error node with `code`, and the surface stands.
export class A2uiRenderError extends Error {
  constructor(message, code = "RENDER_ERROR") {
    super(message);
    this.name = "A2uiRenderError";
    this.code = code;
  }
}

//: catalogId → { componentName: widget, "@functions": call }. A widget is `(component, api) => Element`.
const REGISTRIES = new Map();

//: Add widgets to a catalog. A widget module calls it on import, so a catalog is supported exactly when
//: some module registered it, and two modules may each hold a part of one catalog.
export function registerCatalog(catalogId, widgets) {
  const existing = REGISTRIES.get(catalogId) ?? {};
  REGISTRIES.set(catalogId, { ...existing, ...widgets });
}

//: Every catalog id this renderer can draw.
export function supportedCatalogIds() {
  return [...REGISTRIES.keys()];
}

//: The catalog a component resolves against: its own `@catalogId`, else the surface's default. There is no
//: fallback to the only one registered, which the spec forbids: it would break when a second arrives.
function resolveCatalog(component, surface) {
  const id = component["@catalogId"] || surface.catalogId;
  if (!id) {
    throw new A2uiRenderError(
      `component "${component.id}" names no @catalogId and its surface has no default`,
      "CATALOG_ERROR");
  }
  const registry = REGISTRIES.get(id);
  if (!registry) throw new A2uiRenderError(`no catalog registered for "${id}"`, "CATALOG_ERROR");
  return registry;
}

//: What stands in for a component that could not be drawn, visible so that nothing goes missing silently.
function errorNode(code, message) {
  const node = document.createElement("div");
  node.className = "a2-error";
  node.dataset.code = code;
  node.textContent = message;
  return node;
}

//: `@accessibility` as ARIA on the widget's node. A catalog carries the intent (a label, a role), never
//: attribute names, so the mapping is here for every component.
function applyAccessibility(element, component, api) {
  const a11y = component["@accessibility"];
  if (!a11y || typeof a11y !== "object") return;
  const label = api.resolve(a11y.label);
  if (label !== undefined && label !== null && label !== "") {
    element.setAttribute("aria-label", asText(label));
  }
  if (a11y.role) element.setAttribute("role", String(a11y.role));
  const described = api.resolve(a11y.description);
  if (described) element.setAttribute("aria-description", asText(described));
  if (a11y.hidden !== undefined && asBool(api.resolve(a11y.hidden))) {
    element.setAttribute("aria-hidden", "true");
  }
}

//: `weight` is flex-grow on a direct child of a Row or Column. The walk applies it, so no widget has to know
//: what its parent is.
function applyWeight(element, component) {
  const weight = component.weight;
  if (typeof weight === "number" && Number.isFinite(weight)) {
    element.style.flexGrow = String(weight);
    element.style.flexBasis = "0";
  }
}

//: One drawn node's identity on its surface: a template draws the same component once per scope.
const nodeKey = (component, scope) => `${component.id}@${scope}`;

//: What a repaint can give the focus back to.
const CONTROLS = "input, textarea, select, button";
const controlsOf = (node) => (node.matches(CONTROLS) ? [node] : [...node.querySelectorAll(CONTROLS)]);

//: One drawn surface: the store it reads, its root element, and `onEvent`, the way out for an agent event.
class SurfaceRenderer {
  constructor(store, surfaceId, { onEvent = null } = {}) {
    this.store = store;
    this.surfaceId = String(surfaceId);
    this.onEvent = onEvent;
    this.memories = new Map();              // node key → what `api.memory` holds for it
    this.afterPaint = [];
    this.element = document.createElement("div");
    this.element.className = "a2-surface";
    this.element.dataset.surface = this.surfaceId;
    this.unsubscribe = store.subscribe((id) => {
      if (String(id) === this.surfaceId) this.paint();
    });
  }

  //: The surface being drawn, or undefined once it has been deleted.
  get surface() {
    return this.store.get(this.surfaceId);
  }

  //: Stop listening and leave the page. Whoever drops a renderer calls it, or the store keeps it alive.
  destroy() {
    this.unsubscribe();
    this.element.remove();
  }

  //: Redraw the whole surface, the focus and caret kept: two-way binding writes on every keystroke, so
  //: a repaint lands in the middle of typing as a matter of course.
  paint() {
    const restoreFocus = this.heldFocus();
    this.element.textContent = "";
    if (!this.surface) this.memories.clear();   // the id may be created again, as another surface
    const root = this.surface?.root;
    if (!root) return;                          // deleted, or not streamed yet: nothing to draw
    this.element.append(this.renderComponent(root.id, ""));
    for (const step of this.afterPaint.splice(0)) step();
    restoreFocus();
  }

  //: A function that puts the focus back where it is now. The key is the nearest node carrying an id — for
  //: most inputs a wrapper around the control — so the control is found again by its place inside it.
  heldFocus() {
    const active = document.activeElement;
    const owner = active && this.element.contains(active) ? active.closest("[data-a2id]") : null;
    if (!owner) return () => {};
    const key = owner.dataset.a2id;
    const place = Math.max(0, controlsOf(owner).indexOf(active));
    const caret = "selectionStart" in active ? active.selectionStart : null;
    return () => {
      const again = this.element.querySelector(`[data-a2id="${CSS.escape(key)}"]`);
      const controls = again ? controlsOf(again) : [];
      const control = controls[place] ?? controls[0];
      if (!control) return;
      control.focus();
      if (caret !== null && "setSelectionRange" in control) control.setSelectionRange(caret, caret);
    };
  }

  //: One component, in one scope, as an element: its widget's node with the id, weight and ARIA this
  //: layer adds, or the error node in its place.
  renderComponent(id, scope) {
    const surface = this.surface;
    const component = surface?.components.get(String(id));
    if (!component) return errorNode("MISSING_COMPONENT", `no component "${id}"`);
    try {
      const registry = resolveCatalog(component, surface);
      if (!Object.hasOwn(registry, component.component)) {
        throw new A2uiRenderError(
          `catalog has no component "${component.component}"`, "UNKNOWN_COMPONENT");
      }
      const api = this.api(component, scope);
      const element = registry[component.component](component, api);
      element.dataset.a2id = nodeKey(component, scope);
      element.classList.add("a2-node");
      applyWeight(element, component);
      applyAccessibility(element, component, api);
      return element;
    } catch (error) {
      return errorNode(error.code ?? "RENDER_ERROR",
                       `${component.component ?? "component"}: ${error.message}`);
    }
  }

  //: What `api.memory` holds for one node, created on first use.
  memoryOf(key) {
    if (!this.memories.has(key)) this.memories.set(key, {});
    return this.memories.get(key);
  }

  //: Everything a widget may use. It never sees the store, the data model or a sibling.
  api(component, scope) {
    const surface = this.surface;
    const call = (name, args, { activated = false } = {}) => {
      const functions = resolveCatalog(component, surface)["@functions"];
      if (!functions) {
        throw new A2uiRenderError("this catalog declares no functions", "CATALOG_ERROR");
      }
      return functions(name, args, { model: surface.dataModel, scope, activated });
    };
    const resolve = (value) => resolveDynamic(value, {
      model: surface.dataModel, scope, callFunction: (name, args) => call(name, args),
    });
    const resolveEach = (values) => Object.fromEntries(
      Object.entries(values ?? {}).map(([name, value]) => [name, resolve(value)]));
    const key = nodeKey(component, scope);
    return {
      //: One of this component's own properties, resolved in its scope — and as text, and as a boolean.
      prop: (name) => resolve(component[name]),
      text: (name) => asText(resolve(component[name])),
      bool: (name) => asBool(resolve(component[name])),
      //: A `Dynamic*` value from inside a property, such as a tab's title or an option's label.
      resolve,
      //: This node's name in the page: unlike a component id, unique across surfaces and template rows.
      domName: `a2-${this.surfaceId}-${key}`,
      //: State of this node the model has no path for (the open tab, a filter's text). It outlives a
      //: repaint, which draws the node anew, and ends with the surface.
      memory: this.memoryOf(key),
      //: Run `step` once this paint's nodes are in the page.
      afterPaint: (step) => { this.afterPaint.push(step); },
      //: This component's `children`, drawn, each in the scope the list gave it.
      children: () => surface.childrenOf(component.id, scope)
        .map((kid) => this.renderComponent(kid.id, kid.scope)),
      //: The one child a property names (`Card.child`, `Modal.trigger`), drawn; null when it names none.
      child: (property) => (component[property] === undefined
        ? null
        : this.renderComponent(String(component[property]), scope)),
      //: One child by its ID, for a component that names children inside a nested shape.
      drawChild: (id) => this.renderComponent(String(id), scope),
      //: Write a user's input into the model and repaint. Nothing is sent to the agent.
      write: (pointer, value) => {
        surface.write(pointer, value, scope);
        this.paint();
      },
      //: The path a property is BOUND to, or null: an input over a literal has nowhere to write.
      pathOf: (name) => {
        const raw = component[name];
        return raw && typeof raw === "object" && raw["@path"] ? String(raw["@path"]) : null;
      },
      //: What a user's gesture does: a local function run WITH user activation, or an agent event sent
      //: outward with its context resolved to values.
      act: () => {
        const { functionCall, event } = component.action ?? {};
        if (functionCall) {
          call(functionCall["@call"], resolveEach(functionCall.args), { activated: true });
        } else if (event && this.onEvent) {
          this.onEvent({
            surfaceId: this.surfaceId,
            name: event.name,
            userMessage: event.userMessage === undefined
              ? undefined : asText(resolve(event.userMessage)),
            context: resolveEach(event.context),
          });
        }
      },
      //: The message of this component's first failing `@checks` rule as a node, or null.
      checkMessage: () => {
        const result = evaluateChecks(component["@checks"], resolve);
        if (result.valid) return null;
        const node = document.createElement("div");
        node.className = "a2-invalid";
        node.textContent = result.message;
        return node;
      },
      //: A bare element with a class.
      el: (tag, className = "") => {
        const node = document.createElement(tag);
        if (className) node.className = className;
        return node;
      },
    };
  }
}

//: Draw a surface into `host` and return its renderer, whose `destroy()` the caller owes.
export function mountSurface(host, store, surfaceId, options = {}) {
  const renderer = new SurfaceRenderer(store, surfaceId, options);
  host.append(renderer.element);
  renderer.paint();
  return renderer;
}
