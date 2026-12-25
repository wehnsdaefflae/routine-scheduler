// Routine detail — a PRODUCTION page in two tabs. ACTIVITY: what to tell the next run, what waits
// on you, the runs and the routine's messages. SETTINGS: one form led by its pattern and saved by
// one accept (views/routine/settings/tab.js), the recipe and its state, the setup check, the month's
// spend, and one line to the routine's DEVELOPMENT view at #/changes/<slug> (dev-line.js).

import { api, apiUpload } from "/static/data/api.js";
import { renderSettings } from "/static/views/routine/settings/tab.js";
import { setupCheck } from "/static/views/routine/setup-check.js";
import { loadSettings } from "/static/views/routine/settings/form.js";
import { landOn } from "/static/components/settings/field.js";
import { mountMessages } from "/static/views/routine/messages.js";
import { mountJobs } from "/static/views/routine/jobs-panel.js";
import { routineStatus, spendLine } from "/static/views/routine/overview.js";
import { moreMenu } from "/static/components/ui/more-menu.js";
import { pageTabs } from "/static/components/ui/page-tabs.js";
import { confirmDialog } from "/static/components/ui/dialog.js";
import { devLine } from "/static/views/routine/dev-line.js";
import { outcomeLine, summaryLine } from "/static/lib/md.js";
import { fmtDur, fmtTokens, waitPhrase } from "/static/lib/format.js";
import { chip, el, emptyState, skeleton, toast, toastError, when } from "/static/lib/util.js";
import { WORKING as RUNNING } from "/static/lib/states.js";

