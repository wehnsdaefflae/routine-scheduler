// The lane controls of the Routines page outside the editor: the buttons on a lane's row, how far its
// running chain has got, and the toolbar that creates lanes. `data` is the /api/lanes payload,
// `reload()` re-reads the page after a change.

import { api } from "/static/data/api.js";
import { act, el, toast } from "/static/lib/util.js";
import { openLaneCreate, openLaneEditor } from "/static/views/routines/lane-editor.js";

const chainOf = (lane, data) => (data.in_flight || {})[lane.id];

/** The buttons of a lane's row: run now, pause its schedule (only when it has one), edit. The row
 *  opens on a click, so none of theirs may reach it. */
export function laneControls(lane, data, { reload }) {
  const button = (attrs, label, onPress) => {
    const btn = el("button", { ...attrs, onclick: (e) => { e.stopPropagation(); onPress(btn); } }, label);
    return btn;
  };
  // refused or not, the lane may have changed meanwhile: the page is read again either way
  const change = (btn, request, said) => act(btn, async () => { await request(); toast(said); })
    .finally(reload);
  const flying = Boolean(chainOf(lane, data));
  const run = button({ class: "btn small", "data-lane-run": "",
    title: flying ? "a chain is already in flight" : "fire the members in order now",
    disabled: flying || !(lane.members || []).length }, "▶ run now",
  (btn) => change(btn, () => api(`/api/lanes/${lane.id}/run`, { method: "POST" }),
    `lane “${lane.name}” firing`));
  const pause = lane.cron ? button({ class: "btn small ghost", "data-lane-pause-toggle": "",
    title: lane.paused ? "resume this lane's schedule"
      : "stop the schedule from firing this lane — ▶ run now still works" },
  lane.paused ? "▶ resume" : "⏸ pause",
  (btn) => change(btn, () => api(`/api/lanes/${lane.id}`, { method: "PATCH",
    body: { paused: !lane.paused } }), `lane “${lane.name}” ${lane.paused ? "resumed" : "paused"}`))
    : null;
  const edit = button({ class: "btn small ghost", "data-lane-edit": "",
    title: "edit this lane: members, order, schedule, on-failure, delete" }, "✎",
  () => openLaneEditor(lane, data, { reload }));
  return [run, pause, edit].filter(Boolean);
}

/** How far the lane's running chain has got, in one line; null when none runs. */
export function laneProgress(lane, data) {
  const chain = chainOf(lane, data);
  if (!chain) return null;
  const slugs = (chain.members || []).map((m) => m.slug);
  const cursor = chain.cursor || 0;
  return el("span", { class: "muted small", "data-lane-progress": "" },
    `· ${Math.min(cursor + 1, slugs.length)}/${slugs.length}`,
    slugs[cursor] ? ` · ${slugs[cursor]}` : " · finishing…");
}

/** "＋ new lane", and folded beside it what a lane set to "inherit" does when a member fails. */
export function lanesToolbar(data, { reload }) {
  const onFailure = el("select", { "data-lanes-default": "" }, data.on_failure_vocab.map((v) =>
    el("option", { value: v, selected: v === data.default_on_failure }, v)));
  onFailure.onchange = () => act(onFailure, async () => {
    await api("/api/lanes/default", { method: "PUT", body: { default_on_failure: onFailure.value } });
    toast(`default on failure → ${onFailure.value}`);
  }).finally(reload);
  return el("div", { class: "row", style: "gap:8px;align-items:center;flex-wrap:wrap" },
    el("span", { class: "lbl" }, "⛓ lanes"),
    el("button", { class: "btn small", "data-lane-new": "",
      title: "a lane runs its routines in order, one after another",
      onclick: () => openLaneCreate(data, { reload }) }, "＋ new lane"),
    el("details", { class: "filter-more", "data-lane-defaults": "" },
      el("summary", {}, "instance default"),
      el("div", { class: "filter-more-body" },
        el("span", { class: "muted small" }, "on mid-chain failure:"), onFailure,
        el("span", { class: "muted small" }, "applies to any lane set to “inherit”"))));
}
