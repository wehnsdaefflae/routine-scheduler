// The RUN GATE editor: the checks that decide whether a scheduled fire becomes a run at all.
//
// A gate is a list of CHECKS (`run_gate.checks`), each one a known question with parameters —
// "is there unread mail from these senders?", "did this page change?" — rendered here from the
// vocabulary the server publishes (GET /api/gate/kinds), so a kind cannot exist on one side
// only. The routine's own `scripts/admit.py` is one more check (kind `script`), edited in place
// below its row, not the only way to have a gate.
//
// The editor edits a VALUE, never the server: every change goes to `onChange`; the page's one
// "accept changes" saves it with everything else. The exception is "Test the gate now",
// which asks the server what a fire WOULD do with the gate as shown — saved or not — through
// the real admission path and starts no run.

import { api } from "/static/data/api.js";
import { act, el } from "/static/lib/util.js";

const ADMIT = "scripts/admit.py";

// What every gate does before its checks are asked — said once, where the checks are listed,
// because a person deciding whether a gate is safe needs to know what it can never skip.
const ALWAYS_RUNS = "A fire always becomes a run when a message or an answer is waiting, when "
  + "the last run did not finish ok, or when the recipe or settings changed since then. "
  + "Otherwise the fire is skipped only if EVERY check knows there is nothing to do — a check "
  + "that cannot tell (a mailbox that refuses the login, a page that times out) counts as work.";

const ADMIT_TEMPLATE = `"""Admission check for this routine: is there work for this fire?

net: none
secrets: (none)
fs: none
"""
import json
import sys

ctx = json.loads(sys.argv[1])     # {version, routine, run_id, reason}
work = True                       # decide here — and when unsure, say run
print(json.dumps({"version": 1, "decision": "run" if work else "skip",
                  "reason": "why, in one sentence"}))
`;

// One read of the vocabulary per tab — but never of a FAILED read: the cache held the rejected
// promise, so one refused fetch broke every gate editor in the tab until a reload.
let kindsCache = null;
async function loadKinds() {
  kindsCache ??= api("/api/gate/kinds").then((d) => d.kinds)
    .catch((err) => { kindsCache = null; throw err; });
  return kindsCache;
}

/**
 * gateEditor({ slug, value, onChange }) → { node, set(value) }
 * `value` is the routine's run_gate: { enabled, timeout_s, checks: [...] }.
 */