export async function render(view, slug, query = {}) {
  view.append(skeleton(["35%", "100%", "70%"]));
  let d, st, settings;
  try {
    // the settings are read beside the detail, so the page's sections all exist by the time it
    // returns — the side table-of-contents indexes the headings the view has rendered by then
    [d, st, settings] = await Promise.all([api(`/api/routines/${slug}`),
      api("/api/status").catch(() => ({})),
      loadSettings(slug).catch((err) => ({ error: err.message }))]);
  } catch (err) { view.replaceChildren(emptyState("✕", `Couldn't load ${slug}`, err.message)); return; }
  view.replaceChildren();
  const llmReady = st.llm_ready !== false;

  // The page's one job is the next run: what to tell it, when it comes, how the last went.
  // Everything a routine IS — its settings, recipe, setup check, spend and development line —
  // is the Settings tab, one click away and deep-linkable (?tab=settings, ?section=…, ?file=…).
  const statusHost = el("div", {}, routineStatus(d, slug));
  const titleH1 = el("h1", {}, d.name || slug);
  const menu = moreMenu("more for this routine",
    [el("button", { class: "btn small danger", onclick: archive }, "Archive this routine")]);
  view.append(el("div", { class: "page-head" },
    el("div", {}, titleH1, statusHost),
    el("div", { class: "row" },
      d.active_run ? el("a", { class: "btn primary", href: `#/run/${d.active_run}` }, "◉ watch live") : null,
      menu)));
  if (d.problems?.length) {
    view.append(el("div", { class: "panel err", style: "margin-top:14px" },
      d.problems.map((p) => el("div", { style: "color:var(--err)" }, `⚠ ${p}`))));
  }
  const tabs = pageTabs(view, [["activity", "Activity"], ["settings", "Settings"]],
    query.tab || (query.section || query.file ? "settings" : "activity"), { indexed: "settings" });
  const [activity, settingsPane] = tabs.panes;

  // ONE message box: "Queue for next run" files it in the inbox (the next run reads it at
  // boot); "Run now" starts a run, and with words in the box that run does that ONE job instead
  // of its recipe's Done when (runs/brief.py). Its folders — inbox, outbox, read, received —
  // are the Messages section below the runs.
  const composerHost = el("div", { class: "nextrun" });
  const runBtn = el("button", { class: "btn", disabled: !llmReady || Boolean(d.active_run),
    "data-run-now": "", onclick: () => runNow(),
    title: llmReady ? "start a run now — with words in the box, the run does that one job instead "
      + "of its recipe's" : "connect an LLM endpoint in Settings first" }, "▶ Run now");
  activity.append(composerHost);

  // -- setup check, its development line and spend: the Settings tab's head. The strip's
  // count rides the tab; a row that FAILS the routine is said on the Activity tab as well, and a
  // development line that summons (a regression) moves up under the status line.
  const dev = devLine(slug, { onSummons: (loud) => {
    if (loud) statusHost.after(dev.node); else settingsPane.prepend(dev.node);
  } });
  const setupHost = el("div", {});
  const blocker = el("div", {});
  activity.prepend(blocker);
  settingsPane.append(dev.node, spendLine(d) || "", setupHost);
  const showSetup = (surface) => {
    // the tab counts what stops or interrupts the routine; a note waits in the strip itself
    const rows = (surface?.nodes || surface?.rows || []).filter((n) => ["blocks", "interrupts"].includes(n.severity));
    tabs.count("settings", rows.length);
    const fails = rows.filter((n) => n.severity === "blocks");
    blocker.replaceChildren(...(fails.length ? [el("div", { class: "panel err", style: "margin-bottom:12px" },
      `This routine cannot run: ${fails.map((n) => n.label || n.id).join("; ")}. `,
      el("a", { href: `#/routine/${slug}?tab=settings` }, "Fix it in Settings"))] : []));
    return surface;
  };
  d.surface = showSetup(await setupCheck(setupHost, slug));

  async function runNow() {
    const brief = (messagesPane?.box?.value || "").trim();
    if (brief.length > 300) {
      toast("A job for one run is one line of at most 300 characters — queue a longer note for "
        + "the next run instead.", 6000, { error: true });
      return;
    }
    runBtn.disabled = true;
    try {
      // Files picked beside the brief are FILED FIRST, through the same multipart endpoint
      // "Queue for next run" uses, so they are on disk before the run boots and their paths
      // (and the images themselves) reach its opening context — /run carries a brief only, and
      // a file left for the inbox arrived mid-run, turns after the run needed it (F1038). An
      // attachment with no words is a message in its own right (D275), so the brief is not
      // repeated into it.
      const picked = messagesPane?.files?.() || [];
      if (picked.length) {
        const fd = new FormData();
        fd.append("text", "");
        for (const f of picked) fd.append("files", f);
        await apiUpload(`/api/routines/${slug}/messages`, fd);
        messagesPane?.clearFiles?.();
      }
      const r = await api(`/api/routines/${slug}/run`,
        { method: "POST", ...(brief ? { body: { brief } } : {}) });
      messagesPane?.clear();
      location.hash = `#/run/${r.run_id}`;
    } catch (err) { toastError(err); runBtn.disabled = false; }
  }
  async function archive() {
    if (!(await confirmDialog(`Archive "${slug}"? It leaves the scheduler (dir moves to .archive).`, { confirmLabel: "archive" }))) return;
    try {
      const r = await api(`/api/routines/${slug}/archive`, { method: "POST" });
      // Archiving cannot touch what the routine published elsewhere (R1658): say what is still
      // out there and who can remove it, in ONE toast — there is one #toast.
      const residue = (r.external_residue || []).map((item) =>
        `Still on the ${item.surface}: ${item.locator}. `
        + `Archiving cannot remove it — ask ${item.owner} to retire it.`);
      if (residue.length) toast(residue.join(" "), 12000, { error: true });
      location.hash = "#/routines";
    } catch (err) { toastError(err); }
  }

  // -- decisions still OPEN for this routine; an answered one lives in Decisions › answered --
  const open = (d.questions || []).filter((q) => !q.answered);
  if (open.length) {
    activity.append(el("h2", {}, el("span", { class: "word summons" }, waitPhrase(open.length))),
      el("div", { "data-open-decisions": "" }, open.map((q) => el("div", { class: "row spread", style: "padding:5px 0" },
        // a PREVIEW: the first line only; a question is read where it is answered
        el("span", { class: "prose", title: q.question }, summaryLine(q.question, "(no question)")),
        el("a", { class: "btn small primary", href: `#/questions?routine=${encodeURIComponent(slug)}` },
          "answer")))));
  }

  // -- jobs: a routine whose job layer is on keeps its standing work as JOBS
  // (views/routine/jobs-panel.js). Activity, not Settings: it is state.
  let jobsPane = null;
  if (d.jobs_enabled) {
    activity.append(el("h2", { id: "sec-jobs" }, "Jobs"));
    const jobsHost = el("div", {});
    activity.append(jobsHost);
    jobsPane = mountJobs(jobsHost, slug, { active: Boolean(d.active_run) });
  }

  activity.append(el("h2", {}, "Runs"));
  const runsBox = el("div", { class: "runs-box" });
  activity.append(runsBox);
  runsTable(runsBox, d);

  // -- messages (D74): the four folders; the box above writes the inbox
  activity.append(el("h2", {}, "Messages"));
  const msgHost = el("div", {});
  activity.append(msgHost);
  const messagesPane = mountMessages(msgHost, slug, { composerHost, actions: [runBtn] });

  // -- settings: one form over every setting, led by the routine's pattern, saved by one
  // accept. The recipe and its state fold in beside them.
  if (settings.error) {
    settingsPane.append(el("h2", { id: "sec-settings" }, "Settings"),
      el("div", { class: "panel err" }, `the settings could not be read: ${settings.error}`));
    return () => { dev.dispose(); messagesPane?.destroy(); };
  }
  const cfg = renderSettings(settingsPane, d, settings, {
    slug, titleH1, chipHost: statusHost, runChip: (x) => routineStatus(x, slug),
    recipeFile: query.file || "",
    // The strip is a READER of the surface; the settings are what move it. So the settings
    // side re-reads once per accept and hands the answer here, where the strip lives.
    repaintSetup: async (surface) => showSetup(await setupCheck(setupHost, slug, surface)),
  });
  // `?section=<id>` lands the reader on one section, opening the folds on the way: the
  // Decisions page sends a finish line the calendar reached to its Goal settings.
  if (query.section) {
    requestAnimationFrame(() => landOn(view, document.getElementById(`sec-${query.section}`)));
  }

  // The page used to be a static snapshot — a run finishing while you look at it left a
  // stale hub. Its own run lifecycle events refresh the header chip, the development line, and
  // the runs.
  const onBus = async (e) => {
    const ev = e.detail || {};
    if (!["run_started", "run_finished"].includes(ev.event)) return;
    if (!String(ev.run_id || "").startsWith(`${slug}:`)) return;
    // ONE read of the detail serves both of its readers here — the header chip and next fire,
    // and once a run has finished, the runs table. It was read twice, a moment apart.
    const head = cfg.refreshHead();
    messagesPane?.reload();   // a run drains the inbox at boot and files reports as it works
    jobsPane?.reload({ running: ev.event === "run_started" });   // a run decides what it owes
    if (ev.event === "run_finished") {
      dev.reload();   // a finished run is what lands a measured change
      // a run moves the surface too: it can reach the finish line, write the phase file the
      // `state:phase` row asks for, or author the util a held capability names — and it reports
      // on the finish line, which the Goal group reads
      cfg.refreshSurface();
      cfg.onRunFinished();
      const nd = await head;
      if (nd) runsTable(runsBox, nd);   // a failed read keeps the old table
    }
  };
  window.addEventListener("rsched-bus", onBus);
  // messagesPane holds the object URLs of its message attachments (D275) — a thumbnail keeps
  // its decoded image in memory until the URL is revoked, so it dies with the page.
  return () => { window.removeEventListener("rsched-bus", onBus); cfg.dispose(); dev.dispose();
    messagesPane?.destroy(); };
}

