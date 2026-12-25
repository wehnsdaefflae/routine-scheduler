// The live cross-routine run feed: its filters, its tiles, and one row per run (activity-row.js).
//
// It is LAZY: nothing is read until `start()`, and once started every refresh is skipped while
// `isOpen()` says the section is shut, so a collapsed feed costs nothing. One load is in flight at a
// time, and a refresh asked for meanwhile runs once after it. The open-decisions tile reads the one
// store of that list (questions-store.js) and never fetches it.

import { undelivered } from "/static/components/decisions/taxonomy.js";
import { api } from "/static/data/api.js";
import { loadQuestions, subscribeQuestions } from "/static/data/questions-store.js";
import { toDate } from "/static/lib/format.js";
import { el, emptyState, skeleton, storage } from "/static/lib/util.js";
import { activityRow, isActive } from "/static/views/messages/activity-row.js";

const POLL_MS = 4000;
const BUS_DEBOUNCE_MS = 2000;
const DAY_S = 86400;
const WINDOW_KEY = "rsched_activity_window";
// each window's label and its length in seconds
const WINDOWS = { "24h": ["Last 24h", DAY_S], "7d": ["Last 7 days", 7 * DAY_S],
                  "30d": ["Last 30 days", 30 * DAY_S], all: ["All time", Infinity] };
const STATUSES = [["", "All statuses"], ["running", "Running"], ["waiting_user", "Waiting"],
                  ["finished", "Finished"], ["failed", "Failed"], ["aborted", "Aborted"]];
// These arrive several times a second during a busy run and change nothing this feed shows.
const IRRELEVANT_EVENTS = new Set(["llm_task", "llm_process"]);

function startedWithin(run, seconds) {
  if (seconds === Infinity) return true;
  const started = toDate(run.ts);
  return started !== null && (Date.now() - started.getTime()) / 1000 <= seconds;
}

function tile(value, label, cls, onclick) {
  return el("div", { class: `stat ${cls} click`, onclick },
    el("div", { class: "v" }, String(value)),
    el("div", { class: "l" }, label));
}

const select = (options, onchange) => {
  const node = el("select", {}, options.map(([value, label]) => el("option", { value }, label)));
  node.onchange = () => onchange(node.value);
  return node;
};

/** The feed: `{ node, start, dispose }`. The first `start()` loads and arms the refreshes, a later
 *  one only refreshes. */
