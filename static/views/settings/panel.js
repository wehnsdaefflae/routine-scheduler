// What every Settings section builds its panel from: the frame that loads and repaints it, the
// ways a save, a test and a delete report, and the few nodes the sections share. A failed read is
// painted into its own section's panel and never rejects, so it cannot take down the page that
// holds Secrets, where a broken endpoint is repaired.

import { api } from "/static/data/api.js";
import { newestRead } from "/static/lib/latest.js";
import { confirmDialog } from "/static/components/ui/dialog.js";
import { act, el, skeleton, toast } from "/static/lib/util.js";

/** Append a section's box to `view`, load `url` into it and hand the answer to
 *  `render(box, data, reload)`. The box is appended BEFORE the first await: page.js appends the
 *  sections in page order and awaits their loads together. `reload` repeats the read, for a
 *  control that changed what the section shows; only the newest read paints, and none once the
 *  page is gone. `cls` is the box's class, for a section whose cards are the panels. */
export async function panelSection(view, url, skel, render, { cls = "panel" } = {}) {
  const box = el("div", { class: cls }, skel ? skeleton(skel) : null);
  view.append(box);
  const reads = newestRead();
  async function reload() {
    const isNewest = reads.begin();
    const mayPaint = () => isNewest() && box.isConnected;
    let data;
    try { data = await api(url); }
    catch (err) {
      if (mayPaint()) box.replaceChildren(el("div", { class: "muted" }, err.message));
      return;
    }
    if (mayPaint()) await render(box, data, reload);
  }
  await reload();
}

/** Say how a save of a config block landed. The write is done either way; `problems` is what the
 *  loader now reports about the whole config, and must not read as plain success. */
export function savedToast(res, okMsg) {
  const problems = res?.problems || [];
  if (!problems.length) { toast(okMsg); return; }
  toast(`${okMsg} — but the config now reports: ${problems.join("; ")}`, 8000, { error: true });
}

/** The secret typed into `input`, which is emptied at once: the value leaves the page with the one
 *  request that carries it, so a refused save keeps every other field and never this one. */
export function takeSecret(input) {
  const value = input.value;
  input.value = "";
  return value;
}

/** A delete that asks first, says what went and repaints. `path` is the DELETE's address. */
export function deleteButton({ path, ask, said = "", reload, label = "delete",
                               confirmLabel = "delete", title = null }) {
  const btn = el("button", { class: "btn small danger", title }, label);
  btn.onclick = () => act(btn, async () => {
    if (!(await confirmDialog(ask, { confirmLabel }))) return;
    const res = await api(path, { method: "DELETE" });
    if (said) savedToast(res, said);
    await reload();
  });
  return btn;
}

/** Write an outcome into `line`: green when `ok`, red when not, plain (`null`) while it is open. */
export function showOutcome(line, ok, text) {
  line.style.color = ok === null ? "" : ok ? "var(--ok)" : "var(--err)";
  line.textContent = text;
}

/** Run a check whose outcome belongs beside its button, not in a toast: `ask` resolves
 *  `{ ok, text, title }`, and a request that fails reads as a failed check. */
export async function runCheck(btn, line, busyText, ask) {
  btn.disabled = true;
  showOutcome(line, null, busyText);
  try {
    const { ok, text, title = "" } = await ask();
    showOutcome(line, ok, text);
    line.title = title;
  } catch (err) { showOutcome(line, false, `✗ ${err.message}`); }
  btn.disabled = false;
}

/** A button that copies `text`. A page served over plain http has no clipboard, and says so. */
export function copyButton(text, said) {
  return el("button", { class: "btn small", style: "margin-left:8px", onclick: async () => {
    try { await navigator.clipboard.writeText(text); toast(said); }
    catch { toast("clipboard blocked — select the text and press Ctrl-C", 4000, { error: true }); }
  } }, "copy");
}

/** The caption over one part of a panel. */
export const partHead = (text) => el("div", { class: "mt small", style: "font-weight:600" }, text);

/** A table of `rows`, which stacks on a phone. */
export const rowTable = (rows) => el("div", { class: "tablewrap" },
  el("table", { class: "list stack" }, el("tbody", {}, rows)));
