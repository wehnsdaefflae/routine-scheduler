// The search over the whole instance (GET /api/search), in the header of every page: runs, decisions,
// memory, ledgers and recipes, grouped by the routine or conversation they belong to, each hit a link
// to where it is read. "/" or Ctrl-K focuses it from anywhere; arrows and Enter drive the list.

import { api } from "/static/data/api.js";
import { fmtAbs } from "/static/lib/format.js";
import { newestRead } from "/static/lib/latest.js";
import { el } from "/static/lib/util.js";

// The private-use characters the server puts around a match (readmodels/search/index.py).
const MARK_START = "\ue000";
const MARK_END = "\ue001";
const MIN_CHARS = 2;
const DEBOUNCE_MS = 250;
const LIMIT = 60;
// The resting box is too narrow for the long hint; focus widens it.
const REST_HINT = "search";
const FOCUS_HINT = "search runs, decisions, notes…";

/** Where a hit is read: a decision on the Decisions page, anything of a conversation in its chat, a
 *  run's text in the run view (a child run's under `?sub=`), a routine's own files on its page. */
function hitHref(h) {
  if (h.kind === "decision") return "#/questions";
  if (h.home === "conversation") return `#/conversations/${h.slug}`;
  if (h.run_ts) {
    const base = `#/run/${h.slug}:${h.run_ts}`;
    return h.sub ? `${base}?sub=${encodeURIComponent(h.sub)}` : base;
  }
  return `#/routine/${h.slug}`;
}

/** The snippet with its matches in <mark> nodes, as text only: no HTML rides the payload. */
function markSnippet(snippet) {
  const out = el("span", { class: "gs-snip" });
  const [before, ...parts] = String(snippet || "").split(MARK_START);
  out.append(before);
  for (const part of parts) {
    const end = part.indexOf(MARK_END);
    if (end === -1) out.append(part);
    else out.append(el("mark", {}, part.slice(0, end)), part.slice(end + MARK_END.length));
  }
  return out;
}

function hitMeta(h) {
  return [h.run_ts && `run ${fmtAbs(h.run_ts)}`, h.sub && `sub ${h.sub}`,
          h.turn !== null && h.turn !== undefined && `turn ${h.turn}`, h.phase]
    .filter(Boolean).join(" · ");
}

/** The hits by routine or conversation, `[{ home, slug, hits }]`, in the order of each one's best. */
function groupHits(hits) {
  const groups = new Map();
  for (const h of hits) {
    const key = `${h.home}:${h.slug}`;
    if (!groups.has(key)) groups.set(key, { home: h.home, slug: h.slug, hits: [] });
    groups.get(key).hits.push(h);
  }
  return [...groups.values()];
}

const hitRow = (h, i) => el("a", { class: "gs-hit", href: hitHref(h), tabindex: "-1",
  role: "option", id: `gs-opt-${i}`, "aria-selected": "false" },
  el("span", { class: "gs-kind" }, h.kind),
  markSnippet(h.snippet),
  el("span", { class: "gs-meta" }, hitMeta(h)));

/** One answer of the search as the dropdown's nodes. */
function resultNodes({ hits = [], index }) {
  const nodes = [];
  let n = 0;
  for (const g of groupHits(hits)) {
    nodes.push(el("div", { class: "gs-group" },
      el("span", { class: `chip ${g.home === "conversation" ? "" : "ok"}` }, g.home),
      el("b", {}, g.slug)));
    for (const h of g.hits) nodes.push(hitRow(h, n++));
  }
  if (!n) nodes.push(el("div", { class: "gs-empty" }, "no matches"));
  if (index?.pending > 0) {
    nodes.push(el("div", { class: "gs-note" },
      `still indexing — ${index.pending} file(s) pending, results may be incomplete`));
  }
  return nodes;
}

