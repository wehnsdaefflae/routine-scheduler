// The REMEDIES of a routine's setup, on the page: what an unmet row asks for in words, and the
// journey to the control that does it. The strip (setup-check.js) and the effective surface
// (surface-view.js) show the same rows, so both render their offer through `fixLine`.
//
// A row's `fix` is semantic — a kind and its parameters, never a place — because `rsched validate`
// says the same rows on a terminal (setup/remedies.py). WHERE a kind is settled is this file's.
//
// An offer is made only where the act can be PERFORMED: `focus` addresses the attribute the owning
// panel stamps on the control that does it, and an act nobody at a keyboard performs is words with
// no link.

import { el } from "/static/lib/util.js";
import { flash, openFolds } from "/static/lib/landing.js";

/** Severity → what it COSTS the reader, in words. `ok` shows only in the effective surface. */
const COST = { blocks: "fails", interrupts: "interrupts", note: "note", ok: "ok" };

/** The severity mark at the head of a row. */
export function severityMark(node) {
  return el("span", { class: "setup-sev" }, COST[node.severity] || node.severity);
}

// An entity id is `<class>:<name>`; a label reads the name. A bare slug passes through.
const plain = (eid) => String(eid ?? "").split(":").slice(1).join(":") || String(eid ?? "");

// `*` is the server's "any instance of this class will do": a query term, never a name to say.
const named = (v) => (String(v ?? "") && String(v) !== "*" ? String(v) : null);

// A selector for the ONE control a fix names; without a value the jump lands on the panel.
const byAttr = (attr, value) => (value ? `[${attr}=${JSON.stringify(String(value))}]` : null);

// kind → what to DO (`act`) and `where`. `section` is an anchor on this page and `focus` the
// control inside its panel; `href` leaves the page; neither means the words are the whole answer.
// `alt` is the row's second way out, in the same fields. The keys are bound to the server's kinds:
// tests/ui/routine/test_surface_fix.py parses this map (one key a line, indented two spaces) and drives
// each to its control.
const FIX = {
  // The dial is inside the card of the doc that asked for it; flashing the whole panel would light
  // every ability up at once.
  switch_on: (f) => ({
    act: `switch on ${(f.missing || []).join(", ") || "what it requires"}`,
    where: "Permissions & capabilities", section: "sec-permissions",
    focus: byAttr("data-ability", plain(f.entity)) }),
  // The entity keeps its class: `util:x` and `action:x` are two things to hold.
  cover_or_drop: (f) => ({
    act: `drop ${f.entity}, or hold a doc that requires it`,
    where: "Permissions & capabilities", section: "sec-permissions",
    focus: byAttr("data-drop", f.entity) }),
  grant: (f) => ({
    act: `expose or withhold ${plain(f.entity)}`,
    where: "Secret exposure", section: "sec-secret-exposure",
    focus: byAttr("data-secret-row", plain(f.entity)) }),
  add_secret: (f) => ({
    act: `add ${f.name}`,
    where: "Settings → Secrets", href: "#/settings?section=secrets" }),
  add_root: (f) => ({
    act: named(f.path) ? `add a ${f.mode || "read"} root covering ${f.path}`
                       : `add a ${f.mode || "read"} root`,
    where: "Filesystem roots", section: "sec-fs-roots" }),
  bind_machine: (f) => ({
    act: named(f.name) ? `bind ${f.name}` : "bind a machine",
    where: "Machines", section: "sec-machines" }),
  bind_connection: (f) => ({
    act: named(f.provider) ? `connect ${f.provider}` : "connect an account",
    where: "Connections", section: "sec-connections" }),
  // Only a run writes a util, so a person's half is to stop holding the name — and a held doc that
  // requires it raises the name back at the next save, so then the act is on that doc's card.
  install_util: (f) => {
    const alt = { act: `a run writes ${f.name} through write_util` };
    if (named(f.doc)) {
      return { act: `untick ${f.doc}, the doc that requires ${f.name}`,
               where: "Permissions & capabilities", section: "sec-permissions",
               focus: byAttr("data-ability", f.doc), alt };
    }
    return { act: `drop ${f.name}`,
             where: "Permissions & capabilities", section: "sec-permissions",
             focus: byAttr("data-drop", `util:${f.name}`), alt };
  },
  set_schedule: () => ({
    act: "give it a schedule", where: "Schedule", section: "sec-schedule" }),
  // Clearing this routine's cron touches only this routine, so it is offered first; rescheduling
  // the lane moves every member. The cadence select is locked under a lane, so the landing is the
  // panel's own clear-cron control.
  lane_schedule: (f) => ({
    act: "clear this routine's cron", where: "Schedule", section: "sec-schedule",
    focus: "[data-clear-cron]",
    alt: { act: named(f.name) || named(f.lane)
             ? `reschedule the ${named(f.name) || named(f.lane)} lane` : "reschedule its lane",
           where: "the Routines page", href: "#/routines" } }),
  fix_phase: (f) => ({
    act: `record ${f.expected || "phase"} in state/phase.json`, where: "the recipe" }),
  declare_outcome: (f) => ({
    act: `give it ${f.missing || "an outcome contract"}`, where: "routine.yaml and the recipe" }),
  revise_recipe: (f) => ({
    act: `revise the recipe so its runs stop spending ${f.share || "most"} of their actions on `
         + "its own process", where: "the recipe" }),
  edit_gate: (f) => ({
    act: named(f.check) ? `narrow or drop the gate check ${f.check}` : "narrow or drop the check",
    where: "Run gate", section: "sec-run-gate",
    focus: byAttr("data-gate-check-id", named(f.check)) }),
  // A script is a file the routine writes; no control on any page edits its header.
  use_api: (f) => ({
    act: `have the script ${f.name} declare "${f.expected}" and import only rsched.api`,
    where: "its docstring header" }),
};