export function activityFeed({ isOpen }) {
  const filters = { routine: "", status: "", window: storage.get(WINDOW_KEY) || "7d", search: "" };
  if (!WINDOWS[filters.window]) filters.window = "7d";
  let follow = true;               // "live-follow": refresh by itself
  const rows = new Map();          // run id → its row, kept across refreshes so an unfolded one stays
  let runs = [], names = {}, runningNow = 0, openDecisions = 0;
  let loaded = false, started = false, disposed = false;
  let inflight = false, again = false;
  let debounce = null, poll = null, unsubscribe = null;

  const tiles = el("div", { class: "stats" });
  const feed = el("div", { class: "feed" }, skeleton(), skeleton());
  const routineSel = select([["", "All routines"]],
    (value) => { filters.routine = value; drawFeed(); });
  const statusSel = select(STATUSES, (value) => { filters.status = value; drawFeed(); });
  const windowSel = select(Object.entries(WINDOWS).map(([key, [label]]) => [key, label]),
    (value) => { filters.window = value; storage.set(WINDOW_KEY, value); drawTiles(); drawFeed(); });
  windowSel.value = filters.window;
  const searchIn = el("input", { type: "text", class: "search",
    placeholder: "search routine · run · summary…" });
  searchIn.oninput = () => { filters.search = searchIn.value.trim().toLowerCase(); drawFeed(); };
  const followBox = el("input", { type: "checkbox", checked: true });
  followBox.onchange = () => { follow = followBox.checked; };
  const node = el("div", {}, tiles,
    el("div", { class: "logbar" }, routineSel, statusSel, windowSel, searchIn,
      el("label", { class: "row", style: "gap:6px;margin:0" }, followBox,
        el("span", { class: "faint small" }, "live-follow"))),
    feed);

  const nameOf = (slug) => names[slug] || slug;

  async function load() {
    if (inflight) { again = true; return; }
    inflight = true;
    try {
      const [routines, latest, status] = await Promise.all([
        api("/api/routines"), api("/api/runs?limit=300"), api("/api/status")]);
      names = Object.fromEntries(routines.map((r) => [r.slug, r.name]));
      runs = latest;
      runningNow = Object.keys(status.active_runs || {}).length;
      if (!loaded) offerRoutines(routines);
      loaded = true;
      if (!disposed) { drawTiles(); drawFeed(); }
    } catch {
      if (!loaded) feed.replaceChildren(emptyState("✕", "Couldn't reach the daemon",
        "The feed retries automatically while this page is open."));
    } finally {
      inflight = false;
      if (again) { again = false; if (!disposed && isOpen()) load(); }
    }
  }

  function offerRoutines(routines) {
    routineSel.append(...routines.map((r) => [r.slug, r.name || r.slug])
      .sort(([, a], [, b]) => a.localeCompare(b))
      .map(([slug, name]) => el("option", { value: slug }, name)));
  }

  function drawTiles() {
    const showStatus = (value) => () => {
      filters.status = value; statusSel.value = value; drawFeed();
    };
    const [, seconds] = WINDOWS[filters.window];
    const waiting = runs.filter((r) => r.state === "waiting_user").length;
    const failed = runs.filter((r) => r.state === "failed" && startedWithin(r, DAY_S)).length;
    tiles.replaceChildren(
      tile(runningNow, "running now", "live", showStatus("running")),
      tile(waiting, "waiting on you", "warn", showStatus("waiting_user")),
      tile(failed, "failed · 24h", "err", showStatus("failed")),
      tile(runs.filter((r) => startedWithin(r, seconds)).length, `runs · ${filters.window}`, "amber",
        showStatus("")),
      tile(openDecisions, "open decisions", "warn", () => { location.hash = "#/questions"; }));
  }

  function passes(run) {
    return (!filters.routine || run.routine === filters.routine)
      && (!filters.status || run.state === filters.status)
      && startedWithin(run, WINDOWS[filters.window][1])
      && (!filters.search || `${nameOf(run.routine)} ${run.routine} ${run.run_id} ${run.summary || ""}`
        .toLowerCase().includes(filters.search));
  }

  function drawFeed() {
    const shown = runs.filter(passes);
    const ids = new Set(shown.map((r) => r.run_id));
    for (const [id, row] of rows) if (!ids.has(id)) { row.dispose(); rows.delete(id); }
    feed.replaceChildren(...shown.map((run) => {
      const name = nameOf(run.routine);
      let row = rows.get(run.run_id);
      if (row) row.update(run, name);
      else rows.set(run.run_id, row = activityRow(run, name));
      return row.node;
    }));
    if (!shown.length) feed.append(runs.length
      ? emptyState("▢", "No runs match these filters", "Loosen the routine / status / window filters above.")
      : emptyState("◌", "No runs yet", "Nothing has executed. Fire one from a routine's “run now”."));
  }

  const onBus = (e) => {
    if (!follow || !isOpen() || IRRELEVANT_EVENTS.has(e?.detail?.event)) return;
    clearTimeout(debounce);
    debounce = setTimeout(load, BUS_DEBOUNCE_MS);
  };

  /** "Open" is what the header badge counts: unanswered, or answered and not yet delivered, and not
   *  snoozed. */
  function onQuestions({ items }) {
    openDecisions = items.filter((q) => (!q.answered || undelivered(q)) && !q.snoozed).length;
    if (loaded) drawTiles();
  }

  function start() {
    if (!started) {
      started = true;
      window.addEventListener("rsched-bus", onBus);
      // the bus speaks on transitions only, so a turn count moves by polling, and only while one can
      poll = setInterval(() => {
        if (follow && isOpen() && (runningNow || runs.some((r) => isActive(r.state)))) load();
      }, POLL_MS);
      unsubscribe = subscribeQuestions(onQuestions);
      loadQuestions().catch(() => { /* the daemon lamp reports the link */ });
    }
    load();
  }

  function dispose() {
    disposed = true;
    window.removeEventListener("rsched-bus", onBus);
    clearInterval(poll);
    clearTimeout(debounce);
    unsubscribe?.();
    for (const row of rows.values()) row.dispose();
    rows.clear();
  }

  return { node, start, dispose };
}
