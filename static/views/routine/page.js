// One routine's page, in two tabs. ACTIVITY is its next run: what to tell it, what waits on the
// operator, the jobs, the runs and the messages. SETTINGS is what the routine IS: one form saved by
// one accept (settings/tab.js), under the setup check, the month's spend and the one line that leads
// to its development view.
//
// The routine's own run events keep the page current; everything mounted here ends with the view.

import { api, apiUpload } from "/static/data/api.js";
import { renderSettings } from "/static/views/routine/settings/tab.js";
import { loadSettings } from "/static/views/routine/settings/form.js";
import { setupCheck } from "/static/views/routine/setup-check.js";
import { messageComposer } from "/static/views/routine/message-composer.js";
import { mountMessages } from "/static/views/routine/messages.js";
import { mountJobs } from "/static/views/routine/jobs-panel.js";
import { routineStatus, spendLine } from "/static/views/routine/overview.js";
import { runsTable } from "/static/views/routine/runs-table.js";
import { devLine } from "/static/views/routine/dev-line.js";
import { landOn } from "/static/lib/landing.js";
import { moreMenu } from "/static/components/ui/more-menu.js";
import { pageTabs } from "/static/components/ui/page-tabs.js";
import { confirmDialog } from "/static/components/ui/dialog.js";
import { summaryLine } from "/static/lib/md.js";
import { waitPhrase } from "/static/lib/format.js";
import { newestRead } from "/static/lib/latest.js";
import { el, emptyState, skeleton, toast, toastError } from "/static/lib/util.js";

const BRIEF_MAX_CHARS = 300;     // the longest brief the server takes (runs/brief.py)

export async function render(view, slug, query = {}) {
  view.append(skeleton(["35%", "100%", "70%"]));
  let d, st, settings;
  try {
    // the settings are read beside the detail, so every heading exists by the time the view
    // returns: the page's table of contents indexes them then
    [d, st, settings] = await Promise.all([api(`/api/routines/${slug}`),
      api("/api/status").catch(() => ({})),
      loadSettings(slug).catch((err) => ({ error: err.message }))]);
  } catch (err) { view.replaceChildren(emptyState("✕", `Couldn't load ${slug}`, err.message)); return; }
  view.replaceChildren();

  const statusHost = el("div", {}, routineStatus(d, slug));
  const title = el("h1", {}, d.name || slug);
  view.append(pageHead(d, slug, title, statusHost));
  if (d.problems?.length) view.append(problemsPanel(d.problems));
  const tabs = pageTabs(view, [["activity", "Activity"], ["settings", "Settings"]],
    query.tab || (query.section || query.file ? "settings" : "activity"), { indexed: "settings" });
  const [activity, settingsPane] = tabs.panes;

  const blocker = el("div", {});
  const composerHost = el("div", { class: "nextrun" });
  activity.append(blocker, composerHost);
  // the development line sits on the Settings tab; one that summons moves up under the status
  const dev = devLine(slug, { onSummons: (loud) => {
    if (loud) statusHost.after(dev.node); else settingsPane.prepend(dev.node);
  } });
  const setupHost = el("div", {});
  settingsPane.append(dev.node, spendLine(d) || "", setupHost);
  const paintSetup = async (surface = null) => {
    const painted = await setupCheck(setupHost, slug, surface);
    announceSetup(painted, { slug, tabs, blocker });
    return painted;
  };
  d.surface = await paintSetup();

  const open = (d.questions || []).filter((q) => !q.answered);
  if (open.length) activity.append(...openDecisions(open, slug));

  let jobs = null;
  if (d.jobs_enabled) {
    const jobsHost = el("div", {});
    activity.append(el("h2", { id: "sec-jobs" }, "Jobs"), jobsHost);
    jobs = mountJobs(jobsHost, slug, { active: Boolean(d.active_run) });
  }

  const runsBox = el("div", { class: "runs-box" });
  activity.append(el("h2", {}, "Runs"), runsBox);
  runsTable(runsBox, d.runs || []);

  const messagesHost = el("div", {});
  activity.append(el("h2", {}, "Messages"), messagesHost);
  const messages = mountMessages(messagesHost, slug);
  const llmReady = st.llm_ready !== false;
  const runBtn = el("button", { class: "btn", disabled: !llmReady || Boolean(d.active_run),
    "data-run-now": "", onclick: () => runNow(slug, runBtn, composer, () => mounted),
    title: llmReady ? "start a run now — with words in the box, the run does that one job instead "
      + "of its recipe's" : "connect an LLM endpoint in Settings first" }, "▶ Run now");
  const composer = messageComposer(slug, { actions: [runBtn], onQueued: messages.reload });
  composerHost.append(composer.node);

  let mounted = true;
  const disposers = [() => { mounted = false; }, dev.dispose, messages.destroy, () => jobs?.dispose()];
  const teardown = () => { for (const dispose of disposers) dispose(); };
  if (settings.error) {
    settingsPane.append(el("h2", { id: "sec-settings" }, "Settings"),
      el("div", { class: "panel err" }, `the settings could not be read: ${settings.error}`));
    return teardown;
  }
  const form = renderSettings(settingsPane, d, settings, {
    slug, recipeFile: query.file || "",
    showName: (name) => { title.textContent = name || slug; },
    showStatus: (detail) => statusHost.replaceChildren(routineStatus(detail, slug)),
    repaintSetup: paintSetup,
  });
  disposers.push(form.dispose);
  // `?section=<id>` lands the reader on one section, opening the folds on the way
  if (query.section) {
    requestAnimationFrame(() => landOn(view, document.getElementById(`sec-${query.section}`)));
  }

  const runReads = newestRead();
  const onBus = async (e) => {
    const { event, run_id: runId } = e.detail || {};
    if (!["run_started", "run_finished"].includes(event)) return;
    if (!String(runId || "").startsWith(`${slug}:`)) return;
    // one read of the detail serves the status, the next fire and the runs table
    const head = form.refreshHead();
    messages.reload();       // a run drains the inbox at boot and files reports as it works
    jobs?.reload({ running: event === "run_started" });
    if (event !== "run_finished") return;
    const isNewest = runReads.begin();
    dev.reload();            // a finished run is what lands a measured change
    // a run can close or open a setup row (its phase file, a util it wrote) and reports on the
    // finish line, which the Goal group reads
    form.refreshSurface();
    form.onRunFinished();
    const detail = await head;
    if (detail && isNewest()) runsTable(runsBox, detail.runs || []);   // a failed read keeps the old
  };
  window.addEventListener("rsched-bus", onBus);
  disposers.push(() => window.removeEventListener("rsched-bus", onBus), runReads.dispose);
  return teardown;
}

