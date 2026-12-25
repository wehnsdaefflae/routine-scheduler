// Routines: the fleet, one line per routine — when it fires next, how its last run went, what
// waits on you. Also the lane-management surface (docs/lanes-tags.md): LANES are rows in the
// table, because a lane is a firing order over routines; a routine is in at most one.

import { api } from "/static/data/api.js";
import { routineRows } from "/static/views/routines/rows.js";
import { SORTS, STATE_BUCKETS, ordered, visible } from "/static/views/routines/filters.js";
import { lanesToolbar } from "/static/views/routines/lane-manage.js";
import { moreMenu } from "/static/components/ui/more-menu.js";
import { mountRibbon } from "/static/views/routines/ribbon.js";
import { cronToFriendly, specAtInstant } from "/static/components/settings/schedule.js";
import { weekGrid } from "/static/views/routines/week-grid.js";
import { el, emptyState, skeleton, storage, tagChip, toast, toastError } from "/static/lib/util.js";

const VIEW_KEY = "rsched_dash_view";
const SORT_KEY = "rsched_dash_sort";
const DIR_KEY = "rsched_dash_dir";
const WEEK_KEY = "rsched_dash_week";

export async function render(view) {
  const pauseBtn = el("button", { class: "btn small ghost", hidden: true,
    title: "pause active routines after their current turn and stop automatic starts — “run now” stays available",
    onclick: async () => {
      pauseBtn.disabled = true;
      try { await api("/api/settings/pause", { method: "POST" }); toast("scheduling paused"); await load(); }
      catch (err) { toastError(err); }
      pauseBtn.disabled = false;
    } }, "Pause scheduling");
  // The page's one job is "does anything need me?": the table. What a screen rarely needs —
  // state filters, sort, the card view, lane management — waits behind the ⋯ menu.
  const filterBar = el("div", { class: "filterbar" });
  const lanesBar = el("div", {});
  const menu = moreMenu("filters, sort, view and lanes", [filterBar, lanesBar]);
  const searchIn = el("input", { type: "search", class: "find", placeholder: "Find a routine",
    "aria-label": "find a routine by name, tag or description" });
  searchIn.oninput = () => { search = searchIn.value.trim().toLowerCase(); renderBody(); };
  view.append(
    el("div", { class: "page-head" },
      el("div", {}, el("h1", {}, "Routines")),
      el("div", { class: "row" }, pauseBtn, menu)),
    searchIn);
  const banner = el("div", {});
  // Week-strip drag ops (week-grid-drag.js): every drop PATCHes, then reloads so the strip
  // redraws from truth. Lane-membership PATCHes always carry the FULL member record list —
  // the API replaces it wholesale — and reschedules ride the same schedule.friendly PATCH
  // the editors use; a custom cron has no draggable shape and is refused with a pointer to
  // its editor. A drop moves only TIMING: what a routine may do and reach is untouched by
  // every one of these. `cards`/`serverTz` bind lazily — drops only happen after load()
  // filled them.
  const fmtFireAt = new Intl.DateTimeFormat(undefined, { weekday: "short", hour: "2-digit", minute: "2-digit" });
  const nameOf = (slug) => cards.find((c) => c.slug === slug)?.name || slug;
  const memberRecords = (order) => order.map((s) => ({ slug: s }));
  async function dropOp(fn, okMsg) {
    try { await fn(); toast(okMsg); } catch (err) { toastError(err); }
    await load();
  }
  // The handler NAMES are week-grid-drag.js's contract; the lane records they take are the
  // display shape renderBody hands the strip (slug members, not the store's records).
  const dragHandlers = {
    reorder: (lane, slug, target, after) => {
      const order = lane.members.filter((s) => s !== slug);
      order.splice(order.indexOf(target) + (after ? 1 : 0), 0, slug);
      return dropOp(() => api(`/api/lanes/${lane.id}`, { method: "PATCH",
        body: { members: memberRecords(order) } }),
        `${nameOf(slug)} → position ${order.indexOf(slug) + 1} in ${lane.name}`);
    },
    join: (lane, slug, from) => dropOp(async () => {
      // leave first: a routine is in at most one lane and the store refuses the second claim
      if (from) await api(`/api/lanes/${from.id}`, { method: "PATCH",
        body: { members: memberRecords(from.members.filter((s) => s !== slug)) } });
      await api(`/api/lanes/${lane.id}`, { method: "PATCH",
        body: { members: [...memberRecords(lane.members), { slug }] } });
    }, `${nameOf(slug)} joined ${lane.name}`),
    leave: (lane, slug) => dropOp(() => api(`/api/lanes/${lane.id}`, { method: "PATCH",
      body: { members: memberRecords(lane.members.filter((s) => s !== slug)) } }),
      `${nameOf(slug)} left ${lane.name}`),
    reschedule: (slug, when) => {
      const spec = specAtInstant(cronToFriendly(cards.find((c) => c.slug === slug)?.cron), when, serverTz);
      if (!spec) { toast("custom schedule — edit it on the routine page", 4000, { error: true }); return; }
      return dropOp(() => api(`/api/routines/${slug}`, { method: "PATCH",
        body: { schedule: { friendly: spec } } }), `${nameOf(slug)} → ${fmtFireAt.format(when)}`);
    },
    rescheduleLane: (lane, when) => {
      const spec = specAtInstant(cronToFriendly(lane.cron), when, serverTz);
      if (!spec) { toast("custom lane schedule — edit it in the lane editor", 4000, { error: true }); return; }
      return dropOp(() => api(`/api/lanes/${lane.id}`, { method: "PATCH",
        body: { schedule: { friendly: spec } } }), `lane ${lane.name} → ${fmtFireAt.format(when)}`);
    },
  };
  const week = weekGrid(dragHandlers);
  const weekPanel = el("details", { class: "weekpanel",
    ...(storage.get(WEEK_KEY) === "open" ? { open: true } : {}) },   // folded until asked for
    el("summary", {}, "This week's schedule"), week.node);
  weekPanel.addEventListener("toggle", () => storage.set(WEEK_KEY, weekPanel.open ? "open" : "closed"));
  // D80: this page IS the lane-management surface — the ⋯ menu carries "＋ new lane" + the
  // instance default; per-lane controls sit on the lane rows below. Rebuilt only when the
  // lanes payload changes (its select must survive live refreshes, the F229 rule).
  const body = el("div", { class: "mt" });
  // The timeline: the last 24 hours as a glance band, the week's schedule beneath it.
  const ribbonHost = el("div", {});
  const unmountRibbon = mountRibbon(ribbonHost);
  // The hook panel and the activity feed live on the Messages page (messages/panels.js).
  view.append(banner, el("section", { class: "timeline" }, ribbonHost, weekPanel), body);
  body.append(skeleton(), skeleton(), skeleton());

  let cards = [], llmReady = true, firesBySlug = new Map(), oneShotsBySlug = new Map();
  let serverTz = "";   // the zone crons are stored in — drag-reschedules re-time specs in it
  let laneData = null;   // the raw /api/lanes payload — the lane-management surface's input
  // slug -> its lane record. ONE record, not a list: a routine belongs to at most one lane and
  // `lanes.py` enforces it, so a badge, a row's real schedule and a chip all read the same
  // single answer (R107/F269 put the badges here).
  let laneBySlug = new Map();
  let lanesById = new Map();   // id -> the raw record (the lane rows' editor input)
  let lanesOrdered = [];   // [{id, name, members(slugs), …}] in fire order (F271)
  let lastTagSig = null;   // F229: only rebuild the filter bar when the tag set changes
  let lastLaneSig = null;  // same rule for the lanes bar: its select must survive refreshes
  const states = new Set();
  // D72: the table IS the default (operator, 2026-08-05) — denser, sortable, and where the
  // lane rows live. The card grid stays one toggle away and a user's choice persists.
  let viewMode = storage.get(VIEW_KEY) || "list";
  let sortKey = storage.get(SORT_KEY) || "activity";
  // F208: an explicit sort DIRECTION, so re-clicking the active column reverses it instead
  // of being a no-op. "" = the column's natural direction (from SORTS); "asc"/"desc" override.
  let sortDir = storage.get(DIR_KEY) || "";
  let search = "";

  // The vocabulary is routines/filters.js's; the CHOICE (which key, which direction, what is
  // typed, which chips) is this page's state, so it is passed in on every call.
  const shownCards = () => ordered(cards.filter((c) => visible(c, { states, search })),
    { sortKey, sortDir });

  function renderFilterBar() {
    filterBar.replaceChildren();
    if (!cards.length) return;
    // Tag chips retired (user order 2026-08-12: they ate a whole row; the search field
    // still matches tags — visible()'s haystack includes them).
    menu.note.textContent = states.size ? "filtered" : "";
    filterBar.append(el("span", { class: "lbl" }, "Show only"));
    for (const s of Object.keys(STATE_BUCKETS)) {
      const stateChip = tagChip(s, {
        active: states.has(s),
        onClick: (e) => {
          states.has(s) ? states.delete(s) : states.add(s);
          renderFilterBar(); renderBody();
          // the bar was rebuilt: put a keyboard user back on the chip they pressed
          if (e?.type === "keydown") filterBar.querySelector(`[data-state="${s}"]`)?.focus();
        },
      });
      stateChip.dataset.state = s;
      filterBar.append(stateChip);
    }
    const sortSel = el("select", { style: "margin-left:10px" },
      Object.entries(SORTS).map(([k, [label]]) => el("option", { value: k }, `sort: ${label}`)));
    sortSel.value = sortKey;
    sortSel.onchange = () => { sortKey = sortSel.value; storage.set(SORT_KEY, sortKey); renderBody(); };
    const toggle = el("button", { class: "btn ghost small", style: "margin-left:6px",
      title: "switch between the card grid and a sortable detail table",
      // renderFilterBar too: the toggle's own label must flip immediately (it used to stay
      // stale until a tag change happened to rebuild the bar). A deliberate click may tear
      // down the search input — the F229 focus concern only guards LIVE refreshes.
      onclick: () => { viewMode = viewMode === "cards" ? "list" : "cards"; storage.set(VIEW_KEY, viewMode); renderFilterBar(); renderBody(); } },
      viewMode === "cards" ? "☰ list view" : "▦ card view");
    filterBar.append(sortSel, toggle);
    if (states.size) filterBar.append(el("button", { class: "btn ghost small",
      onclick: () => { states.clear(); renderFilterBar(); renderBody(); },
    }, "clear"));
  }


  // The card / table renderers live in routines/rows.js and read this page's state through
  // getters — the maps below are REPLACED by every load(), so a captured reference would draw
  // the state before the refresh.
  const rows = routineRows({
    llmReady: () => llmReady,
    laneFor: (slug) => laneBySlug.get(slug),
    laneRecord: (id) => lanesById.get(id),
    lanesOrdered: () => lanesOrdered,
    laneData: () => laneData,
    reload: () => load(),
    repaint: () => renderBody(),
    // F208: re-clicking the active column reverses it; a new column starts at its natural
    // direction. The rule lives with the sort STATE, which is this page's, not a renderer's.
    sortArrow: (key) => (key === sortKey
      ? ((sortDir || (SORTS[key]?.[2] ? "desc" : "asc")) === "desc" ? " ▾" : " ▴") : ""),
    onSort: (key) => {
      if (key === sortKey) {
        const cur = sortDir || (SORTS[key]?.[2] ? "desc" : "asc");
        sortDir = cur === "desc" ? "asc" : "desc";
      } else {
        sortKey = key; sortDir = "";
      }
      storage.set(SORT_KEY, sortKey); storage.set(DIR_KEY, sortDir);
      renderFilterBar(); renderBody();
    },
  });

  function renderBody() {
    const shown = shownCards();
    week.update(cards.filter((c) => visible(c, { states, search })),
      firesBySlug, oneShotsBySlug, lanesOrdered);
    weekPanel.hidden = !cards.length;
    body.replaceChildren();
    if (!cards.length) {
      body.append(emptyState("◌", "No routines yet",
        "Create the first one with “+ new routine” — describe the task, answer a few questions, and it schedules itself."));
      return;
    }
    if (!shown.length) {
      body.append(emptyState("▢", "Nothing matches this filter",
        "Clear the filters above to see all routines."));
      return;
    }
    if (viewMode === "list") { body.append(rows.table(shown)); return; }
    const grid = el("div", { class: "grid" });
    for (const c of shown) grid.append(rows.card(c));
    body.append(grid);
  }

  // The lane and fire indexes the rows and the week strip read, from the lanes on screen and
  // the newest week schedule.
  function indexLanes() {
    // Members are RECORDS {slug} in the store; the display list keeps plain slugs (what the
    // week grid + rows consume). `fires` are the LANE's cron fire times from the week payload
    // (D71) — a scheduled lane's members carry no fires of their own, the chain is drawn from
    // these.
    const laneFires = new Map((lastSched?.lanes || [])
      .map((l) => [l.id, l.fires.map((t) => +new Date(t))]));
    lanesById = new Map((laneData?.lanes || []).map((l) => [l.id, l]));
    lanesOrdered = (laneData?.lanes || [])
      .map((l) => ({ id: l.id, name: l.name,
                     members: (l.members || []).map((m) => m.slug),
                     schedule_desc: l.schedule_desc || "", cron: l.cron || "",
                     paused: !!l.paused, fires: laneFires.get(l.id) || [] }));
    // slug -> its lane. One pass, one answer: the store refuses a second claim on a routine,
    // so the row's chip, its real schedule (R313 — a scheduled lane suppresses the member's
    // own cron; rendering that vestigial cron read as a lie) and the week strip all agree.
    laneBySlug = new Map();
    for (const l of laneData?.lanes || []) {
      for (const m of l.members || []) laneBySlug.set(m.slug, l);
    }
    firesBySlug = new Map((lastSched?.routines || [])
      .map((r) => [r.slug, r.fires.map((t) => +new Date(t))]));
    oneShotsBySlug = new Map((lastSched?.routines || [])
      .map((r) => [r.slug, (r.one_shots || []).map((t) => +new Date(t))]));
  }

  // Run events change routine cards, daemon status and live lane progress.
  // The week strip remains cached on light refreshes; /api/lanes also carries the chain cursor
  // and must refresh on run transitions. A config-shaped read refetched per bus tick is a storm:
  // one such endpoint cost the daemon 4 s of parsing per request and was requested every 600 ms
  // while runs were active (2026-09-12, 249 calls averaging 67 s).
  let lastSched, lastFullLoadAt = 0;
  // Loads overlap — a bus tick's, a click's reload, a reconnect's — and answer in their own
  // time. Whichever answered LAST used to win, so a read begun before a pause could land after
  // the reload that showed it and quietly put the old state back, with nothing to correct it
  // until some later event. So only the NEWEST load paints its routines. The week schedule has
  // an order of its own, because only full loads read it: the newest one read is kept even when
  // the load that read it lost that race, and redrawn if the winner has already painted.
  let loadSeq = 0, schedSeq = 0, paintedSeq = 0;
  async function load({ light = false } = {}) {
    const seq = ++loadSeq;
    const full = !(light && lastSched !== undefined && laneData);
    let routines, status, sched, lanes;
    try {
      if (!full) {
        [routines, status, lanes] = await Promise.all([
          api("/api/routines"), api("/api/status").catch(() => ({})),
          api("/api/lanes").catch(() => null)]);
      } else {
        [routines, status, sched, lanes] = await Promise.all([
          api("/api/routines"), api("/api/status").catch(() => ({})),
          api("/api/schedule/week").catch(() => null),
          // Lane membership is a nicety on this page — a hiccup on that fetch must never blank
          // the routines list, so it degrades to "none" rather than throwing (R107, F269).
          api("/api/lanes").catch(() => null),
        ]);
      }
    } catch (err) {
      if (seq === loadSeq) body.replaceChildren(emptyState("✕", "Couldn't reach the daemon", err.message));
      return;
    }
    if (full && seq > schedSeq) { schedSeq = seq; lastSched = sched; lastFullLoadAt = Date.now(); }
    if (seq !== loadSeq) {
      if (schedSeq === seq && paintedSeq > seq) { indexLanes(); renderBody(); }
      return;
    }
    paintedSeq = seq;
    laneData = lanes;
    cards = routines;
    serverTz = laneData?.server_tz || "";
    indexLanes();
    llmReady = status.llm_ready !== false;
    banner.replaceChildren();
    if (!llmReady) banner.append(el("div", { class: "panel warn", style: "margin:12px 0" },
      el("strong", {}, "No model connected — "),
      el("span", { class: "muted" }, "add an endpoint and set the system model in "),
      el("a", { href: "#/settings" }, "Settings"),
      el("span", { class: "muted" }, " to create or run routines.")));
    pauseBtn.hidden = !!status.paused;   // while paused the banner owns the control
    if (status.paused) banner.append(el("div", { class: "panel warn", style: "margin:12px 0" },
      el("strong", {}, "⏸ Scheduling is paused — "),
      el("span", { class: "muted" },
        "active routines pause after their current turn; no scheduled, triggered or one-shot runs fire, and a scheduled fire skipped while paused is not made up. Resume releases this global hold, not individual pauses. “▶ run now” still works. "),
      el("button", { class: "btn small primary", onclick: async (e) => {
        e.target.disabled = true;
        // The resume ARMS nothing (D237): a fire the pause skipped is gone, never made up.
        try {
          await api("/api/settings/pause", { method: "DELETE" });
          toast("scheduling resumed");
          await load();
        }
        catch (err) { toastError(err); e.target.disabled = false; }
      } }, "▶ resume scheduling")));
    // F229: build the filter bar ONCE — a rebuild on every live refresh would take a focused
    // control from under the user; state-chip toggles rebuild it themselves.
    if (lastTagSig === null) {
      lastTagSig = "built";
      renderFilterBar();
    }
    // The lanes bar follows the same only-on-change rule (its select must survive live
    // refreshes); in_flight is deliberately OUT of the signature — chain progress renders
    // on the lane rows, not here.
    // Membership IS in the signature: the toolbar's create form offers only routines no lane
    // has claimed; a stale capture there would offer one that can only come back a 400.
    const laneSig = laneData
      ? JSON.stringify([laneData.default_on_failure, laneData.known_routines,
                        (laneData.lanes || []).map((l) => (l.members || []).map((m) => m.slug))])
      : null;
    if (laneSig !== lastLaneSig) {
      lastLaneSig = laneSig;
      lanesBar.replaceChildren();
      lanesBar.hidden = !laneData;
      if (laneData) lanesBar.append(lanesToolbar(laneData, { reload: load }));
    }
    renderBody();
  }

  await load();
  let pending = null;
  const LIGHT = new Set(["run_started", "run_finished", "run_state"]);
  // A reconnect means "anything may have moved while the stream was down" — but during a
  // daemon restart the bus reconnects on capped backoff, and a FULL load re-runs this page's
  // heaviest read (/api/schedule/week) exactly while the daemon is
  // coldest. Config-shaped state does not move minute to minute, so a reconnect reloads in
  // full only when the last full read is genuinely old; otherwise it catches up on run state
  // like any other run event.
  const FULL_MAX_AGE_MS = 5 * 60_000;
  const onBus = (e) => {
    const kind = e?.detail?.event;
    // llm_task / llm_process change nothing here (the LLM dock renders them); an answered
    // question is the badge's business
    if (kind === "llm_task" || kind === "llm_process" || kind === "question_answered") return;
    const light = LIGHT.has(kind)
      || (kind === "reconnect" && Date.now() - lastFullLoadAt < FULL_MAX_AGE_MS);
    clearTimeout(pending);
    pending = setTimeout(() => load({ light }).catch(() => {}), 2000);
  };
  window.addEventListener("rsched-bus", onBus);
  return () => {
    window.removeEventListener("rsched-bus", onBus);
    clearTimeout(pending);
    unmountRibbon();
  };
}