// The Runs table is capped (user order 2026-08-15, F345): with keep_runs at 30+ the full
// history made this element the tallest thing on the page, pushing every section below the
// fold. The newest rows answer "is it healthy right now"; the full history is one explicit
// click away (the expanded state survives the live re-render on run_finished because it rides
// on runsBox itself, not on a closure).
const RUNS_PREVIEW = 10;

// A run's turn count, and — only when it RESUMED — the window that count was budgeted
// against: `348 (window 179/200, resumed at 169)`. `turn` is cumulative across every resume
// leg while the turn BUDGET is re-based at the resume point, so four audited runs showed a
// turn count well past their own max_turns (freelance-radar: 348 against 200) with no sign of
// why, and the only available reading was that the ceiling had failed (F564/D155). A run that
// never resumed has no window and reads exactly as it did before — a parenthetical on every
// row would be noise on all but a handful of them.
function turnCell(r) {
  if (r.turn == null) return null;
  const w = r.window;
  if (!w) return String(r.turn);
  return `${r.turn} (window ${w.turns}/${w.max_turns}, resumed at ${w.base_turn})`;
}

// The GATE's verdict on the fire a run row IS (runs/gate_history.py, R2764) — the
// operator's words: "like the list of previous runs under 'What a finished run delivers' we also
// need a history of the previous gates. which ones fired, which ones didn't". The run history is
// already the fire history, because a SKIPPED fire leaves a run dir (daemon/runner.py claims it
// at :230, before admission.admit) — so the verdict goes on the row of the fire it
// decided, rather than in a second table that would have to be read alongside this one.
const GATE_WORD = { run: "fired", skip: "skipped", bypass: "fired (bypass)", error: "gate error" };
const GATE_CLS = { run: "ok", skip: "idle", bypass: "ok", error: "failed" };