function pageHead(d, slug, title, statusHost) {
  const menu = moreMenu("more for this routine",
    [el("button", { class: "btn small danger", onclick: () => archive(slug) }, "Archive this routine")]);
  return el("div", { class: "page-head" },
    el("div", {}, title, statusHost),
    el("div", { class: "row" },
      d.active_run ? el("a", { class: "btn primary", href: `#/run/${d.active_run}` }, "◉ watch live") : null,
      menu));
}

function problemsPanel(problems) {
  return el("div", { class: "panel err", style: "margin-top:14px" },
    problems.map((p) => el("div", { style: "color:var(--err)" }, `⚠ ${p}`)));
}

/** What the setup check says OUTSIDE its strip: the Settings tab counts the rows that stop or
 *  interrupt the routine (a note waits in the strip), and the Activity tab names those that stop it. */
function announceSetup(surface, { slug, tabs, blocker }) {
  const rows = (surface?.nodes || []).filter((n) => ["blocks", "interrupts"].includes(n.severity));
  tabs.count("settings", rows.length);
  const fails = rows.filter((n) => n.severity === "blocks");
  blocker.replaceChildren(...(fails.length ? [el("div", { class: "panel err", style: "margin-bottom:12px" },
    `This routine cannot run: ${fails.map((n) => n.label || n.id).join("; ")}. `,
    el("a", { href: `#/routine/${slug}?tab=settings` }, "Fix it in Settings"))] : []));
}

/** The decisions still open for this routine, each by its first line: a question is read, and
 *  answered, on the Decisions page. */
function openDecisions(open, slug) {
  return [el("h2", {}, el("span", { class: "word summons" }, waitPhrase(open.length))),
    el("div", { "data-open-decisions": "" }, open.map((q) =>
      el("div", { class: "row spread", style: "padding:5px 0" },
        el("span", { class: "prose", title: q.question }, summaryLine(q.question, "(no question)")),
        el("a", { class: "btn small primary", href: `#/questions?routine=${encodeURIComponent(slug)}` },
          "answer"))))];
}

/** Start a run. Words in the box are its brief: that one job instead of the recipe's Done when.
 *  Files picked beside them are filed FIRST, so they are on disk before the run boots — the run
 *  request itself carries only the brief. */
async function runNow(slug, button, composer, isMounted) {
  const brief = composer.text().trim();
  if (brief.length > BRIEF_MAX_CHARS) {
    toast(`A job for one run is one line of at most ${BRIEF_MAX_CHARS} characters — queue a longer `
      + "note for the next run instead.", 6000, { error: true });
    return;
  }
  button.disabled = true;
  try {
    const picked = composer.files();
    if (picked.length) {
      const fd = new FormData();
      fd.append("text", "");
      for (const f of picked) fd.append("files", f);
      await apiUpload(`/api/routines/${slug}/messages`, fd);
      composer.clearFiles();
    }
    const r = await api(`/api/routines/${slug}/run`,
      { method: "POST", ...(brief ? { body: { brief } } : {}) });
    composer.clearText();
    // a reader who has gone elsewhere meanwhile is not pulled to the run
    if (isMounted()) location.hash = `#/run/${r.run_id}`;
  } catch (err) { toastError(err); button.disabled = false; }
}

/** Archive the routine, and say in one toast what it published elsewhere and who can remove it:
 *  archiving cannot touch that. */
async function archive(slug) {
  if (!(await confirmDialog(`Archive "${slug}"? It leaves the scheduler (dir moves to .archive).`,
    { confirmLabel: "archive" }))) return;
  try {
    const r = await api(`/api/routines/${slug}/archive`, { method: "POST" });
    const residue = (r.external_residue || []).map((item) =>
      `Still on the ${item.surface}: ${item.locator}. `
      + `Archiving cannot remove it — ask ${item.owner} to retire it.`);
    if (residue.length) toast(residue.join(" "), 12000, { error: true });
    location.hash = "#/routines";
  } catch (err) { toastError(err); }
}
