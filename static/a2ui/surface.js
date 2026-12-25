// The state of A2UI v1.0 surfaces: envelope dispatch, JSON-Pointer bindings, collection scopes and the
// coercions the spec fixes. It draws nothing, fetches nothing and knows no component type.
//
// Components and data stream in any order, so a missing child or an unbound path is a normal state here,
// while a message the protocol forbids is refused with the spec's own code.

//: A message or a write the protocol forbids. `code` is the spec's own where it names one.
class A2uiProtocolError extends Error {
  constructor(message, code = "PROTOCOL_ERROR") {
    super(message);
    this.name = "A2uiProtocolError";
    this.code = code;
  }
}

// ---- JSON Pointer (RFC 6901) ----------------------------------------------------------------

//: A pointer's keys. `~1` is undone before `~0`, or the key `~01` would read as `/` instead of `~1`.
function tokens(pointer) {
  const raw = String(pointer ?? "");
  const body = raw.startsWith("/") ? raw.slice(1) : raw;
  if (body === "") return [];
  return body.split("/").map((t) => t.replace(/~1/g, "/").replace(/~0/g, "~"));
}

function step(node, token) {
  if (node === null || node === undefined) return undefined;
  if (Array.isArray(node)) {
    const index = /^\d+$/.test(token) ? Number(token) : -1;
    return index >= 0 && index < node.length ? node[index] : undefined;
  }
  if (typeof node === "object") return Object.hasOwn(node, token) ? node[token] : undefined;
  return undefined;
}

//: What `pointer` reaches in `model`, `undefined` when any step is missing: the data for a binding may
//: arrive after the component that reads it.
function readPointer(model, pointer) {
  return tokens(pointer).reduce((node, token) => step(node, token), model);
}

//: `model` with `value` at `pointer`, the objects on the way created: an input may be bound to a path the
//: agent never initialized. `null` DELETES the entry, the protocol's spelling of a removal. A name used
//: to index an array is refused: a string key on it would break every other binding into the list.
export function writePointer(model, pointer, value) {
  const path = tokens(pointer);
  if (path.length === 0) return value === null ? {} : value;
  const root = model === null || model === undefined ? {} : model;
  let node = root;
  for (const [depth, token] of path.slice(0, -1).entries()) {
    if (Array.isArray(node) && !/^\d+$/.test(token)) {
      throw new A2uiProtocolError(
        `pointer ${pointer}: "${token}" indexes an array at depth ${depth}`);
    }
    const next = step(node, token);
    if (next === null || next === undefined || typeof next !== "object") {
      node[token] = {};
    }
    node = node[token];
  }
  const last = path[path.length - 1];
  if (value === null) {
    if (Array.isArray(node) && /^\d+$/.test(last)) node.splice(Number(last), 1);
    else if (node && typeof node === "object") delete node[last];
  } else {
    node[last] = value;
  }
  return root;
}

// ---- Dynamic* resolution --------------------------------------------------------------------

//: A pointer as an absolute one: from the model root when it starts with "/", else from `scope`, the
//: collection item the component was instantiated for ("" outside any collection).
function inScope(pointer, scope) {
  const p = String(pointer ?? "");
  return p.startsWith("/") || !scope ? p : `${scope}/${p}`;
}

export function resolveInScope(model, pointer, scope = "") {
  return readPointer(model, inScope(pointer, scope));
}

//: What a `Dynamic*` property is worth right now: a `{"@path": …}` binding read from the model, a
//: `{"@call": …}` handed to `callFunction` with its arguments resolved (the catalog owns what a function
//: means), and anything else as the literal it is, an object the agent meant as data included.
export function resolveDynamic(value, { model = {}, scope = "", callFunction = null } = {}) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return value;
  if (Object.hasOwn(value, "@path")) return resolveInScope(model, value["@path"], scope);
  if (Object.hasOwn(value, "@call")) {
    if (!callFunction) return undefined;
    const args = Object.fromEntries(Object.entries(value.args ?? {}).map(
      ([name, arg]) => [name, resolveDynamic(arg, { model, scope, callFunction })]));
    return callFunction(value["@call"], args);
  }
  return value;
}

