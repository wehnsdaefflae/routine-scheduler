// What the console's own decision surfaces share: the A2UI envelope they are declared in and the
// life of one drawn surface. The protocol's renderer draws; the host that opened the surface owns
// every request, so a surface only ever sends events.

import { BASIC_CATALOG_ID, mountSurface } from "/static/a2ui/render.js";
import { SurfaceStore } from "/static/a2ui/surface.js";
import { ANSWER_HOST_CATALOG_ID } from "/static/a2ui/widgets-answer.js";
// each registers its widgets: the Basic Catalog, every envelope's default, and the console's own
import "/static/a2ui/widgets-layout.js";
import "/static/a2ui/widgets-input.js";
import "/static/a2ui/widgets-answer.js";
import { el } from "/static/lib/util.js";

/** Spread into a component of the console's own catalog. The surface's default stays the Basic
 *  Catalog, so only the host's extensions are marked. */
export const OURS = { "@catalogId": ANSWER_HOST_CATALOG_ID };

/** The `createSurface` message for `components` (the first is the root). `data` is the state a
 *  repaint must not lose — an in-flight lock; what the operator types never belongs in it. */
export function envelope({ surfaceId, components, data = {}, metadata = {} }) {
  return { version: "1.0",
           createSurface: { surfaceId, catalogId: BASIC_CATALOG_ID, metadata,
                            dataModel: data, components } };
}

//: Surfaces opened so far. An id belongs to one drawn SURFACE, never to one decision: a decision
//: can be on the page twice, and the store refuses an id that is already live.
let opened = 0;

/** A surface drawn into `node`. `kind` and `qid` name it, `what` is the noun its failure uses, and
 *  `handlers` maps an event name to what the host does with the event's context.
 *
 *  `show(compose)` draws the envelope `compose(surfaceId)` returns, replacing what was drawn: the
 *  catalog has no conditional visibility, so another state is another surface.
 *  `set(path, value)` writes the data model and repaints; a closed surface ignores it.
 *  `close()` ends the surface and leaves `node` without it.
 *
 *  A protocol error and an event without a handler are both reported in place: either is a defect
 *  between composer and host, and silence would look like a control that worked. */
export function surfaceHost(node, { kind, qid, what, handlers }) {
  opened += 1;
  const surfaceId = `${kind}:${qid ?? "none"}:${opened}`;
  const store = new SurfaceStore();
  let renderer = null;
  const report = (code, text) => node.append(
    el("div", { class: "a2-error", "data-code": code }, text));
  const drop = () => {
    if (store.get(surfaceId)) store.apply({ deleteSurface: { surfaceId } });
  };
  const onEvent = (event) => {
    if (Object.hasOwn(handlers, event.name)) handlers[event.name](event.context ?? {});
    else {
      report("UNKNOWN_EVENT",
             `this surface sent "${event.name}", which this host does not handle`);
    }
  };
  return {
    show(compose) {
      try {
        drop();
        store.apply(compose(surfaceId));
        renderer ??= mountSurface(node, store, surfaceId, { onEvent });
      } catch (error) {
        report(error?.code || "PROTOCOL_ERROR", error?.message || `${what} could not be drawn`);
      }
    },
    set(path, value) {
      if (store.get(surfaceId)) store.apply({ updateDataModel: { surfaceId, path, value } });
    },
    close() {
      drop();
      renderer?.destroy();
    },
  };
}
