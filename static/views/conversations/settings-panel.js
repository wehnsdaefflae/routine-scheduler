// The "capabilities & budgets" panel of a conversation's header: every setting an open conversation can
// change, each saved by its own control. A conversation has no draft to accept: a change is saved at
// once and the NEXT reply starts with it. A reply in flight takes over the budgets, the deliberation,
// the root check and an added rule at its next turn.

import { abilitiesPanel } from "/static/components/abilities/panel.js";
import { rulePicker } from "/static/components/abilities/rule-picker.js";
import { connectionsCard } from "/static/components/settings/connections.js";
import { declinedAccessCard, heldGrantsCard } from "/static/components/settings/grants.js";
import { deliberationControl } from "/static/components/settings/deliberation.js";
import { rootsEditor } from "/static/components/settings/fs-roots.js";
import { ladderPanel } from "/static/components/settings/ladder.js";
import { isolationControl, SHARED_MACHINE } from "/static/components/settings/isolation.js";
import { machinesCard } from "/static/components/settings/machines.js";
import { rootCheckControl } from "/static/components/settings/root-check.js";
import { ownSecretsCard } from "/static/components/settings/routine-secrets.js";
import { secretExposureCard } from "/static/components/settings/secret-exposure.js";
import { api } from "/static/data/api.js";
import { act, el, toast, toastError } from "/static/lib/util.js";

const explained = (text) => el("div", { class: "faint small mt" }, text);

/** Run a save that reports for itself: `okMsg` when it landed, the error when not. */
async function saying(okMsg, save) {
  try { await save(); toast(okMsg); }
  catch (err) { toastError(err); }
}

/** The ceilings of ONE reply. -1 is no ceiling, the default: a budget is a runaway backstop, not a pace.
 *  The ask timeout is the exception — always a number of minutes, because an unlimited wait is what a
 *  question's stated default exists to end — so a blank one keeps the server's value. */
function budgetsSection(budgets, patch) {
  const numberInput = (value, min) => el("input", { type: "number", min, value,
    class: "tight", style: "width:90px;padding:3px 6px" });
  const turnsIn = numberInput(budgets.max_turns ?? -1, "-1");
  const minsIn = numberInput(budgets.max_wall_clock_min ?? -1, "-1");
  const tokIn = numberInput(budgets.max_total_tokens ?? -1, "-1");
  const costIn = numberInput(budgets.max_cost ?? -1, "-1");
  const askIn = numberInput(budgets.ask_timeout_min ?? 480, "1");
  const saveBudgets = el("button", { class: "btn small" }, "save budgets");
  saveBudgets.onclick = () => act(saveBudgets, () => patch({ budgets: {
    max_turns: +turnsIn.value || -1, max_wall_clock_min: +minsIn.value || -1,
    max_total_tokens: +tokIn.value || -1, max_cost: +costIn.value || -1,
    ...(+askIn.value > 0 ? { ask_timeout_min: +askIn.value } : {}) } }),
    "budgets saved — they cap EACH reply; one in progress takes them over at its next turn");
  const budgetField = (label, input) => el("label", { style: "flex-direction:column" },
    el("span", { class: "faint" }, label), input);
  return el("div", { class: "row", style: "gap:12px;flex-wrap:wrap;align-items:flex-end" },
    budgetField("turns / reply (-1=∞)", turnsIn), budgetField("minutes / reply (-1=∞)", minsIn),
    budgetField("tokens / reply (-1=∞)", tokIn), budgetField("$ / reply (-1=∞)", costIn),
    budgetField("ask timeout (min)", askIn), saveBudgets);
}

function foldersSection(detail, patch) {
  const reads = rootsEditor(detail.fs_read_roots, { pickTitle: "add a read root" });
  const writes = rootsEditor(detail.fs_write_roots, { pickTitle: "add a write root" });
  const save = el("button", { class: "btn small" }, "save folder access");
  save.onclick = () => act(save,
    () => patch({ fs_read_roots: reads.value(), fs_write_roots: writes.value() }),
    "folder access saved — applies from the next reply");
  const column = (label, editor) =>
    el("div", {}, el("span", { class: "faint small" }, label), editor.node);
  return el("div", { class: "mt" },
    el("div", { class: "faint small" }, "folder access — directories the conversation may "
      + "use beyond its own; the first write root is the project folder"),
    el("div", { class: "row", style: "gap:20px;flex-wrap:wrap;align-items:flex-start" },
      column("read", reads), column("write", writes)),
    el("div", { class: "row mt" }, save));
}