//: A resolved value as the TEXT a component shows, by the spec's conversions: null and undefined are "",
//: objects and arrays are JSON, everything else takes its standard string form.
export function asText(value) {
  if (value === null || value === undefined) return "";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

//: A resolved value as a BOOLEAN: a ValidationResult is worth its `valid`, an empty array or object is
//: false (the spec's coercion), and every other value takes JavaScript's truthiness.
export function asBool(value) {
  if (value && typeof value === "object" && typeof value.valid === "boolean") return value.valid;
  if (Array.isArray(value)) return value.length > 0;
  if (value && typeof value === "object") return Object.keys(value).length > 0;
  return Boolean(value);
}

// ---- The surface store ----------------------------------------------------------------------

//: One live surface: its components as a flat id → component map (the adjacency list the protocol
//: streams), its data model, and the catalog its components default to.
class Surface {
  constructor({ catalogId = "" }) {
    this.catalogId = catalogId;
    this.components = new Map();
    this.dataModel = {};
  }

  put(components) {
    for (const component of components ?? []) {
      if (!component || typeof component !== "object" || !component.id) {
        throw new A2uiProtocolError("every component needs an id");
      }
      this.components.set(String(component.id), component);
    }
  }

  //: The component that mounts as the child of the implicit `Surface` container, or undefined
  //: while the stream has not sent it yet.
  get root() {
    return this.components.get("root");
  }

  //: `id`'s children in order, each with the SCOPE its bindings resolve in: a static list keeps the
  //: parent's, a template over a data path yields one child per array item, scoped to that item.
  childrenOf(id, scope = "") {
    const component = this.components.get(String(id));
    const children = component?.children;
    if (!children) return [];
    if (Array.isArray(children)) {
      return children.map((childId) => ({ id: String(childId), scope }));
    }
    if (typeof children === "object" && children.componentId) {
      const base = inScope(children.path, scope);
      const list = readPointer(this.dataModel, base);
      if (!Array.isArray(list)) return [];
      return list.map((_, index) => ({
        id: String(children.componentId),
        scope: `${base}/${index}`,
      }));
    }
    return [];
  }

  //: One property of one component, resolved: its `Dynamic*` value read in `scope`.
  prop(id, name, { scope = "", callFunction = null } = {}) {
    const component = this.components.get(String(id));
    if (!component) return undefined;
    return resolveDynamic(component[name], { model: this.dataModel, scope, callFunction });
  }

  //: Write a user's input back into the model. LOCAL, as the spec requires: nothing is sent, and the
  //: value reaches the agent only when an action carries it.
  write(pointer, value, scope = "") {
    this.dataModel = writePointer(this.dataModel, inScope(pointer, scope), value);
  }
}

//: What each envelope does to a store, by its key and in the spec's order. A message carries exactly ONE
//: of these keys; all but `createSurface` name a surface that must already exist.
const ENVELOPES = {
  createSurface(store, surfaceId, body) {
    if (store.surfaces.has(surfaceId)) {
      throw new A2uiProtocolError(
        `createSurface: "${surfaceId}" already exists — deleteSurface first`, "INTEGRITY_ERROR");
    }
    const surface = new Surface(body);
    if (body.dataModel && typeof body.dataModel === "object") surface.dataModel = body.dataModel;
    surface.put(body.components);
    store.surfaces.set(surfaceId, surface);
  },

  updateComponents(store, surfaceId, body) {
    const surface = store.require(surfaceId, "updateComponents");
    if (!Array.isArray(body.components)) {
      throw new A2uiProtocolError("updateComponents: components is required");
    }
    if (body.components.some((c) => String(c?.id ?? "") === "Surface")) {
      throw new A2uiProtocolError("updateComponents: the Surface container cannot be modified");
    }
    surface.put(body.components);
  },

  updateDataModel(store, surfaceId, body) {
    const surface = store.require(surfaceId, "updateDataModel");
    if (!Object.hasOwn(body, "value")) {
      throw new A2uiProtocolError("updateDataModel: value is required");
    }
    surface.write(body.path ?? "/", body.value);
  },

  deleteSurface(store, surfaceId) {
    store.require(surfaceId, "deleteSurface");
    store.surfaces.delete(surfaceId);
  },

  // The two function envelopes change no surface. They are accepted and announced; running the call and
  // matching an answer to its caller belong to the transport, which subscribes for them.
  callRendererFunction(store, surfaceId) {
    store.require(surfaceId, "callRendererFunction");
  },

  agentFunctionResponse(store, surfaceId) {
    store.require(surfaceId, "agentFunctionResponse");
  },
};

export const ENVELOPE_KEYS = Object.keys(ENVELOPES);

//: Every live surface, and the one entry point a transport calls: `apply(message)` per message, in
//: arrival order. Whoever reads the stream feeds it, and whoever draws subscribes.
export class SurfaceStore {
  constructor() {
    this.surfaces = new Map();
    this.listeners = new Set();
  }

  get(surfaceId) {
    return this.surfaces.get(String(surfaceId));
  }

  //: `listener(surfaceId, key)` after every applied message; a refused one announces nothing. Returns
  //: the unsubscribe.
  subscribe(listener) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  notify(surfaceId, key) {
    for (const listener of this.listeners) listener(surfaceId, key);
  }

  //: The surface a message names, or a protocol error: creating it quietly would hide a lost
  //: `createSurface` from the agent.
  require(surfaceId, key) {
    const surface = this.get(surfaceId);
    if (!surface) {
      throw new A2uiProtocolError(`${key}: no surface "${surfaceId}"`, "INTEGRITY_ERROR");
    }
    return surface;
  }

  //: Apply one message and return its envelope key.
  apply(message) {
    if (!message || typeof message !== "object") {
      throw new A2uiProtocolError("a message must be an object");
    }
    const keys = ENVELOPE_KEYS.filter((key) => Object.hasOwn(message, key));
    if (keys.length !== 1) {
      throw new A2uiProtocolError(
        `a message carries exactly one envelope key, not ${keys.length}`);
    }
    const [key] = keys;
    const body = message[key] ?? {};
    const surfaceId = String(body.surfaceId ?? "");
    if (!surfaceId) throw new A2uiProtocolError(`${key}: surfaceId is required`);
    ENVELOPES[key](this, surfaceId, body);
    this.notify(surfaceId, key);
    return key;
  }
}
