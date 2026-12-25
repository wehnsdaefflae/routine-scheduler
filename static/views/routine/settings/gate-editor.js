// The RUN GATE editor: the checks that decide whether a scheduled fire becomes a run at all.
//
// Each check is a known question with parameters, drawn from the vocabulary the server publishes
// (GET /api/gate/kinds), so a kind cannot exist on one side only. The editor edits a VALUE: every
// change goes to `onChange` and is saved by the page's accept. Beside it stand the routine's own
// script (gate-script.js) and the test of the gate as shown (gate-test.js).

import { api } from "/static/data/api.js";
import { el } from "/static/lib/util.js";
import { gateScript } from "/static/views/routine/settings/gate-script.js";
import { gateTester, kindLabel } from "/static/views/routine/settings/gate-test.js";

// Whether a gate is safe turns on what it can never skip, so that is said where the checks are.
const ALWAYS_RUNS = "A fire always becomes a run when a message or an answer is waiting, when "
  + "the last run did not finish ok, or when the recipe or settings changed since then. "
  + "Otherwise the fire is skipped only if EVERY check knows there is nothing to do — a check "
  + "that cannot tell (a mailbox that refuses the login, a page that times out) counts as work.";
const SCRIPT = "script";             // the kind that asks the routine's own predicate

let kindsRead = null;                // the check vocabulary, read once per page load
function loadKinds() {
  kindsRead ??= api("/api/gate/kinds").then((d) => d.kinds)
    .catch((err) => { kindsRead = null; throw err; });      // a failed read is asked again
  return kindsRead;
}

const clampSeconds = (n) => Math.min(300, Math.max(1, Math.round(n)));

/** The gate's document with every field present. */
function normalize(value) {
  const v = structuredClone(value || {});
  return { enabled: !!v.enabled, timeout_s: clampSeconds(Number(v.timeout_s) || 30),
           checks: Array.isArray(v.checks) ? v.checks : [], run_written: v.run_written !== false };
}

/** A new check of `kind`, under the first free `c<n>` id. */
function blankCheck(kind, existing) {
  const used = new Set(existing.map((c) => c.id));
  let n = existing.length + 1;
  while (used.has(`c${n}`)) n += 1;
  return { kind, id: `c${n}` };
}

/** The control for one parameter, by its declared type; `set` gets its value, null for unset. */
function paramInput(name, type, current, set) {
  const input = (attrs, read) => {
    const node = el("input", { ...attrs, onchange: () => set(read(node)) });
    return node;
  };
  if (type === "bool") {
    return input({ type: "checkbox", checked: Boolean(current) }, (n) => n.checked || null);
  }
  if (type === "int") {
    return input({ type: "number", value: current ?? "", style: "width:90px",
      "data-nopersist": true },
      (n) => (n.value === "" ? null : Number(n.value)));
  }
  if (type === "list") {
    const item = name === "days" ? Number : String;          // weekdays are numbers
    return input({ type: "text", value: (current || []).join(", "), placeholder: "comma-separated",
      "data-nopersist": true },
      (n) => n.value.split(",").map((s) => s.trim()).filter(Boolean).map(item));
  }
  return input({ type: "text", value: current ?? "", placeholder: type === "secret" ? "SECRET_NAME" : "",
      "data-nopersist": true },
    (n) => n.value.trim());
}

/** One parameter of `check`, edited in place; an empty value leaves the parameter out. */
function paramField(check, name, spec, onEdit) {
  const set = (v) => {
    if (v === "" || v === null || (Array.isArray(v) && !v.length)) delete check[name];
    else check[name] = v;
    onEdit();
  };
  return el("label", { class: "gate-param" },
    el("span", { class: "small" }, name.replaceAll("_", " "),
      spec.required ? el("span", { class: "gate-required", title: "required" }, " *") : null),
    paramInput(name, spec.type, check[name], set),
    el("span", { class: "faint small" }, spec.help));
}

/** gateEditor({ slug, value, onChange }) → node. `value` is the draft `run_gate`: `{ enabled,
 *  timeout_s, checks, run_written }`; `onChange(gate)` reports an edit. */
