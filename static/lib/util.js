// The console's everyday helpers: element builders, times, chips, placeholders, toasts, web
// storage and `act()` (string formatters are format.js). el() is textContent-only and takes a
// FUNCTION for an `on*` attribute, so a string passed to it can become neither markup nor script;
// md.js is the one sanctioned innerHTML pathway.

import { fmtAbs, relTime, toDate } from "/static/lib/format.js";

// Web storage can throw — in private mode, with site data blocked, in an embedded page; even READING
// the global does — so every console read goes through one of these two, which fall back to an
// in-memory map for the life of the page.
function webStorage(area) {
  const mem = new Map();
  return {
    get(key) { try { return window[area].getItem(key); } catch { return mem.get(key) ?? null; } },
    set(key, value) { try { window[area].setItem(key, value); } catch { mem.set(key, value); } },
    remove(key) { try { window[area].removeItem(key); } catch { mem.delete(key); } },
  };
}
/** Per browser. */
export const storage = webStorage("localStorage");
/** Per tab, gone when it closes. */
export const session = webStorage("sessionStorage");

// HTML attribute names are case-insensitive, so `ONCLICK` compiles a string just as `onclick` does.
const HANDLER_RE = /^on/i;

/** An element with `attrs` and `children`. A null, undefined or false attribute is not set, a null
 *  child is dropped, and an array among the children is spliced in (one level). An `on*` attribute
 *  is a listener: anything but a function there throws, because set as an attribute it would run as
 *  script. */
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (HANDLER_RE.test(k)) {
      if (typeof v !== "function") {
        throw new TypeError(`el(${tag}): ${k} must be a function, not ${typeof v}`);
      }
      node.addEventListener(k.slice(2).toLowerCase(), v);
    } else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined) continue;
    node.append(c.nodeType ? c : document.createTextNode(String(c)));
  }
  return node;
}

const SVG_NS = "http://www.w3.org/2000/svg";

/** el()'s SVG twin: an <svg> subtree built from HTML-namespaced nodes renders nothing, silently.
 *  `title` becomes a <title> child, which is how SVG spells a tooltip. */
export function svgEl(tag, attrs = {}, title = "") {
  const n = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (title) {
    const t = document.createElementNS(SVG_NS, "title");
    t.textContent = title;
    n.append(t);
  }
  return n;
}

/** A time as `2026-07-08 22:14 · 3d ago`, or — `mode: "rel"`, for tight spots — the age alone
 *  with the absolute time in its tooltip. The age keeps itself current (startTimeTicker). */
export function when(v, { mode = "abs" } = {}) {
  const d = toDate(v);
  if (!d) return el("span", { class: "when" }, String(v || ""));
  const rel = el("span", { class: "rel", "data-when": d.toISOString() }, relTime(d));
  return el("span", { class: `when${mode === "rel" ? " rel-first" : ""}`,
                      title: `${fmtAbs(d)} (${d.toISOString()})` },
    el("span", { class: "abs" }, fmtAbs(d)), rel);
}

let ticker = null;

/** Keep every age on the page current. Called once, at boot. */
export function startTimeTicker() {
  if (ticker) return;
  ticker = setInterval(() => {
    document.querySelectorAll("[data-when]").forEach((n) => {
      n.textContent = relTime(n.dataset.when);
    });
  }, 30000);
}

/** A small state or category word; `cls` is its colour class. */
export function chip(text, cls = "") {
  return el("span", { class: `chip ${cls}` }, text);
}

/** What a permission doc's `requires:` presumes, as one line — "needs write_util · util discord" —
 *  or "" when it requires nothing. Actions and utils are all a doc may require. */
export function requiresSummary(r) {
  const caps = [...(r?.actions || []), ...(r?.utils || []).map((u) => `util ${u}`)];
  return caps.length ? `needs ${caps.join(" · ")}` : "";
}

/** el() attributes that make a clickable non-button the button it stands in for: a tab stop, the
 *  role, and Enter/Space. The chip or row keeps its own look, which a <button> would replace. */
export const asButton = (activate) => ({
  role: "button", tabindex: "0",
  onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); activate(e); } },
});

/** A tag: plain, clickable (`onClick`), removable (`onRemove`), or — with `active` true or false —
 *  a toggle that says whether it is on. */