function deliberationSection(detail, { patch, isLive }) {
  const control = deliberationControl(detail.deliberation || "deliberate", {
    onCommit: (level) => saying(`deliberation: ${level}`, async () => {
      await patch({ deliberation: level });
      if (isLive() && detail.run_id) {
        // the reply may have ended meanwhile; the config is saved either way
        await api(`/api/runs/${detail.run_id}/deliberation`, { method: "POST", body: { level } })
          .catch(() => {});
      }
    }),
  });
  return el("div", { class: "row mt", style: "gap:10px;align-items:flex-start" },
    el("span", { class: "faint small", style: "min-width:150px;padding-top:4px" },
      "deliberation — thinking on paper"),
    control.node);
}

function ladderSection(detail, patch) {
  return [
    explained("escalation ladder — whether a reply in "
      + "this thread is supervised by a rung above it, how high the ladder may go, and how often "
      + "a rung may be asked for. The switch and rung height are config; the two turn numbers are "
      + "tuning. A change applies from the next reply"),
    ladderPanel(detail, {
      onPatch: (body) => saying("ladder saved — applies from the next reply", () => patch(body)),
    }).node];
}

/** What the conversation may reach: permissions, accounts, machines and secrets, then what its access
 *  requests were answered with for good. */
function accessSection(detail, slug, patch) {
  return [
    abilitiesPanel(detail.permissions, detail.capabilities, {
      onSave: (payload) => saying("permissions saved — they apply from the next reply",
        () => api(`/api/conversations/${slug}/permissions`, { method: "PUT", body: payload })),
    }).node,
    explained("connections — bind an OAuth account so "
      + "connector utils get a live token (google-api, notion…)"),
    connectionsCard(detail.connections || {}, { onSave: (connections) => patch({ connections }) }),
    explained("machines — bind a remote SSH host so "
      + "the remote util can act on it; applies from the next reply"),
    machinesCard(detail.machine_catalog || [], detail.machines || [],
      { onSave: (machines) => patch({ machines }) }),
    rootCheckControl(detail.root_check, { onSave: (mode) => patch({ root_check: mode }) }),
    explained("own secrets — credentials belonging to "
      + "THIS conversation; they need no exposure decision and override a central name of the "
      + "same value for its runs"),
    ownSecretsCard(slug, { base: "/api/conversations", subject: "conversation" }),
    explained("secret exposure — which of the SHARED "
      + "store's secrets this conversation's util calls may receive. An undecided secret is asked "
      + "about the FIRST time a util call declares it; a change applies from the next reply"),
    secretExposureCard(slug),
    explained("granted forever — access this "
      + "conversation's requests were allowed FOREVER; the engine hands it over without asking. "
      + "Removing a row returns the entity to undecided (asked on first use again)"),
    heldGrantsCard(slug),
    explained("declined access — what this "
      + "conversation's requests were declined FOREVER; it no longer asks and the engine refuses "
      + "them. Removing a row returns the entity to undecided (requestable again)"),
    declinedAccessCard(slug)];
}

function rulesSection(detail, { slug, isLive }) {
  const host = el("div", { class: "mt" });
  api("/api/library").catch(() => ({ rules: [] })).then((library) => {
    host.replaceChildren(rulePicker(library.rules || [], detail.rules || [], {
      live: isLive(),
      onSave: (payload) => api(`/api/conversations/${slug}/rules`, { method: "POST", body: payload }),
    }).node);
  });
  return [explained("general rules — shared library prose "
    + "it applies to this thread; binding one applies from the current reply on"), host];
}

/** The folded panel for the conversation in `detail`. */
export function settingsPanel(detail, { slug, isLive }) {
  const patch = (body) => api(`/api/conversations/${slug}`, { method: "PATCH", body });
  return el("details", { class: "small conv-caps" },
    el("summary", { style: "cursor:pointer;color:var(--ink-2)" },
      `⚙ capabilities & budgets${detail.workdir ? ` · project: ${detail.workdir}` : ""}`),
    el("div", { class: "conv-opts" },
      budgetsSection(detail.budgets || {}, patch),
      foldersSection(detail, patch),
      deliberationSection(detail, { patch, isLive }),
      ladderSection(detail, patch),
      explained(`where its commands run, from the next reply on. ${SHARED_MACHINE}`),
      isolationControl(detail.isolation, { onSave: (isolation) => patch({ isolation }) }),
      accessSection(detail, slug, patch),
      rulesSection(detail, { slug, isLive })));
}
