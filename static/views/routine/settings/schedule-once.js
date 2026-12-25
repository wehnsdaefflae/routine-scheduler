// The "Schedule once" card: arm ONE future run at a picked instant, see what is armed, cancel it.
// The server records the request; the daemon fires it once and removes it (docs/schedule-once.md).

import { api } from "/static/data/api.js";
import { confirmDialog } from "/static/components/ui/dialog.js";
import { newestRead } from "/static/lib/latest.js";
import { act, el, toast, toastError, when } from "/static/lib/util.js";

export function scheduleOnceCard(slug) {
  const url = `/api/routines/${slug}/schedule-once`;
  const body = el("div", { class: "oneshot-body" });
  const reads = newestRead();
  refresh();
  return el("div", { class: "panel" },
    el("div", { class: "muted small", style: "margin-bottom:8px" },
      "fire this routine ONCE at a chosen time, then never again — the gap between the ",
      "schedule (repeats) and Run now (immediate). The daemon fires it at the instant below ",
      "and removes it; nothing to clean up."),
    body);

  async function refresh() {
    const isNewest = reads.begin();
    let state;
    try { state = await api(url); }
    catch (err) { if (isNewest() && body.isConnected) toastError(err); return; }
    if (isNewest()) render(state);
  }

  function render({ armed = [], fires, last_fired: lastFired }) {
    body.replaceChildren(
      armed.length
        ? el("div", {}, ...armed.map(row))
        : el("div", { class: "muted small" }, "no one-shot armed — this routine fires on schedule or manually only"),
      fires ? el("div", { class: "muted small mt" },
        `fired ${fires}× as a one-shot · last `, lastFired ? when(lastFired) : "never") : "",
      armForm());
  }

  function row(o) {
    const drop = el("button", { class: "btn small danger",
      onclick: () => act(drop, () => cancel(o)) }, "cancel");
    return el("div", { class: "oneshot-row", style: "padding:8px 0;border-bottom:1px solid var(--rule)" },
      el("div", { class: "row spread", style: "margin-bottom:4px" },
        el("div", { class: "row", style: "gap:10px" },
          el("span", { class: "ref-tag" }, "one-shot"),
          el("span", { title: o.fire_at }, "fires ", when(o.fire_at)),
          el("span", { class: "muted small" }, o.id)),
        drop),
      o.reason ? el("div", { class: "muted small" }, o.reason) : "",
      el("div", { class: "muted small" }, `armed by ${o.requested_by || "?"}`));
  }

  function armForm() {
    const at = el("input", { type: "datetime-local", class: "code oneshot-at" });
    const reason = el("input", { type: "text", placeholder: "reason (optional)",
      class: "oneshot-reason", style: "flex:1;min-width:180px" });
    // act() sends one request a press: the server arms every request it is handed
    const add = el("button", { class: "btn primary",
      onclick: () => act(add, () => arm(at.value, reason.value)) }, "arm one-shot");
    return el("div", { class: "row mt", style: "gap:8px;flex-wrap:wrap;align-items:center" },
      at, reason, add);
  }

  /** `local` is the picker's naive local time; the server takes an absolute instant. */
  async function arm(local, reason) {
    if (!local) { toast("pick a date & time first", 3000, { error: true }); return; }
    await api(url, { method: "POST", body: { fire_at: new Date(local).toISOString(), reason } });
    toast("one-shot armed");
    refresh();
  }

  async function cancel(o) {
    if (!(await confirmDialog(`Cancel the one-shot armed for ${new Date(o.fire_at).toLocaleString()}? It will not fire.`,
                              { confirmLabel: "cancel one-shot" }))) return;
    await api(`${url}/${o.id}`, { method: "DELETE" });
    toast("one-shot cancelled");
    refresh();
  }
}