export function gateEditor({ slug, value, onChange }) {
  let gate = normalize(value);
  let kinds = null;
  const node = el("div", { class: "gate-editor", "data-gate-editor": "" });
  const result = el("div", { class: "gate-result", hidden: true });

  loadKinds().then((k) => { kinds = k; render(); })
    .catch((err) => { node.replaceChildren(el("div", { class: "muted small" },
      "could not load the gate's check vocabulary — ", String(err.message || err))); });
  node.replaceChildren(el("div", { class: "muted small" }, "loading the gate's checks…"));

  function change() { onChange?.(structuredClone(gate)); render(); }

  function render() {
    if (!kinds) return;
    const enabled = el("input", { type: "checkbox", "data-gate-enabled": "",
      checked: gate.enabled || null,
      disabled: gate.checks.length ? null : "",
      onchange: () => { gate.enabled = enabled.checked; change(); } });
    // whether the LAST RUN may write the next fire's checks (rsched/scheduling/gates/next_gate.py) — on by
    // default; off, the checks below are asked on every fire and no run is asked for its own
    const written = el("input", { type: "checkbox", "data-gate-run-written": "",
      checked: gate.run_written ? "" : null,
      onchange: () => { gate.run_written = written.checked; change(); } });
    const timeout = el("input", { type: "number", min: "1", max: "300", "data-nopersist": true,
      value: String(gate.timeout_s), style: "width:76px", "data-gate-timeout": "",
      onchange: () => { gate.timeout_s = clamp(Number(timeout.value) || 30); change(); } });
    const add = el("select", { "data-gate-add": "", "data-nopersist": true,
      onchange: () => {
        if (!add.value) return;
        gate.checks.push(blankCheck(add.value, gate.checks));
        if (gate.checks.length === 1) gate.enabled = true;   // the first check switches it on
        change();
      } },
      el("option", { value: "" }, "+ add a check…"),
      ...Object.entries(kinds)
        .filter(([kind]) => kind !== "script" || !gate.checks.some((c) => c.kind === "script"))
        .map(([kind, spec]) => el("option", { value: kind }, `${label(kind)} — ${spec.meaning}`)));
    node.replaceChildren(
      el("label", { class: "row", style: "gap:8px" }, enabled,
        el("span", {}, "gate scheduled fires — start a run only when a check finds work")),
      el("div", { class: "faint small gate-explain" }, ALWAYS_RUNS),
      el("label", { class: "row", style: "gap:8px" }, written,
        el("span", {}, "let each run write the checks for the next fire (state/next-gate.json) — "
          + "they replace the checks below for that fire; this gate's max_quiet stays the floor")),
      gate.checks.length
        ? el("div", { class: "gate-checks" }, ...gate.checks.map((c, i) => checkRow(c, i)))
        : el("div", { class: "muted small mt" },
            "no checks — every scheduled fire starts a run. Add the check that says whether "
            + "there is work, then tick the box."),
      el("div", { class: "row mt", style: "gap:10px;flex-wrap:wrap;align-items:center" },
        add,
        el("label", { class: "row", style: "gap:6px;align-items:center" },
          el("span", { class: "faint small" }, "answer within"), timeout,
          el("span", { class: "faint small" }, "seconds")),
        el("button", { class: "btn", type: "button", "data-gate-test": "",
          disabled: gate.checks.length ? null : "", onclick: test },
          "Test the gate now")),
      result);
  }

  function checkRow(check, index) {
    const spec = kinds[check.kind] || { meaning: "unknown check", params: {} };
    const params = Object.entries(spec.params).map(([name, p]) => field(check, name, p));
    // the id the gate records each answer under — the gate's `c<n>` when the check names none —
    // so a setup-surface row about ONE check (`edit_gate`) lands on that check's row
    return el("div", { class: "gate-check panel", "data-gate-check": check.kind,
      "data-gate-check-id": check.id || `c${index + 1}` },
      el("div", { class: "row spread", style: "gap:8px" },
        el("div", {},
          el("span", { class: "ref-tag" }, label(check.kind)),
          el("span", { class: "muted small", style: "margin-left:8px" }, spec.meaning)),
        el("button", { class: "btn small danger", type: "button",
          onclick: () => {
            gate.checks.splice(index, 1);
            if (!gate.checks.length) gate.enabled = false;
            change();
          } }, "remove")),
      params.length ? el("div", { class: "gate-params" }, ...params) : null,
      check.kind === "script" ? scriptPanel() : null);
  }

  function field(check, name, p) {
    const current = check[name];
    const set = (v) => {
      if (v === "" || v === null || (Array.isArray(v) && !v.length)) delete check[name];
      else check[name] = v;
      onChange?.(structuredClone(gate));
    };
    let input;
    if (p.type === "bool") {
      input = el("input", { type: "checkbox", checked: current ? "" : null,
        onchange: () => set(input.checked || null) });
    } else if (p.type === "int") {
      input = el("input", { type: "number", value: current ?? "", style: "width:90px",
        "data-nopersist": true,
        onchange: () => set(input.value === "" ? null : Number(input.value)) });
    } else if (p.type === "list") {
      input = el("input", { type: "text", value: (current || []).join(", "), "data-nopersist": true,
        placeholder: "comma-separated",
        onchange: () => set(input.value.split(",").map((s) => s.trim()).filter(Boolean)
          .map((s) => (name === "days" ? Number(s) : s))) });
    } else {
      input = el("input", { type: "text", value: current ?? "", "data-nopersist": true,
        placeholder: p.type === "secret" ? "SECRET_NAME" : "",
        onchange: () => set(input.value.trim()) });
    }
    return el("label", { class: "gate-param" },
      el("span", { class: "small" }, name.replaceAll("_", " "),
        p.required ? el("span", { class: "gate-required", title: "required" }, " *") : null),
      input,
      el("span", { class: "faint small" }, p.help));
  }

  function scriptPanel() {
    const box = el("div", { class: "gate-script" });
    const open = el("button", { class: "btn small", type: "button",
      onclick: async () => {
        let content = ADMIT_TEMPLATE;
        try {
          content = (await api(`/api/routines/${slug}/file?path=${encodeURIComponent(ADMIT)}`))
            .content;
        } catch { /* no script yet — start from the template */ }
        const area = el("textarea", { class: "code", rows: "16", spellcheck: "false",
          "data-nopersist": true });
        area.value = content;
        // act(): one PUT per press. While a run is active the write is QUEUED to its end (D78-A),
        // and a test now would still ask the script as it was — so the note says which happened.
        const save = el("button", { class: "btn primary small", type: "button" }, `save ${ADMIT}`);
        save.onclick = () => act(save, async () => {
          const res = await api(`/api/routines/${slug}/file`, { method: "PUT",
            body: { path: ADMIT, content: area.value } });
          box.replaceChildren(open, el("span", { class: "muted small" }, res?.queued
            ? ` ${ADMIT} is written when the active run ends — test the gate after that`
            : ` saved ${ADMIT} — test the gate to see its answer`));
        });
        box.replaceChildren(area, el("div", { class: "row mt", style: "gap:8px" },
          save,
          el("button", { class: "btn small", type: "button",
            onclick: () => box.replaceChildren(open) }, "close")));
      } }, `edit ${ADMIT}`);
    box.replaceChildren(open, el("span", { class: "faint small", style: "margin-left:8px" },
      "the routine's own predicate: it receives the fire as JSON and prints ",
      el("code", {}, '{"version": 1, "decision": "run"|"skip", "reason": "…"}'),
      " and nothing else — extra keys are refused as hard as missing ones, so diagnostics go "
      + "on stderr. It runs in the routine's sandbox with only what its header declares; a "
      + "script that fails ADMITS the fire unjudged, never a skip. Saving the script is "
      + "immediate — it is a file of the routine, not a setting."));
    return box;
  }

  // A check can be a mailbox login, a page fetch or the routine's own script, so the button
  // rests while its test is out — a double-click asked them all twice. And only the NEWEST
  // test may paint: an edit re-renders an enabled button, and a slower test of the gate as it
  // stood before the edit used to land last and put that gate's verdict under this one.
  let testing = 0;
  async function test(e) {
    const mine = ++testing;
    const btn = e.currentTarget;
    btn.disabled = true;
    result.hidden = false;
    result.replaceChildren(el("div", { class: "muted small" }, "asking the checks…"));
    try {
      const r = await api(`/api/routines/${slug}/gate/test`, { method: "POST",
        body: { run_gate: gate } });
      if (mine !== testing) return;
      const verdict = { run: "a fire now would START a run", skip: "a fire now would be SKIPPED",
        error: "a fire now would RUN UNJUDGED" }[r.decision] || r.decision;
      // el() drops a null child; replaceChildren would print it — so the optional stderr block
      // rides a filtered list
      result.replaceChildren(...[
        el("div", { class: `gate-verdict gate-${r.decision}`, "data-gate-verdict": r.decision },
          verdict),
        el("div", { class: "small" }, r.reason),
        ...(r.checks || []).map(chipFor),
        ...notAsked(r).map((kind) => el("div",
          { class: "small gate-check-result gate-chip gate-chip-unasked",
            "data-gate-chip": "unasked", "data-gate-chip-kind": kind },
          el("span", { class: "ref-tag" }, label(kind)), " not asked — ",
          "an earlier check already found work, so the gate stopped there")),
        r.stderr ? el("pre", { class: "small gate-stderr" }, r.stderr) : null,
      ].filter(Boolean));
    } catch (err) {
      if (mine !== testing) return;
      result.replaceChildren(el("div", { class: "gate-verdict gate-error", "data-gate-verdict": "error" },
        "the test could not run"), el("div", { class: "small" }, String(err.message || err)));
    } finally {
      btn.disabled = false;
    }
  }

  return {
    node,
    set(next) { gate = normalize(next); render(); },
  };
}