export function gateEditor({ slug, value, onChange }) {
  const gate = normalize(value);
  const tester = gateTester(slug);
  const node = el("div", { class: "gate-editor", "data-gate-editor": "" },
    el("div", { class: "muted small" }, "loading the gate's checks…"));
  const report = () => onChange(structuredClone(gate));

  loadKinds().then(render).catch((err) => node.replaceChildren(el("div", { class: "muted small" },
    "could not load the gate's check vocabulary — ", String(err.message || err))));

  function render(kinds) {
    const change = (edit) => { edit(); report(); render(kinds); };
    const { checks } = gate;
    node.replaceChildren(
      switchRow({ "data-gate-enabled": "", checked: gate.enabled, disabled: !checks.length },
        "gate scheduled fires — start a run only when a check finds work",
        (on) => change(() => { gate.enabled = on; })),
      el("div", { class: "faint small gate-explain" }, ALWAYS_RUNS),
      switchRow({ "data-gate-run-written": "", checked: gate.run_written },
        "let each run write the checks for the next fire (state/next-gate.json) — "
        + "they replace the checks below for that fire; this gate's max_quiet stays the floor",
        (on) => change(() => { gate.run_written = on; })),
      checks.length
        ? el("div", { class: "gate-checks" }, ...checks.map((c, i) => checkRow(c, i, kinds, change)))
        : el("div", { class: "muted small mt" },
            "no checks — every scheduled fire starts a run. Add the check that says whether "
            + "there is work, then tick the box."),
      el("div", { class: "row mt", style: "gap:10px;flex-wrap:wrap;align-items:center" },
        addSelect(kinds, change),
        timeoutField(change),
        el("button", { class: "btn", type: "button", "data-gate-test": "", disabled: !checks.length,
          onclick: (e) => tester.run(e.currentTarget, gate) }, "Test the gate now")),
      tester.result);
  }

  function addSelect(kinds, change) {
    const hasScript = gate.checks.some((c) => c.kind === SCRIPT);      // a routine has one script
    const add = el("select", { "data-gate-add": "", "data-nopersist": true, onchange: () => {
      if (!add.value) return;
      change(() => {
        gate.checks.push(blankCheck(add.value, gate.checks));
        if (gate.checks.length === 1) gate.enabled = true;   // the first check switches it on
      });
    } },
    el("option", { value: "" }, "+ add a check…"),
    ...Object.entries(kinds).filter(([kind]) => kind !== SCRIPT || !hasScript)
      .map(([kind, spec]) => el("option", { value: kind }, `${kindLabel(kind)} — ${spec.meaning}`)));
    return add;
  }

  function timeoutField(change) {
    const input = el("input", { type: "number", min: "1", max: "300", "data-nopersist": true,
      value: String(gate.timeout_s), style: "width:76px", "data-gate-timeout": "",
      onchange: () => change(() => { gate.timeout_s = clampSeconds(Number(input.value) || 30); }) });
    return el("label", { class: "row", style: "gap:6px;align-items:center" },
      el("span", { class: "faint small" }, "answer within"), input,
      el("span", { class: "faint small" }, "seconds"));
  }

  function checkRow(check, index, kinds, change) {
    const spec = kinds[check.kind] || { meaning: "unknown check", params: {} };
    const params = Object.entries(spec.params).map(([name, p]) => paramField(check, name, p, report));
    // the id the gate records each answer under, `c<n>` where the check names none: the setup
    // check's row about ONE check lands here
    return el("div", { class: "gate-check panel", "data-gate-check": check.kind,
      "data-gate-check-id": check.id || `c${index + 1}` },
      el("div", { class: "row spread", style: "gap:8px" },
        el("div", {},
          el("span", { class: "ref-tag" }, kindLabel(check.kind)),
          el("span", { class: "muted small", style: "margin-left:8px" }, spec.meaning)),
        el("button", { class: "btn small danger", type: "button", onclick: () => change(() => {
          gate.checks.splice(index, 1);
          if (!gate.checks.length) gate.enabled = false;
        }) }, "remove")),
      params.length ? el("div", { class: "gate-params" }, ...params) : null,
      check.kind === SCRIPT ? gateScript(slug) : null);
  }

  return node;
}

function switchRow(attrs, label, set) {
  const box = el("input", { type: "checkbox", ...attrs, onchange: () => set(box.checked) });
  return el("label", { class: "row", style: "gap:8px" }, box, el("span", {}, label));
}
