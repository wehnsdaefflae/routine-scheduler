// The routine's SETTINGS FORM: one draft over the one settings document the server serves
// (GET …/settings), and one accept that sends every change the person kept.
//
// Three values per field: SAVED is what the routine holds; the DRAFT is what it will hold once
// accepted (it starts as saved, overlaid with a pending proposal); the PATTERN's is a reference to
// read them against. A draft that differs from saved is a CHANGE, a saved value that differs from
// the pattern an OVERRIDE: two facts, marked apart.
//
// Values compare in the CANONICAL form of the server's settings/fields.py. The two must agree, or
// the page marks a change the server then drops as none.

import { api } from "/static/data/api.js";
import { newestRead } from "/static/lib/latest.js";

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const OUTCOME_ID_RE = /^g\d+$/;
const JUDGES = ["run", "you", "date"];
const TRIGGER_IDENTITY = new Set(["id", "token", "created"]);

const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const asList = (keys) => (Array.isArray(keys) ? keys : [keys]);
const asSet = (v) => [...new Set(v.map(String))].sort();

function sortKeys(v) {
  if (Array.isArray(v)) return v.map(sortKeys);
  if (isObj(v)) return Object.fromEntries(Object.keys(v).sort().map((k) => [k, sortKeys(v[k])]));
  return v;
}

/** What the operator set of a finish line, never what a run reported about it. */
function finishLine(doc) {
  const outcomes = [];
  for (const o of Array.isArray(doc.outcomes) ? doc.outcomes : []) {
    if (!isObj(o) || !String(o.text ?? "").trim()) continue;
    const judge = JUDGES.includes(o.judge) ? o.judge : "you";
    const date = String(o.date || "");
    outcomes.push({
      date: judge === "date" && DATE_RE.test(date) ? date : "",
      id: OUTCOME_ID_RE.test(String(o.id || "")) ? String(o.id) : "",
      judge,
      status: o.status === "met" ? "met" : "open",
      text: String(o.text).trim(),
    });
  }
  const until = String(doc.until || "");
  return { outcomes, until: DATE_RE.test(until) ? until : "" };
}

/** A capabilities mapping without its empty entries: one left out means the same. */
function capabilities(caps) {
  const isEmpty = (v) => v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length);
  return Object.fromEntries(Object.keys(caps).sort().filter((k) => !isEmpty(caps[k]))
    .map((k) => [k, Array.isArray(caps[k]) ? asSet(caps[k]) : caps[k]]));
}

/** Triggers without their identity: a trigger's id and token are not configuration. */
function triggers(list) {
  const rows = list.filter(isObj).map((t) =>
    sortKeys(Object.fromEntries(Object.entries(t).filter(([k]) => !TRIGGER_IDENTITY.has(k)))));
  const order = (t) => JSON.stringify(t);
  return rows.sort((a, b) => (order(a) < order(b) ? -1 : order(a) > order(b) ? 1 : 0));
}

/** The comparable form of one field's value. Settings the server leaves at their default are
 *  already spelled out in every value it serves, so no default is filled in here. */
function canonical(shape, key, value) {
  if (value === null || value === undefined) {
    return shape === "set" ? [] : shape === "map" ? {} : null;
  }
  if (shape === "set") return Array.isArray(value) ? asSet(value) : [];
  if (key === "capabilities") return capabilities(isObj(value) ? value : {});
  if (key === "triggers") return triggers(Array.isArray(value) ? value : []);
  if (key === "finish_line") return finishLine(isObj(value) ? value : {});
  return shape === "map" || shape === "doc" ? sortKeys(value) : value;
}

export async function loadSettings(slug) {
  return api(`/api/routines/${slug}/settings`);
}

/** The form over `payload`, the settings document. Every method that changes something tells the
 *  subscribers once, over a draft that is never half-applied. */