function normalize(value) {
  const v = structuredClone(value || {});
  return { enabled: !!v.enabled, timeout_s: clamp(Number(v.timeout_s) || 30),
           checks: Array.isArray(v.checks) ? v.checks : [], run_written: v.run_written !== false };
}

function clamp(n) { return Math.min(300, Math.max(1, Math.round(n))); }

function blankCheck(kind, existing) {
  const used = new Set(existing.map((c) => c.id));
  let n = existing.length + 1;
  while (used.has(`c${n}`)) n += 1;
  return { kind, id: `c${n}` };
}

function label(kind) { return kind.replaceAll("_", " "); }

// One component's answer, COLOURED — green = this component would fire the run, red = it would
// not. Reading each chip's text to find the failing one is what the operator asked to stop
// doing, and colour is the only thing that survives a glance.
//
// Three states, not two. A check that could not establish its answer (a mailbox refusing the
// login, a page that timed out) is counted as WORK by the gate — deliberately: a wrong "skip"
// loses work silently. But painting it the same green as a check that genuinely found something
// would hide a broken check behind a run that starts anyway, which is the failure a colour is
// supposed to surface. It gets amber: the run would fire, and the reason is ignorance.
function chipFor(c) {
  const state = c.unknown ? "unknown" : (c.work ? "work" : "idle");
  const words = { work: "would fire — ", idle: "wouldn't fire — ",
                  unknown: "would fire, but could not tell — " }[state];
  return el("div", { class: `small gate-check-result gate-chip gate-chip-${state}`,
    "data-gate-chip": state, "data-gate-chip-kind": c.kind || "" },
    el("span", { class: "ref-tag" }, label(c.kind)), " ", words,
    stripPrefix(c.reason));
}

// The reason already says "could not check — …"; the chip's own words say it too, so drop the
// duplicate rather than printing the sentence twice.
function stripPrefix(reason) {
  return String(reason || "").replace(/^could not check — /, "");
}

// A gate stops at the first component that finds work (admission.decide asks the custom script
// only when no declarative check already said run), so the answer list can be SHORTER than the
// gate. The operator asked for the chips of all the components the complete gate consists of —
// a component silently missing from the list would read as one that passed.
function notAsked(r) {
  const answered = new Set((r.checks || []).map((c) => c.kind));
  return [...new Set(r.asked_of || [])].filter((kind) => !answered.has(kind));
}
