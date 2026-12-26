// The Routines page: the fleet, one line per routine — when it fires next, how its last run went, what
// waits on the operator — with the last day and the coming week above it. It is also where lanes are
// managed (docs/lanes-tags.md): a lane is a row, being an order its routines fire in.

import { moreMenu } from "/static/components/ui/more-menu.js";
import { api } from "/static/data/api.js";
import { act, el, emptyState, skeleton, storage, toast } from "/static/lib/util.js";
import { routineCard } from "/static/views/routines/card.js";
import { joinFleet } from "/static/views/routines/fleet.js";
import { lanesToolbar } from "/static/views/routines/lane-controls.js";
import { createListControls } from "/static/views/routines/list-controls.js";
import { mountRibbon } from "/static/views/routines/ribbon.js";
import { routineTable } from "/static/views/routines/table.js";
import { weekDrops } from "/static/views/routines/week-drops.js";
import { weekGrid } from "/static/views/routines/week-grid.js";

const WEEK_KEY = "rsched_dash_week";
const BUS_SETTLE_MS = 2000;           // a burst of bus events costs one read
const WEEK_MAX_AGE_MS = 5 * 60_000;   // a reconnect re-reads a week schedule older than this

// Events that move runs and lane chains, not the week's schedule.
const RUN_EVENTS = new Set(["run_started", "run_finished", "run_state"]);
// Events that change nothing here: a dock draws the first two, the Decisions badge the last.
const IGNORED_EVENTS = new Set(["llm_task", "llm_process", "question_answered"]);

function noModelNotice() {
  return el("div", { class: "panel warn", style: "margin:12px 0" },
    el("strong", {}, "No model connected — "),
    el("span", { class: "muted" }, "add an endpoint and set the system model in "),
    el("a", { href: "#/settings" }, "Settings"),
    el("span", { class: "muted" }, " to create or run routines."));
}

/** The pause, who holds it, and the way back. `by` is `paused_by` of /api/status: the operator
 *  alone, or the tools that drain the scheduler before a restart. */
function pausedNotice(by, onResume) {
  const resume = el("button", { class: "btn small primary", onclick: () => act(resume, onResume) },
    "▶ resume scheduling");
  return el("div", { class: "panel warn", style: "margin:12px 0" },
    el("strong", {}, "⏸ Scheduling is paused — "),
    el("span", { class: "muted" }, heldByOperator(by) ? "active routines pause after their current turn; no scheduled, triggered or one-shot runs fire, and a scheduled fire skipped while paused is not made up. Resume releases this global hold, not individual pauses. “▶ run now” still works. "
      : `held by ${by.join(", ")}, which lifts it after a restart or an update. Runs in progress go on; no scheduled, triggered or one-shot runs fire, and a scheduled fire skipped while paused is not made up. “Pause scheduling” keeps it paused after that; resume ends it now, and a tool still waiting for quiet gives up. “▶ run now” still works. `),
    resume);
}

function heldByOperator(by) {
  return by.includes("operator");
}

/** The week strip in its fold, closed until asked for and then remembered per browser. */
function weekFold(strip) {
  const fold = el("details", { class: "weekpanel", open: storage.get(WEEK_KEY) === "open" },
    el("summary", {}, "This week's schedule"), strip);
  fold.addEventListener("toggle", () => storage.set(WEEK_KEY, fold.open ? "open" : "closed"));
  return fold;
}

/** What the lane toolbar is built from. A live refresh that changes none of it leaves the toolbar, and
 *  a control open in it, alone; a chain's progress is on the lane's row instead. */
const toolbarInputs = (data) => data && JSON.stringify([data.default_on_failure, data.known_routines,
  (data.lanes || []).map((lane) => (lane.members || []).map((m) => m.slug))]);