/** The dropdown under `input`, and which of its hits the keyboard is on. */
function createResults(input) {
  const node = el("div", { class: "gs-pop", id: "gs-pop", role: "listbox", hidden: true });
  let active = -1;
  const rows = () => [...node.querySelectorAll(".gs-hit")];

  function show(nodes) {
    node.replaceChildren(...nodes);
    node.hidden = nodes.length === 0;
    active = -1;
    input.setAttribute("aria-expanded", String(!node.hidden));
    input.removeAttribute("aria-activedescendant");
  }

  return {
    node, show,
    /** Move by one hit, wrapping; from none, down is the first and up is the last. */
    step(by) {
      const list = rows();
      if (!list.length) return;
      active = active < 0 && by < 0 ? list.length - 1 : (active + by + list.length) % list.length;
      list.forEach((row, i) => {
        row.classList.toggle("active", i === active);
        row.setAttribute("aria-selected", String(i === active));
      });
      input.setAttribute("aria-activedescendant", list[active].id);
      list[active].scrollIntoView({ block: "nearest" });
    },
    /** Follow the hit the keyboard is on, or the first. */
    follow() {
      const list = rows();
      (list[active] || list[0])?.click();
    },
  };
}

/** "/" outside a field, or Ctrl/Cmd-K from anywhere, jumps to the search. */
function wireShortcut(input) {
  document.addEventListener("keydown", (e) => {
    const at = document.activeElement;
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(at?.tagName || "") || at?.isContentEditable;
    const ctrlK = (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k";
    const slash = e.key === "/" && !typing && !e.ctrlKey && !e.metaKey && !e.altKey;
    if (!ctrlK && !slash) return;
    e.preventDefault();
    input.focus();
    input.select();
  });
}

/** Fill the header's search slot, once, at boot. */
export function initSearchBox() {
  const slot = document.getElementById("global-search");
  if (!slot) return;
  const input = el("input", {
    class: "gs-input", type: "search", autocomplete: "off", spellcheck: "false",
    placeholder: REST_HINT, title: "search everything ( / or Ctrl-K )",
    "aria-label": "search everything", role: "combobox", "aria-autocomplete": "list",
    "aria-expanded": "false", "aria-controls": "gs-pop",
  });
  // the shortcut, shown in the box until the box is in use
  const key = el("kbd", { class: "gs-key", "aria-hidden": "true" }, "/");
  const results = createResults(input);
  slot.classList.add("gsearch");
  slot.append(input, key, results.node);

  const reads = newestRead();
  let timer = null;

  /** Close the dropdown and drop the search still pending or out, which would open it again. */
  function close() {
    clearTimeout(timer);
    reads.begin();
    results.show([]);
  }

  async function search() {
    const q = input.value.trim();
    if (q.length < MIN_CHARS) { close(); return; }
    const isNewest = reads.begin();
    let nodes;
    try {
      nodes = resultNodes(await api(`/api/search?q=${encodeURIComponent(q)}&limit=${LIMIT}`));
    } catch (err) {
      nodes = [el("div", { class: "gs-empty" }, err.message)];
    }
    // an answer to what the box no longer says waits for the search that follows the typing
    if (isNewest() && input.value.trim() === q) results.show(nodes);
  }

  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(search, DEBOUNCE_MS);
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { close(); input.blur(); }
    else if (e.key === "ArrowDown") { e.preventDefault(); results.step(1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); results.step(-1); }
    else if (e.key === "Enter") results.follow();
  });
  input.addEventListener("focus", () => {
    input.placeholder = FOCUS_HINT;
    key.hidden = true;
    if (input.value.trim().length >= MIN_CHARS) search();
  });
  input.addEventListener("blur", () => {
    input.placeholder = REST_HINT;
    key.hidden = false;
  });
  results.node.addEventListener("click", (e) => { if (e.target.closest(".gs-hit")) close(); });
  document.addEventListener("click", (e) => { if (!slot.contains(e.target)) close(); });
  window.addEventListener("hashchange", close);
  wireShortcut(input);
}
