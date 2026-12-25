// The corner controls of a transcript row: ⧉ copies what the row says, 🐞 files it as a bug with the
// routine that owns the run. The report is filed in the OPERATOR's voice, pre-filled and editable: the
// row says what happened, and only the reader can say what is wrong with it.

import { api } from "/static/data/api.js";
import { openModal } from "/static/components/ui/dialog.js";
import { el, toast, toastError } from "/static/lib/util.js";

/** A copy button: ⧉, then ✓ for a moment — or ✕ where the browser denies the clipboard (an insecure
 *  origin, an unfocused page), which is a copy that did not happen and no error to report. */
export function copyBtn(getText, cls = "copy-msg", title = "copy message text") {
  const btn = el("button", { class: cls, title,
    onclick: async () => {
      let mark = "✓";
      try { await navigator.clipboard.writeText(getText()); } catch { mark = "✕"; }
      btn.textContent = mark;
      setTimeout(() => { btn.textContent = "⧉"; }, 1200);
    } }, "⧉");
  return btn;
}

/** A row's address as a person reads it back: which run, which turn, which call. A child run numbers
 *  its own turns, so it is named; else the address would point at a turn of its parent. */
export function rowAddress(ev, a, opts = {}) {
  const run = opts.runId ? `run ${opts.runId}` : opts.slug ? `routine ${opts.slug}` : "this run";
  const where = opts.sub ? `, child run ${opts.sub}` : "";
  const kind = a?.kind ? `${a.kind}${a.kind === "util" && a.name ? ` ${a.name}` : ""}` : "turn";
  return `${run}${where}, turn ${ev?.turn ?? "?"} (${kind})`;
}

/** Everything the row says: address, narration, brief, and the result once it is there. The result is
 *  read off the row at click time, because it lands in a later event than the action. */
function rowText(ev, a, turn, opts = {}, brief = "") {
  const out = [rowAddress(ev, a, opts)];
  if (a?.say) out.push(a.say);
  if (brief) out.push(`${a?.kind || ""}: ${brief}`.trim());
  const obs = turn?.querySelector?.(".obs");
  const said = obs ? obs.textContent.trim() : "";
  if (said) out.push(`result: ${said}`);
  return out.join("\n");
}

function bugBody(ev, a, turn, opts, brief) {
  return `The run transcript shows this, and it looks wrong:\n\n${rowText(ev, a, turn, opts, brief)}`
    + "\n\nWhat is wrong with it: ";
}

/** The editable report, saying which routine it goes to. A refusal is a toast, and the box stays open. */
function bugDialog(slug, prefill) {
  const box = el("textarea", { class: "bug-box", "data-nopersist": true });
  box.value = prefill;
  const send = el("button", { class: "btn primary" }, "queue it");
  const cancel = el("button", { class: "btn" }, "cancel");
  const msg = el("div", { class: "dlg-msg" }, `Report this row to ${slug}`);
  const note = el("div", { class: "faint small" },
    `filed as a report to ${slug} — it gets an R id, lands in that inbox, is read at its `
    + "next run, and is retractable until a run consumes it");
  const panel = el("div", { class: "panel" }, msg, note, box,
    el("div", { class: "row mt", style: "justify-content:flex-end; gap:8px" }, cancel, send));
  const close = openModal(panel, { label: msg, focus: box, onCancel: () => close() });
  cancel.onclick = () => close();
  send.onclick = async () => {
    const text = box.value.trim();
    if (!text) return;
    send.disabled = true;
    try {
      const r = await api(`/api/routines/${slug}/bug-reports`, { method: "POST", body: { text } });
      close();
      toast(r.delivery === "mid-run"
        ? `${r.report} filed for ${slug} — the RUNNING run picks it up at its next turn`
        : `${r.report} filed for ${slug} — read at its next run`);
    } catch (err) {
      send.disabled = false;
      toastError(`could not queue it: ${err.message}`);
    }
  };
}

/** The row's controls: ⧉ always, 🐞 where the mount names the routine that owns the run — without
 *  one there is nobody to report to. */
export function rowTools(ev, a, turn, opts = {}, brief = "") {
  const tools = [copyBtn(() => rowText(ev, a, turn, opts, brief), "row-copy",
                         "copy this row — its address, what was said and the result")];
  if (opts.slug) {
    tools.push(el("button", { class: "row-bug",
      title: `report this row as a bug — a message to ${opts.slug}, pre-filled and editable`,
      onclick: () => bugDialog(opts.slug, bugBody(ev, a, turn, opts, brief)) }, "🐞"));
  }
  return tools;
}
