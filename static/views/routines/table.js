// The routine table: one line per routine, answering "does anything need me?". Silence means fine: a
// word appears only for what needs the operator, and the rest is on the routine's and the run's page.
//
// A lane is a row too, opening onto its members in FIRE order, whatever the table is sorted by. A
// routine in a lane is listed there and nowhere else.

import { plural, waitPhrase } from "/static/lib/format.js";
import { WORKING } from "/static/lib/states.js";
import { asButton, el, storage, toast, toastError, when } from "/static/lib/util.js";
import { nameOf } from "/static/views/routines/fleet.js";
import { heartbeat } from "/static/views/routines/heartbeat.js";
import { laneControls, laneProgress } from "/static/views/routines/lane-controls.js";
import { movedMember, saveMembers } from "/static/views/routines/lane-members.js";
import { enableToggle, laneChip, laneSchedule, runNowButton, swatch }
  from "/static/views/routines/row-parts.js";

const LANES_OPEN_KEY = "rsched_dash_lanes_open";
// the column heads with the sort key of each; the keys without a column are in the ⋯ menu
const COLUMNS = [["Routine", "name"], ["Next", "next"], ["Last run", "activity"], ["History", null],
                 ["", null]];
const QUIET = new Set(["finished", "ok"]);

function nextCell(routine, fleet) {
  if (routine.retired) {
    return el("span", { title: "its finish line is reached — this routine is done and no longer "
      + "fires. Change its finish line (its Goal settings) to bring it back." }, "Done");
  }
  if (!routine.enabled) return el("span", { title: "paused — nothing fires until resumed" }, "Off");
  const schedule = laneSchedule(routine, fleet) || routine.schedule_desc || "Manual";
  return el("span", { title: schedule },
    routine.next_fire ? when(routine.next_fire, { mode: "rel" }) : schedule);
}

function lastCell({ last_run: last, active_run: active, open_questions: open }) {
  const waiting = open ? el("a", { class: "word summons", href: "#/questions",
    title: "open questions waiting for you" }, waitPhrase(open)) : null;
  if (active) return [el("a", { class: "word live", href: `#/run/${active}` }, "running now"), waiting];
  if (!last) return [el("span", { class: "faint" }, "Never"), waiting];
  return [el("a", { href: `#/run/${last.run_id}` }, when(last.ts, { mode: "rel" })),
    QUIET.has(last.state) ? null
      : el("span", { class: `word ${last.state === "failed" ? "err" : "warn"}` }, last.state),
    waiting];
}

function routineRow(routine, page, extraCls = "") {
  const r = routine;
  const cls = [WORKING.has(r.active_state) ? "live" : "",
    r.active_state === "waiting_user" ? "attention" : "",
    r.enabled && !r.retired ? "" : "disabled-row", extraCls].filter(Boolean).join(" ");
  return el("tr", { class: cls },
    el("td", {}, swatch(r.slug), el("a", { href: `#/routine/${r.slug}` }, nameOf(r)),
      laneChip(r, page)),
    el("td", { class: "muted" }, nextCell(r, page.fleet)),
    el("td", { class: "last-cell" }, lastCell(r)),
    el("td", { class: "hb-cell" }, r.recent_runs?.length ? heartbeat(r.recent_runs) : null),
    el("td", { class: "row-actions" },
      r.active_run
        ? el("a", { class: "btn small", href: `#/run/${r.active_run}`, title: "watch the live run" }, "◉")
        : runNowButton(r, page, { cls: "btn small", icon: true }),
      enableToggle(r, page, { icon: true })));
}

/** Make a lane's member rows the way to reorder it: a row dropped on the upper half of a sibling fires
 *  before it, on the lower half after it. `rows` is slug -> its <tr>. */
function wireReorder(lane, rows, page) {
  let dragged = null;   // the slug being dragged; null for a row of another lane
  for (const [slug, tr] of rows) {
    tr.draggable = true;
    tr.dataset.dragMember = slug;
    tr.ondragstart = (e) => {
      dragged = slug;
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", slug);
    };
    tr.ondragend = () => { dragged = null; };
    tr.ondragover = (e) => {
      if (!dragged || dragged === slug) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      tr.classList.add("drop-here");
    };
    tr.ondragleave = () => tr.classList.remove("drop-here");
    tr.ondrop = async (e) => {
      e.preventDefault();
      tr.classList.remove("drop-here");
      const moved = dragged;
      dragged = null;
      if (!moved || moved === slug) return;
      const box = tr.getBoundingClientRect();
      const order = movedMember(lane.members, moved, slug, e.clientY >= box.top + box.height / 2);
      try {
        await saveMembers(lane.id, order);
        toast(`“${lane.name}” fire order: ${order.join(" → ")}`);
      } catch (err) { toastError(err); }
      page.reload();
    };
  }
}

