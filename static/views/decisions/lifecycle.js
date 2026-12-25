// What disposes of an OPEN decision without answering it: decline (the first-class no), defer (a
// parked run goes on with its stated default, the question stays open) and snooze (hidden here for
// a while; runs still see it as open).
//
// The host builds these before its card exists, because the answer form takes them as extra
// controls, so every reference back into the card is a callback that runs at click time.

import { act, el } from "/static/lib/util.js";

const SNOOZES = [["60", "1 hour"], ["240", "4 hours"], ["1440", "1 day"], ["10080", "1 week"]];

/** The controls for one decision, as an array for the answer form's `extraControls`.
 *
 *  `post(verb, body)` sends one act of this card; `settle(label, note, cls)` replaces its controls
 *  with what became of it; `refresh()` repaints the list; `syncToolbar()` recounts it; `reason()`
 *  is the text in the answer box, which rides a decline so that declining stays ONE click. */
export function lifecycleControls(q, card = {}) {
  if (q.meta) return [];              // an audit decision lives in the report, not as a record
  return [declineButton(q, card),
          q.mode === "blocking" ? deferButton(q, card) : snoozeControl(q, card)].filter(Boolean);
}

/** The NO. Files the ordinary answer with `decision: "declined"`, so the asking routine matches a
 *  token instead of parsing prose. Absent for an access request, whose refusal is its own typed
 *  decision and whose record the route refuses to decline. */
function declineButton(q, { post, settle, syncToolbar, reason }) {
  if (q.type === "request") return null;
  const btn = el("button", { class: "btn small danger", "data-decline": "",
    title: "say NO: the decision leaves the open set as DECLINED and the routine that asked "
      + "reads it as a refusal — not as prose. Anything typed in the answer box rides along "
      + "as your reason" }, "decline");
  btn.onclick = () => act(btn, async () => {
    const why = (reason() || "").trim();
    const r = await post("decline", { reason: why });
    // marked in place: the answer waits in the inbox until the routine runs, so the card is still
    // listed and would read as if the click had done nothing
    Object.assign(q, { answered: true, decision: r.decision, reason: why, answer: r.text });
    settle("declined", "the routine that asked reads this as a refusal, not as prose", "failed");
    syncToolbar();
  }, "declined — the routine that asked reads it as a refusal");
  return btn;
}

function deferButton(q, { post, settle, syncToolbar }) {
  const btn = el("button", { class: "btn small",
    title: "unblock the run WITHOUT deciding — it continues on its stated default and the "
      + "question stays open for the next run" }, "defer to next run");
  btn.onclick = () => act(btn, async () => {
    await post("defer", {});
    settle("deferred to next run", "the run continues on its default — the question stays open");
    q.mode = "deferred";
    syncToolbar();
  }, "deferred — the run continues on its default");
  return btn;
}

/** Hide the card for a while, or bring a hidden one back. */
function snoozeControl(q, { post, refresh }) {
  if (q.snoozed) {
    const btn = el("button", { class: "btn small", title: "bring it back into the inbox now" },
      "unsnooze");
    btn.onclick = () => act(btn, async () => {
      await post("snooze", { minutes: 0 });
      q.snoozed = false;
      delete q.snoozed_until;
      refresh();
    }, "back in the inbox");
    return btn;
  }
  const sel = el("select", { class: "small", "data-nopersist": true,
    title: "hide this decision here for a while — the routine still sees it as open" },
    el("option", { value: "" }, "snooze…"),
    ...SNOOZES.map(([min, label]) => el("option", { value: min }, label)));
  sel.onchange = () => {
    const minutes = +sel.value;
    if (!minutes) return;
    sel.value = "";                 // a failed snooze leaves the menu unset
    act(sel, async () => {
      const r = await post("snooze", { minutes });
      q.snoozed = true;
      q.snoozed_until = r.snoozed_until;
      refresh();
    }, "snoozed — it waits under the Snoozed filter");
  };
  return sel;
}