export function tagChip(text, { onClick, onRemove, active } = {}) {
  const cls = ["tag", onClick ? "click" : "", active ? "on" : ""]
    .filter(Boolean).join(" ");
  const attrs = { class: cls };
  if (onClick) {
    Object.assign(attrs, { onclick: onClick, ...asButton(onClick) },
      active === undefined ? {} : { "aria-pressed": String(Boolean(active)) });
  }
  const node = el("span", attrs, text);
  if (onRemove) {
    const remove = (e) => { e.stopPropagation(); onRemove(); };
    node.append(el("span", { class: "x", title: "remove", "aria-label": `remove ${text}`,
      onclick: remove, ...asButton(remove) }, "×"));
  }
  return node;
}

/** The placeholder a view paints before its data lands: one bar per width. */
export function skeleton(rows = ["40%", "100%", "100%", "65%"]) {
  return el("div", { class: "skel-block", "aria-hidden": "true" },
    rows.map((w) => el("div", { class: "skel", style: `width:${w}` })));
}

/** The caption over a group of decisions or proposals: its noun, its count, and — on a line of its
 *  own — the sentence that says what the group is. `waits` colours the count as something waiting
 *  on a PERSON; a group that needs nobody passes false. */
export function groupHead(noun, count, explain, { waits = true } = {}) {
  return el("div", { class: "q-group-head" },
    el("span", {}, noun),
    el("span", { class: `q-group-count${waits ? "" : " settled"}` }, String(count)),
    explain ? el("span", { class: "q-group-why" }, explain) : null);
}

/** What a view shows in place of content it does not have, or could not load. */
export function emptyState(glyph, title, detail) {
  return el("div", { class: "empty" },
    el("span", { class: "glyph", "aria-hidden": "true" }, glyph),
    el("div", { class: "t" }, title),
    detail ? el("div", { class: "d" }, detail) : null);
}

/** A spinner beside what is being waited for. */
export function busy(message) {
  return el("div", { class: "busy" },
    el("span", { class: "spinner", "aria-hidden": "true" }),
    el("span", {}, message));
}

/** The live-stream pill, `{ node, set(state) }`, fed by live-tail.js `onStatus`. */
export function streamStatus() {
  const node = el("span", { class: "stream-status", hidden: true });
  const LABEL = { live: "live", reconnecting: "reconnecting…", ended: "stream ended" };
  return {
    node,
    set(state) {
      node.hidden = false;
      node.className = `stream-status ${state}`;
      node.textContent = LABEL[state] || state;
    },
  };
}

let toastTimer = null;

/** Show one line for `ms`, replacing the toast before it. An error is also filed as a UI trace. */
export function toast(msg, ms = 2600, { error = false } = {}) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.className = error ? "err" : "";
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), ms);
  if (error) {
    // deferred: trace.js reaches this module through the token store, a cycle at load time
    import("/static/data/trace.js").then(({ trace }) => trace("error", "toast", msg)).catch(() => {});
  }
}

/** Say a failure, for the one duration the whole console uses. Takes an Error or its text. */
export function toastError(err, ms = 4000) {
  toast(err && err.message ? err.message : String(err), ms, { error: true });
}

/** Say how a save landed. An edit made while a run is active is accepted and QUEUED for the run's
 *  end (`{queued: true}`), and every editor that can be queued must say so in the same words. */
export function queuedToast(res, savedMsg) {
  toast(res && res.queued ? "a run is active — queued, applies when it ends" : savedMsg);
}

/** Run a button's action (or several buttons' one): disable it, await `fn`, say the outcome,
 *  re-enable. A double press sends once, and the re-enable rides `finally`, so neither outcome
 *  leaves the button dead. `okMsg` is the success line (a queued save says so instead). Returns
 *  `fn`'s value, or undefined when it threw — the failure has been said by then.
 *
 *  A disabled button cannot hold focus, and a confirm that `fn` opened hands focus back to one
 *  that is still disabled: the button that had it takes it back on re-enable, unless the reader
 *  has moved on. */
export async function act(btn, fn, okMsg) {
  const buttons = Array.isArray(btn) ? btn : [btn];
  const focused = buttons.find((b) => b === document.activeElement);
  for (const b of buttons) b.disabled = true;
  try {
    const res = await fn();
    if (okMsg) queuedToast(res, okMsg);
    return res;
  } catch (err) {
    toastError(err);
    return undefined;
  } finally {
    for (const b of buttons) b.disabled = false;
    const nowhere = !document.activeElement || document.activeElement === document.body;
    if (focused?.isConnected && nowhere) focused.focus();
  }
}