/** A lane's own row: its name opens and closes it, its controls act on the whole lane. */
function laneRow(lane, { open, shown, toggle, page }) {
  const { lanesData } = page.fleet;
  const progress = laneProgress(lane.record, lanesData);
  return el("tr", { class: "lane-row", "data-lane-row": lane.id },
    // the whole cell opens on a click; the name in it is the keyboard's way to the same toggle
    el("td", { colSpan: COLUMNS.length, onclick: toggle,
               title: open ? "collapse this lane's rows" : "expand this lane's member rows" },
      el("div", { class: "row", style: "justify-content:space-between;align-items:center;gap:8px" },
        el("span", { ...asButton(toggle), "aria-expanded": String(open) },
          el("span", { class: "tri" }, open ? "▾ " : "▸ "),
          `⛓ ${lane.name}`,
          lane.paused ? el("span", { class: "muted small", "data-lane-paused": "",
            style: "margin-left:8px" }, "⏸ paused") : null,
          el("span", { class: "faint small", style: "margin-left:8px" }, plural(shown, "routine")
            + (lane.cron && !lane.paused ? `, ${lane.schedule_desc}` : "")),
          progress ? el("span", { style: "margin-left:8px" }, progress) : null),
        el("span", { class: "row lane-actions", style: "gap:6px" },
          laneControls(lane.record, lanesData, { reload: page.reload })))));
}

/** A lane's row and, when open, its members' rows. Which lanes are open is remembered by ID, so a
 *  rename does not close one. */
function laneRows(lane, members, page) {
  const openLanes = new Set(JSON.parse(storage.get(LANES_OPEN_KEY) || "[]"));
  const open = openLanes.has(lane.id);
  const toggle = (e) => {
    if (!openLanes.delete(lane.id)) openLanes.add(lane.id);
    storage.set(LANES_OPEN_KEY, JSON.stringify([...openLanes]));
    page.repaint();
    // the repaint rebuilt the table: put a keyboard user back on this lane's toggle
    if (e?.type === "keydown") {
      document.querySelector(`[data-lane-row="${CSS.escape(lane.id)}"] [aria-expanded]`)?.focus();
    }
  };
  const head = laneRow(lane, { open, shown: members.length, toggle, page });
  if (!open) return [head];
  const rows = new Map(members.map((r) => [r.slug, routineRow(r, page, "lane-member")]));
  wireReorder(lane, rows, page);
  return [head, ...rows.values()];
}

/** The table of `shown`, the routines that pass the filters, in their order. `sortArrow(key)` and
 *  `sortBy(key)` serve the column heads; `page` is as row-parts.js describes it. */
export function routineTable(shown, page, { sortArrow, sortBy }) {
  const { lanes, laneOf } = page.fleet;
  const bySlug = new Map(shown.map((r) => [r.slug, r]));
  const head = COLUMNS.map(([label, key]) => (key
    ? el("th", { style: "cursor:pointer", title: "sort by this column (click again to reverse)",
                 onclick: () => sortBy(key) }, label + sortArrow(key))
    : el("th", {}, label)));
  const rows = lanes.flatMap((lane) => {
    const members = lane.members.map((slug) => bySlug.get(slug)).filter(Boolean);
    // A lane whose members are all filtered out goes with them. One with NO members stays: its row
    // is the only way back into its editor.
    return lane.members.length && !members.length ? [] : laneRows(lane, members, page);
  });
  rows.push(...shown.filter((r) => !laneOf.has(r.slug)).map((r) => routineRow(r, page)));
  return el("div", { class: "panel", style: "padding:0" },
    el("div", { class: "tablewrap" },
      el("table", { class: "list stack" },
        el("thead", {}, el("tr", {}, head)), el("tbody", {}, rows))));
}
