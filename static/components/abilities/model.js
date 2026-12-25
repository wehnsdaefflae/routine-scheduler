// What the abilities panel knows, without its DOM: the DRAFT over the conduct docs and the capability
// mapping, and what the resolved SURFACE says of the capabilities in it.
//
// A doc's `requires:` names actions and utils and nothing else. Holding a doc switches those on;
// letting go of one switches nothing off, since another doc or the routine itself may rest on it. The
// server raises the mapping the same way on save, so a capability a held doc requires cannot be
// dropped, and one no held doc requires is dropped only by name.

import { SETTING_DEFAULTS } from "/static/components/abilities/data.js";

const baseName = (util) => String(util).split(":")[0];

/** `<class>:<name>`, split; a name may hold colons of its own. */
export function entityOf(id) {
  const [cls, ...name] = id.split(":");
  return { cls, name: name.join(":") };
}

/** What a doc requires, as `{cls, name}` rows. */
export function requirements(doc) {
  const { actions = [], utils = [] } = doc.requires || {};
  return [...actions.map((name) => ({ cls: "action", name })),
          ...utils.map((name) => ({ cls: "util", name }))];
}

const setsOf = (mapping) =>
  ({ action: new Set(mapping?.actions || []), util: new Set(mapping?.utils || []) });

/** The draft: `docs` as the server lists them (`active` is held), `mapping` the capabilities, both
 *  possibly already edited; `saved` ({permissions, capabilities}) is then what the routine holds.
 *  A `routine_only` doc is shown and never switched. */
export function createDraft(docs, mapping, saved) {
  const held = new Set(docs.filter((doc) => doc.active).map((doc) => doc.slug));
  const savedDocs = new Set(saved ? saved.permissions || [] : held);
  const on = setsOf(mapping);
  const savedOn = setsOf(saved?.capabilities || mapping);
  // A mapping that leaves a setting out shows what saving it would write.
  const settings = Object.fromEntries(Object.entries(SETTING_DEFAULTS)
    .map(([key, fallback]) => [key, mapping?.[key] || fallback]));

  const draft = {
    docs,
    settings,
    holds: (doc) => held.has(doc.slug),
    held: (doc) => (doc.routine_only ? doc.active : savedDocs.has(doc.slug)),
    isOn: ({ cls, name }) => Boolean(on[cls]?.has(name)),
    wasOn: ({ cls, name }) => Boolean(savedOn[cls]?.has(name)),
    turn({ cls, name }, wanted) { on[cls][wanted ? "add" : "delete"](name); },
    /** Switch on everything `doc` requires. */
    raiseFor(doc) { for (const need of requirements(doc)) draft.turn(need, true); },
    toggle(doc, wanted) {
      held[wanted ? "add" : "delete"](doc.slug);
      if (wanted) draft.raiseFor(doc);
    },
    /** Does a doc held RIGHT NOW require this capability, so that dropping it is undone on save? */
    isRequired: ({ cls, name }) => docs.some((doc) => draft.holds(doc) && requirements(doc)
      .some((need) => need.cls === cls && (cls === "util" ? baseName(need.name) === baseName(name)
                                                          : need.name === name))),
    /** The payload every save and every draft report carries. */
    value: () => ({
      active: docs.filter(draft.holds).map((doc) => doc.slug),
      capabilities: { actions: [...on.action], utils: [...on.util], ...settings },
    }),
  };
  return draft;
}

/** What the setup surface (`nodes`, or null for a subject that has none yet) says of the panel's
 *  capabilities. Rows are attributed by `source` and `id`, never by their prose. */
export function readSurface(nodes) {
  const rows = nodes || [];
  const absent = new Set(rows.filter((n) => n.state === "absent")
    .map((n) => entityOf(n.id)).filter(({ cls }) => cls === "util")
    .map(({ name }) => baseName(name)));
  return {
    /** A util the library does not have: every call fails, whatever the mapping says. */
    isAbsent: ({ cls, name }) => cls === "util" && absent.has(baseName(name)),
    /** The resolved rows `doc` brought: declared by it, or by a util it requires. */
    broughtBy(doc) {
      const utils = new Set((doc.requires?.utils || []).map(baseName));
      return rows.filter(({ source = {} }) => (source?.doc ? source.doc === doc.slug
        : (source?.utils || []).some((util) => utils.has(util))));
    },
    /** The capabilities that no held doc requires, or that the library lacks. */
    loose: rows.filter((n) => n.state === "uncovered" || n.state === "absent"),
  };
}