export function createSettingsForm(slug, payload) {
  let data = null;                   // the settings document
  let meta = {};                     // key → its row of the server's field vocabulary
  let draft = {};
  let reasons = {};                  // key → why the proposal changes it
  let patternChoice = null;          // a pending pattern switch (a slug, "" for none), or null
  const listeners = new Set();
  const reads = newestRead();        // `reload` only: whatever replaces the document retires it

  const canon = (key, value) => JSON.stringify(canonical(meta[key]?.shape, key, value));
  const savedCopy = (key) => structuredClone(data.fields?.[key]);
  const emit = () => { for (const fn of listeners) fn(form); };

  function take(next) {
    reads.begin();
    data = next;
    meta = Object.fromEntries((data.meta || []).map((m) => [m.key, m]));
  }

  /** Lay the pending proposal over the draft, leaving the fields in `keep` alone. */
  function overlayProposal(keep = new Set()) {
    for (const [key, row] of Object.entries(data.draft?.changes || {})) {
      if (keep.has(key) || !(key in meta)) continue;
      draft[key] = structuredClone(row.value);
      if (row.reason) reasons[key] = row.reason;
    }
    patternChoice = data.draft?.pattern ?? patternChoice;
  }

  /** Start over from `next`: its saved values under its pending proposal. */
  function reset(next) {
    take(next);
    draft = structuredClone(data.fields || {});
    reasons = {};
    patternChoice = null;
    overlayProposal();
    emit();
  }

  /** The saved values moved under the page: every field the person has not edited moves along. */
  function rebase(next) {
    const hadProposal = Boolean(data.draft);
    const edited = new Set(form.changes());
    take(next);
    for (const key of Object.keys(meta)) if (!edited.has(key)) draft[key] = savedCopy(key);
    if (!hadProposal) overlayProposal(edited);
    emit();
  }

  const governed = (key) => !!data.pattern?.settings && key in data.pattern.settings
    // the lane decides when a lane-managed routine fires: its own schedule departs from nothing
    && !(key === "schedule" && data.lane_managed);

  const post = (path, body) =>
    api(`/api/routines/${slug}/${path}`, { method: "POST", ...(body ? { body } : {}) });
  const withdrawProposal = () =>
    api(`/api/routines/${slug}/settings/draft`, { method: "DELETE" });

  const form = {
    get payload() { return data; },
    meta: (key) => meta[key],
    canon,
    saved: (key) => data.fields?.[key],
    get: (key) => draft[key],
    /** Edit `{key: value}` as ONE change (a conduct doc and the capabilities it switches on). */
    setMany(values) {
      for (const [key, value] of Object.entries(values)) {
        draft[key] = structuredClone(value);
        if (!form.changed(key)) delete reasons[key];
      }
      emit();
    },
    reason: (key) => reasons[key] || "",
    changed: (key) => canon(key, draft[key]) !== canon(key, data.fields?.[key]),
    changes: () => Object.keys(meta).filter((k) => form.changed(k)),
    count: () => form.changes().length + (form.patternSwitch() ? 1 : 0),

    get pattern() { return data.pattern || null; },
    patternValue: (key) => data.pattern?.settings?.[key],
    /** The SAVED value departs from the pattern: the server's own list is the authority. */
    override: (key) => (data.overrides || []).includes(key),
    /** The DRAFT value would depart from it once accepted. */
    draftOverride: (key) => governed(key)
      && canon(key, draft[key]) !== canon(key, data.pattern.settings[key]),
    get pendingPattern() { return patternChoice; },
    patternSwitch: () => patternChoice !== null && patternChoice !== (data.pattern?.slug || ""),
    get proposal() { return data.draft || null; },

    /** Put the saved value back, for a key or a list of keys edited together. */
    revert(keys) {
      for (const key of asList(keys)) {
        draft[key] = savedCopy(key);
        delete reasons[key];
      }
      emit();
    },
    /** Set the draft to the pattern's value, for a key or a list of keys. */
    toPattern(keys) {
      const values = asList(keys).filter(governed).map((k) => [k, data.pattern.settings[k]]);
      if (values.length) form.setMany(Object.fromEntries(values));
    },
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },

    /** Drop every change. A pending proposal is withdrawn on the server too, or the next visit
     *  would lay it over the page again. */
    async discardAll() {
      if (data.draft) await withdrawProposal();
      reset({ ...data, draft: null });
    },
    /** Withdraw the proposal: a field still on its proposed value goes back to the saved one, an
     *  edit the person made stays. */
    async discardProposal() {
      const proposed = data.draft?.changes || {};
      await withdrawProposal();
      for (const [key, row] of Object.entries(proposed)) {
        if (key in meta && canon(key, draft[key]) === canon(key, row.value)) draft[key] = savedCopy(key);
      }
      take({ ...data, draft: null });
      reasons = {};
      patternChoice = null;
      emit();
    },
    /** Send the changes kept, and what each held when this page was read: an accept the saved
     *  settings have moved under is refused whole rather than overwriting a newer decision.
     *  Rejects, with the draft untouched, when the server refuses. */
    async accept() {
      const changes = Object.fromEntries(form.changes().map((k) => [k, draft[k]]));
      // Only when the serving process understands it: static/ comes from disk, the process is
      // whatever booted, and an old model forbids the field outright (F696).
      const base = data.accept_guards_base
        ? { base: Object.fromEntries(form.changes().map((k) => [k, savedCopy(k)])) } : {};
      const next = await post("settings",
        { changes, ...base, ...(form.patternSwitch() ? { pattern: patternChoice } : {}) });
      reset(next);
      return next;
    },
    /** Propose following another pattern: its values come back as a pending proposal. */
    async follow(pattern) { reset(await post("settings/follow", { pattern })); },
    /** Have a pattern and values recommended: slow, and answered as a pending proposal. */
    async recommend() { reset(await post("settings/recommend")); },
    /** Save the routine's SAVED values as a library pattern, which it then follows. */
    async saveAsPattern(body) {
      const next = await post("patterns", body);
      reset(next);
      return next;
    },
    /** Re-read the document after a change made elsewhere (a grant decided on the Decisions page),
     *  keeping the edits not accepted yet. A failed read, or one the form has moved past, changes
     *  nothing. */
    async reload() {
      const isNewest = reads.begin();
      let next;
      try { next = await loadSettings(slug); } catch { return; }
      if (isNewest()) rebase(next);
    },
    dispose: reads.dispose,
  };
  reset(payload);
  return form;
}