/** Render the page into `view`; returns its teardown. */
export async function render(view) {
  let mounted = true;
  let latest = null;   // what the last painted read brought, for joining a week that lands after it
  let fleet = joinFleet({ routines: [], lanesData: null, week: null, llmReady: true });

  async function setPaused(paused) {
    await api("/api/settings/pause", { method: paused ? "POST" : "DELETE" });
    toast(paused ? "scheduling paused" : "scheduling resumed");
    await load();
  }
  const pauseBtn = el("button", { class: "btn small ghost", hidden: true,
    title: "pause active routines after their current turn and stop automatic starts — “run now” stays available",
    onclick: () => act(pauseBtn, () => setPaused(true)) }, "Pause scheduling");
  const lanesBar = el("div", {});
  const controls = createListControls({ onChange: () => paint(),
    note: (text) => { menu.note.textContent = text; } });
  const menu = moreMenu("filters, sort, view and lanes", [controls.bar, lanesBar]);
  const banner = el("div", {});
  const ribbonHost = el("div", {});
  const week = weekGrid(weekDrops({ fleet: () => fleet, reload: () => load() }));
  const weekPanel = weekFold(week.node);
  const body = el("div", { class: "mt" }, skeleton(), skeleton(), skeleton());
  view.append(
    el("div", { class: "page-head" },
      el("div", {}, el("h1", {}, "Routines")),
      el("div", { class: "row" }, pauseBtn, menu)),
    controls.search, banner,
    el("section", { class: "timeline" }, ribbonHost, weekPanel), body);
  const unmountRibbon = mountRibbon(ribbonHost);

  function list() {
    if (!fleet.routines.length) {
      return emptyState("◌", "No routines yet",
        "Create the first one with “+ new routine” — describe the task, answer a few questions, and it schedules itself.");
    }
    const shown = controls.shown(fleet.routines);
    if (!shown.length) {
      return emptyState("▢", "Nothing matches this filter", "Clear the filters above to see all routines.");
    }
    const page = { fleet, reload: load, repaint: paint, isMounted: () => mounted };
    if (!controls.asCards()) return routineTable(shown, page, controls);
    return el("div", { class: "grid" }, shown.map((r) => routineCard(r, page)));
  }

  function paint() {
    if (!latest) return;   // nothing read yet, so nothing to say about the fleet
    week.update(controls.matching(fleet.routines), fleet);
    weekPanel.hidden = !fleet.routines.length;
    body.replaceChildren(list());
  }

  let toolbarOf;   // the toolbarInputs() on screen
  function paintLanesBar({ lanesData }) {
    const inputs = toolbarInputs(lanesData);
    if (inputs === toolbarOf) return;
    toolbarOf = inputs;
    lanesBar.hidden = !lanesData;
    lanesBar.replaceChildren(...(lanesData ? [lanesToolbar(lanesData, { reload: load })] : []));
  }

  // Reads overlap — a bus event's, a click's, a reconnect's — and only the newest paints the routines.
  // The week schedule is dear and only some reads ask for it, so it keeps an order of its own: the
  // newest one read counts even when its read lost that race, and is drawn if the winner has painted.
  let newest = 0, painted = 0;
  let schedule = { read: 0, at: 0, week: null };

  function join() {
    fleet = joinFleet({ ...latest, week: schedule.week });
    paint();
  }

  async function load({ runsOnly = false } = {}) {
    if (!mounted) return;
    const read = ++newest;
    const withWeek = !(runsOnly && schedule.read && latest?.lanesData);
    let routines, status, lanesData, weekRead;
    try {
      // the list stands without the others: a failed read of one leaves its part of the page empty
      [routines, status, lanesData, weekRead] = await Promise.all([api("/api/routines"),
        api("/api/status").catch(() => ({})), api("/api/lanes").catch(() => null),
        withWeek ? api("/api/schedule/week").catch(() => null) : null]);
    } catch (err) {
      if (mounted && read === newest) {
        body.replaceChildren(emptyState("✕", "Couldn't reach the daemon", err.message));
      }
      return;
    }
    if (!mounted) return;
    const weekIsNews = withWeek && read > schedule.read;
    if (weekIsNews) schedule = { read, at: Date.now(), week: weekRead };
    if (read !== newest) {
      if (weekIsNews && painted > read) join();
      return;
    }
    painted = read;
    latest = { routines, lanesData, llmReady: status.llm_ready !== false };
    // A daemon older than this page does not say who: read it as the operator's.
    const by = status.paused_by || ["operator"];
    pauseBtn.hidden = status.paused && heldByOperator(by);   // the notice has the way back
    banner.replaceChildren(...(latest.llmReady ? [] : [noModelNotice()]),
      ...(status.paused ? [pausedNotice(by, () => setPaused(false))] : []));
    if (routines.length) controls.show();
    paintLanesBar(latest);
    join();
  }

  await load();

  let pending = null;
  const onBus = ({ detail }) => {
    const kind = detail?.event;
    if (IGNORED_EVENTS.has(kind)) return;
    // After a reconnect anything may have moved, but the daemon that restarted is at its coldest: the
    // week is read again only when it is old.
    const runsOnly = RUN_EVENTS.has(kind)
      || (kind === "reconnect" && Date.now() - schedule.at < WEEK_MAX_AGE_MS);
    clearTimeout(pending);
    pending = setTimeout(() => load({ runsOnly }), BUS_SETTLE_MS);
  };
  window.addEventListener("rsched-bus", onBus);
  return () => {
    mounted = false;
    window.removeEventListener("rsched-bus", onBus);
    clearTimeout(pending);
    unmountRibbon();
  };
}
