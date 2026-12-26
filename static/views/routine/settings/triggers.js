// TRIGGERS: fires on an outside event, beside the schedule. The one kind is the WEBHOOK: anyone
// holding its URL can post to it, and a burst becomes one run per cooldown window.
//
// The list is a setting, saved by the page's accept. The server mints a trigger's IDENTITY — its id
// and the token in its URL — so a new row has no URL until then. A row is matched to the trigger it
// stands for by what it configures, the way the accept matches them (settings/patch_merge.py): an
// edited cooldown therefore stands for a NEW trigger, and the row says that its URL will change.

import { el, toast, when } from "/static/lib/util.js";

const NEW_WEBHOOK = { type: "webhook", cooldown_s: 60 };
const COOLDOWN_HINT = "minimum seconds between trigger-initiated fires — events arriving "
  + "inside the window coalesce into one run";

const same = (row, t) => row.type === t.type
  && Number(row.cooldown_s ?? 0) === Number(t.cooldown_s ?? 0);

/** For each row the saved trigger it stands for, or null; no trigger is matched twice. */
function matched(rows, saved) {
  const pool = [...saved];
  return rows.map((row) => {
    const i = pool.findIndex((t) => same(row, t));
    return i < 0 ? null : pool.splice(i, 1)[0];
  });
}

/**
 * triggersEditor({ value, described, set }) → node
 * `value` is the draft `triggers` list; `described` the saved triggers with their id, URL path and
 * fire counts; `set(rows)` reports an edit.
 */
export function triggersEditor({ value, described = [], set }) {
  const rows = (value || []).map((r) => ({ ...r }));
  // what each row stood for when the editor opened: a row edited away from it says what that costs
  const origin = matched(rows, described);
  const body = el("div", { class: "triggers-body" });
  const change = (edit) => { edit(); render(); set(rows.map((r) => ({ ...r }))); };

  function render() {
    const live = matched(rows, described);
    body.replaceChildren(
      rows.length ? el("div", {}, ...rows.map((r, i) => triggerRow(r, {
        live: live[i], replaces: !live[i] && Boolean(origin[i]),
        onCooldown: (seconds) => change(() => { rows[i] = { ...r, cooldown_s: seconds }; }),
        onRemove: () => change(() => { rows.splice(i, 1); origin.splice(i, 1); }) })))
        : el("div", { class: "muted small" }, "no triggers — this routine fires on schedule "
            + "or when you start it; your answer to a question it asked and a report from another "
            + "routine wait for its next run"),
      el("div", { class: "row mt", style: "gap:8px;flex-wrap:wrap" },
        el("button", { type: "button", class: "btn",
          onclick: () => change(() => { rows.push({ ...NEW_WEBHOOK }); origin.push(null); }) },
          "+ add webhook trigger")));
  }

  render();
  return el("div", {},
    el("div", { class: "muted small", style: "margin-bottom:8px" },
      "fire this routine on an external EVENT, alongside the schedule: POST anything to a ",
      "webhook trigger's hook URL and the daemon queues one run — bursts and hits during an ",
      "active run coalesce into a single fire whose run receives every payload as a message. ",
      "The URL's token is the only auth on the hook: share it like a secret."),
    body);
}

/** One trigger. `live` is the saved trigger it stands for, null while it is new; `replaces` says that
 *  accepting it retires the one it was edited from. */
function triggerRow(t, { live, replaces, onCooldown, onRemove }) {
  return el("div", { class: "trigger-row", "data-trigger": live?.id || "new" },
    el("div", { class: "row spread", style: "margin-bottom:6px" },
      el("div", { class: "row", style: "gap:10px" },
        el("span", { class: "ref-tag" }, t.type),
        el("span", { class: "muted small" }, live ? live.id : "new — created when you accept")),
      el("button", { type: "button", class: "btn small danger", title: "remove this trigger — "
        + "on accept it stops firing; a webhook's URL stops working", onclick: onRemove }, "remove")),
    live ? hookUrl(`${location.origin}${live.url_path}`)
      : el("div", { class: replaces ? "tr-warn small" : "muted small" }, replaces
          ? "accepting this change mints a NEW hook URL — the current one stops working"
          : "its hook URL is minted when you accept"),
    el("div", { class: "row small", style: "gap:14px;flex-wrap:wrap;margin-top:4px" },
      cooldownField(t.cooldown_s ?? 0, onCooldown)),
    live ? el("div", { class: "row muted small", style: "gap:14px;flex-wrap:wrap" },
      el("span", {}, "last fired · ", live.last_fired ? when(live.last_fired) : "never"),
      el("span", {}, `fired events · ${live.events || 0}`),
      el("span", { title: "events recorded but not yet turned into a run (coalescing)" },
        `pending · ${live.pending || 0}`)) : null);
}

/** Edited in place; a value that is no whole number snaps back. */
function cooldownField(seconds, onCooldown) {
  const input = el("input", { type: "number", min: "0", value: String(seconds), class: "cooldown-in",
    style: "width:78px", title: COOLDOWN_HINT, "data-nopersist": true, onchange: () => {
      const next = parseInt(input.value, 10);
      if (Number.isFinite(next) && next >= 0) { onCooldown(next); return; }
      input.value = String(seconds);
      toast("cooldown is a whole number, 0 or more", 4000, { error: true });
    } });
  return el("label", { class: "row", style: "gap:5px;align-items:center", title: COOLDOWN_HINT },
    "cooldown", input, "s");
}

function hookUrl(url) {
  const input = el("input", { type: "text", readonly: true, value: url,
    class: "code", style: "flex:1;min-width:240px", onclick: (e) => e.target.select() });
  const copy = async () => {
    try { await navigator.clipboard.writeText(url); toast("hook URL copied"); }
    catch { input.select(); toast("clipboard blocked — URL selected, press Ctrl-C"); }
  };
  return el("div", { class: "row", style: "gap:8px;margin-bottom:6px" }, input,
    el("button", { type: "button", class: "btn small", onclick: copy }, "copy"));
}