// A verdict without the check that decided it is not a diagnosis, and a gate is a LIST of
// checks — so the hover carries why the fire happened at all, then each check's own answer.
function gateTitle(g) {
  return [`fire reason: ${g.fire_reason || "unrecorded"}`,
    // whose checks these were (rsched/scheduling/gates/next_gate.py): the next-fire gate a run wrote, or the
    // routine's own, which takes over when a run's could not be used
    ...(g.source === "run" ? ["checks: the gate the last run wrote for this fire"] : []),
    ...(g.rejected ? [`the last run's own gate was set aside: ${g.rejected}`] : []),
    ...(g.checks || []).map((c) => `${c.id}${c.kind && c.kind !== c.id ? ` (${c.kind})` : ""}: `
      + `${c.work ? "work" : "no work"}${c.reason ? ` — ${c.reason}` : ""}`)].join("\n");
}

function gateCell(r) {
  const g = r.gate;
  // A fire no gate judged is not a gate that found nothing: an ungated fire, or a run from
  // before the gate existed, reads as absent rather than as a decision nobody made.
  if (!g) return el("span", { class: "faint" }, "—");
  return el("span", { class: "gate-cell", title: gateTitle(g) },
    chip(GATE_WORD[g.decision] || g.decision, GATE_CLS[g.decision] || "idle"),
    // clipped inline, exactly like the summary cell below — a gate reason runs to 300 chars
    // and views.css is at its own size ceiling
    g.reason ? el("span", { class: "muted gate-why", style: "margin-left:6px;display:inline-block;max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:bottom" }, g.reason) : null);
}

// "which ones fired, which ones didn't", counted over every fire the page holds — so the
// answer does not have to be assembled by eye from the rows.
function gateTally(all) {
  const counted = all.filter((r) => r.gate);
  const n = (...kinds) => counted.filter((r) => kinds.includes(r.gate.decision)).length;
  const parts = [[n("run", "bypass"), "fired"], [n("skip"), "skipped"],
    [n("error"), "gate error"]].filter(([c]) => c);
  return el("div", { class: "muted gate-tally", style: "padding:6px 10px" },
    `gate history · ${counted.length} of the last ${all.length} fires judged · `
    + parts.map(([c, word]) => `${c} ${word}`).join(" · "));
}

function runsTable(runsBox, d) {
  runsBox.replaceChildren();
  const all = d.runs || [];
  // Only when some fire on show was actually judged: most of the fleet opted into no gate
  // (F457), and an empty cell on every row of every ungated routine is noise.
  const gated = all.some((r) => r.gate);
  const expanded = runsBox.dataset.expanded === "1";
  const shown = expanded ? all : all.slice(0, RUNS_PREVIEW);
  // A row is WHEN and WHAT it did; a word appears only for a run that did not finish. Turns,
  // duration and tokens ride the date's tooltip and the run page.
  const facts = (r) => [turnCell(r) != null ? `${turnCell(r)} turns` : null,
    r.elapsed_s != null ? fmtDur(r.elapsed_s) : null, fmtTokens(r.usage)].filter(Boolean).join(", ");
  const rows = shown.map((r) => el("tr", {},
    el("td", { class: "inline", style: "white-space:nowrap" },
      el("a", { href: `#/run/${r.run_id}`, title: facts(r) }, when(r.ts, { mode: "rel" }))),
    el("td", { class: "inline" }, r.state === "finished" || r.state === "ok" ? null
      : el("span", { class: `word ${r.state === "failed" ? "err" : RUNNING.has(r.state) ? "live" : "warn"}` }, r.state)),
    gated ? el("td", { class: "inline", "data-label": "gate" }, gateCell(r)) : null,
    // The summary is MODEL PROSE, reduced by ONE helper (md.outcomeLine) on every surface.
    el("td", { class: "prose", style: "max-width:640px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" },
      outcomeLine(r.summary))));
  const heads = ["When", "", ...(gated ? ["Gate"] : []), "What it did"];
  runsBox.append(el("div", {},
    gated ? gateTally(all) : null,
    el("div", { class: "tablewrap" },
      el("table", { class: "list stack runs-list" },
        el("thead", {}, el("tr", {}, heads.map((h) => el("th", {}, h)))),
        el("tbody", {}, rows.length ? rows
          : el("tr", {}, el("td", { class: "muted", colspan: heads.length }, "No runs yet — start one with Run now.")))))));
  if (all.length > RUNS_PREVIEW) {
    runsBox.append(el("div", { class: "row", style: "justify-content:center;padding:6px 0" },
      el("button", { class: "btn small", onclick: () => {
        runsBox.dataset.expanded = expanded ? "" : "1";
        runsTable(runsBox, d);
      } }, expanded ? "show fewer" : `show all ${all.length} runs`)));
  }
}