function inViewport(node) {
  const r = node.getBoundingClientRect();
  return r.height > 0 && r.top >= 0 && r.bottom <= window.innerHeight;
}

/** Land on section `id`, or on the one control `focus` selects in its panel. The heading is
 *  scrolled to first and stays overhead as context wherever both fit; two outlines say "this
 *  section, that control". False when the page has no such section. */
function jumpToSection(id, focus) {
  const heading = document.getElementById(id);
  if (!heading) return false;
  const next = heading.nextElementSibling;
  const panel = next?.classList.contains("panel") ? next : null;
  const control = focus && panel ? panel.querySelector(focus) : null;
  openFolds(control || heading);
  heading.scrollIntoView({ block: "center" });
  if (control && !inViewport(control)) control.scrollIntoView({ block: "center" });
  for (const node of (control ? [panel, control] : [heading, panel]).filter(Boolean)) flash(node);
  return true;
}

function fixControl(spec) {
  if (spec.href) {
    return el("a", { class: "fix-link fix-away", href: spec.href,
      title: `${spec.act} — ${spec.where}, away from this routine` }, spec.act);
  }
  if (!spec.section) return el("span", { class: "fix-act" }, spec.act);
  return el("button", { type: "button", class: "fix-link", "data-fix-section": spec.section,
    title: `${spec.act} — ${spec.where}, on this page`, onclick: (e) => {
      if (jumpToSection(spec.section, spec.focus)) return;
      e.currentTarget.disabled = true;
      e.currentTarget.title = `${spec.where} is not on this page`;
    } }, spec.act);
}

/** The line that answers an unmet row. Null for a satisfied row, for one that states how the
 *  routine is SET (the server names no fix), and for a kind this map does not know: silence beats
 *  pointing somewhere wrong. */
export function fixLine(node) {
  const fix = node.fix || {};
  const build = node.severity === "ok" ? null : FIX[fix.kind];
  if (!build) return null;
  const { alt, ...spec } = build(fix);
  const place = (where) => (where ? el("span", { class: "fix-where" }, " — in ", where) : null);
  return el("div", { class: "fix-line", "data-fix": fix.kind },
    fixControl(spec), place(spec.where),
    ...(alt ? [el("span", { class: "fix-or" }, "or"), fixControl(alt), place(alt.where)] : []));
}
