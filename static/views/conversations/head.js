// The conversation header: editable title, tags, delete, and the capabilities panel
// (budgets, deliberation, permissions, practice modules) + the model switcher - split
// from conversations/page.js. onListChanged refreshes the sidebar after title/tag edits.

import { api } from "/static/data/api.js";
import { branchControls } from "/static/views/conversations/branches.js";
import { connectionsCard } from "/static/components/settings/connections.js";
import { declinedAccessCard, heldGrantsCard } from "/static/components/settings/declined-access.js";
import { machinesCard } from "/static/components/settings/machines.js";
import { rootCheckControl } from "/static/components/settings/root-check.js";
import { deliberationControl } from "/static/components/settings/deliberation.js";
import { ladderPanel } from "/static/components/settings/ladder.js";
import { confirmDialog } from "/static/components/ui/dialog.js";
import { rootsEditor } from "/static/components/settings/fs-roots.js";
import { abilitiesPanel } from "/static/components/abilities/panel.js";
import { tagsEditor } from "/static/components/settings/tags.js";
import { rulePicker } from "/static/components/abilities/rule-picker.js";
import { ownSecretsCard } from "/static/components/settings/routine-secrets.js";
import { secretExposureCard } from "/static/components/settings/secret-exposure.js";
import { navigate } from "/static/lib/router.js";
import { modelOption } from "/static/components/ui/model-picker.js";
import { act, el, toast, toastError } from "/static/lib/util.js";

// The model line at the top of a conversation: shows the EFFECTIVE main model and the
// uncensored role, and switches EITHER at any point — routine.yaml is patched
// (each reply boots on it), and a live reply additionally gets the mid-run control.json
// switch, per role. The uncensored role is a normal model to the engine; the refusal
// machinery only fires when it is set, so it must be switchable here, not only at create.
// Options carry each model's context window from `catalog_meta`, and a model whose window
// cannot run the harness is disabled (R112/R128 — the PATCH refuses it anyway; the picker
// says so up front instead of erroring after the click).
function modelControl(detail, slug, isLive) {
  const sysLabel = detail.system_model || "system model";
  const meta = detail.catalog_meta || {};
  const mkSel = (cur, fallback, title) => el("select",
    { title, class: "tight", style: "width:auto;padding:3px 6px" },
    el("option", { value: "" }, fallback),
    (detail.catalog || []).map((n) => modelOption(n, meta[n], { selected: cur === n || null })));
  const mainSel = mkSel(detail.models?.main || "", `default · ${sysLabel}`, "main model");
  const sysUnc = detail.system_uncensored_model;   // the fleet default an unset role takes
  const uncSel = mkSel(detail.models?.uncensored || "", sysUnc ? `default · ${sysUnc}` : "none · uncensored off",
    "uncensored model — where refused requests are delivered");
  if (sysUnc) uncSel.append(el("option", { value: "off", selected: detail.models?.uncensored === "off" || null }, "off · uncensored off"));
  // D216 (d): the SUPERVISOR role — the model an escalation-ladder rung's overseer runs on
  // (D164). It falls back to this conversation's own `main`, so "default" is not the system
  // model here; `config.base.supervisor_role` is the one place that rule lives.
  const supSel = mkSel(detail.models?.supervisor || "", "default · this thread's main model",
    "supervisor model — an escalation-ladder rung's overseer");
  // Each role's reasoning effort — its own setting, so any model takes any level. The tool-call
  // role keeps the effort it was created with (like its model, it is set before the first reply).
  const mkEffort = (cur, title) => el("select",
    { title, class: "tight", style: "width:auto;padding:3px 6px" },
    el("option", { value: "" }, "effort: default"),
    (detail.effort_levels || []).map((l) => el("option", { value: l, selected: cur === l || null }, l)));
  const mainEff = mkEffort(detail.efforts?.main || "", "main reasoning effort");
  const uncEff = mkEffort(detail.efforts?.uncensored || "", "uncensored reasoning effort");
  // The decide action's model, once the instance has decision models: one picker, for calls
  // that carry no images. The image role is a routine-page setting; it is carried through
  // untouched here, because the PATCH below replaces the whole role map.
  const decisions = detail.decision_catalog || [];
  const decDefault = detail.decision_defaults?.decision;
  const decSel = !decisions.length ? null : el("select",
    { title: "decision model — what this conversation's decide calls ask", class: "tight",
      style: "width:auto;padding:3px 6px", "data-model-role": "decision" },
    el("option", { value: "" }, `default · ${decDefault || "instance"}`),
    decisions.map((m) => el("option", { value: m.name,
      selected: detail.models?.decision === m.name || null }, m.name)));
  const apply = el("button", { class: "btn small primary", hidden: true }, "apply");
  const show = () => { apply.hidden = false; };
  mainSel.onchange = show; uncSel.onchange = show; mainEff.onchange = show; uncEff.onchange = show;
  supSel.onchange = show;
  if (decSel) decSel.onchange = show;
  apply.onclick = async () => {
    const mainName = mainSel.value, uncName = uncSel.value;
    // wholesale-replace semantics (blank clears a role) — send the FULL role set so
    // switching one role never drops the other; main seeds tool_call, as the composer does.
    //
    // But a seeded tool_call and a CHOSEN one are not the same thing (F784). The composer
    // exists to let a conversation run a different tool-call model (conversations/new.js:
    // it seeds tool_call from main, then overrides it when its own picker is set), and this
    // header overwrote that choice on every model apply — so switching the chat model once
    // silently undid the whole point of the composer's picker. There is no flag saying which
    // it was, but the seed makes them equal: a stored tool_call that EQUALS main was seeded
    // and keeps tracking main; one that DIFFERS was chosen here and is carried through, the
    // same way the efforts below carry tool_call's level untouched.
    const models = {};
    const storedTool = detail.models?.tool_call;
    const ownTool = storedTool && storedTool !== detail.models?.main ? storedTool : null;
    if (mainName) { models.main = mainName; models.tool_call = ownTool || mainName; }
    else if (ownTool) models.tool_call = ownTool;   // clearing main keeps a chosen tool role
    if (uncName) models.uncensored = uncName;
    // D216 (d): the supervisor role is SENT, not dropped. Before this picker existed the body
    // was built from main/tool_call/uncensored/decision only — and `validate_models` replaces
    // the block wholesale, so an omitted role is a DELETION: a `supervisor` set by hand in
    // routine.yaml was erased by the next model save anyone made from this header.
    if (supSel.value) models.supervisor = supSel.value;
    const decName = decSel ? decSel.value : detail.models?.decision;
    if (decName) models.decision = decName;
    if (detail.models?.decision_media) models.decision_media = detail.models.decision_media;
    // the same wholesale replace for efforts: send every role's level, tool_call's unchanged
    const efforts = {};
    if (mainEff.value) efforts.main = mainEff.value;
    if (detail.efforts?.tool_call) efforts.tool_call = detail.efforts.tool_call;
    if (uncEff.value) efforts.uncensored = uncEff.value;
    const saved = await act(apply, async () => {
      const res = await api(`/api/conversations/${slug}`, { method: "PATCH",
        body: { models, efforts } });
      if (isLive() && detail.run_id) {
        // a live reply switches each role at its next turn boundary
        for (const [kind, model, effort] of [["main", mainName, mainEff.value],
                                             ["uncensored", uncName, uncEff.value]])
          if (model || effort) await api(`/api/runs/${detail.run_id}/model`,
            { method: "POST", body: { model, effort, kind } }).catch(() => {});
      }
      return res;
    }, `model → ${mainName || sysLabel}${mainEff.value ? ` · ${mainEff.value}` : ""}`
      + `${uncName ? ` · uncensored → ${uncName}` : ""}`);
    if (saved) apply.hidden = true;
  };
  return el("span", { class: "conv-model" },
    el("span", { class: "faint small" }, "model"), mainSel, mainEff,
    el("span", { class: "faint small" }, "uncensored"), uncSel, uncEff,
    el("span", { class: "faint small" }, "supervisor"), supSel,
    ...(decSel ? [el("span", { class: "faint small" }, "decide"), decSel] : []), apply);
}

export function renderHead(head, detail, stateChip,
                           { slug, isLive, onListChanged, family, railBody = null }) {
  const title = el("h1", { class: "conv-h1", contenteditable: "plaintext-only",
    spellcheck: "false" }, detail.title || slug);
  // `saved` is the title the conversation HAS — it moves with every save, or renaming one back
  // to where it started compared equal to a stale baseline and was silently skipped.
  let saved = detail.title || slug;
  title.onblur = async () => {
    const t = title.textContent.trim();
    if (!t) { title.textContent = saved; return; }   // a cleared heading is no new name
    if (t === saved) return;
    try {
      await api(`/api/conversations/${slug}`, { method: "PATCH", body: { title: t } });
      saved = t;
      onListChanged();
    } catch (err) { toastError(err); }
  };
  const tagsRow = el("span", { class: "conv-tagline" },
    tagsEditor(detail.tags, async (next) => {
      await api(`/api/conversations/${slug}`, { method: "PATCH", body: { tags: next } });
      onListChanged();
    }, { placeholder: "add tag…" }));
  const del = el("button", { class: "btn small danger" }, "delete");
  del.onclick = async () => {
    if (!(await confirmDialog("Delete this conversation? It is unversioned — this cannot be undone.", { confirmLabel: "delete" }))) return;
    try { await api(`/api/conversations/${slug}`, { method: "DELETE" }); navigate("#/conversations"); }
    catch (err) { toastError(err); }
  };
  // capabilities: budgets (per-reply ceilings) + permission toggles (routine-only ones
  // greyed) + rules read-only
  const caps = el("details", { class: "small conv-caps" },
    el("summary", { style: "cursor:pointer;color:var(--ink-2)" },
      `⚙ capabilities & budgets${detail.workdir ? ` · project: ${detail.workdir}` : ""}`));
  const capBody = el("div", { class: "conv-opts" });
  const b = detail.budgets || {};
  const numIn = (v, min = "1") => el("input", { type: "number", min, value: v,
    class: "tight", style: "width:90px;padding:3px 6px" });
  // fallbacks mirror CONVERSATION_BUDGETS (conversations.py): no ceiling unless one is set
  // (-1 = unlimited); a ceiling here is a runaway backstop, never a pace
  const turnsIn = numIn(b.max_turns ?? -1, "-1");
  const minsIn = numIn(b.max_wall_clock_min ?? -1, "-1");
  const tokIn = numIn(b.max_total_tokens ?? -1, "-1");
  // D216 (c): the two ceilings this editor never carried. `max_cost` is the spend backstop a
  // conversation had none of — created at -1 like every other, so the one run type with a human
  // driving it was also the only one with no dollar cap. `ask_timeout_min` is minutes a BLOCKING
  // question waits before the reply continues on its stated default, which matters most here,
  // where questions are the medium; it is a positive number, never -1.
  const costIn = numIn(b.max_cost ?? -1, "-1");
  const askIn = numIn(b.ask_timeout_min ?? 480, "1");
  const saveBudgets = el("button", { class: "btn small" }, "save budgets");
  saveBudgets.onclick = () => act(saveBudgets,
    () => api(`/api/conversations/${slug}`, { method: "PATCH", body: { budgets: {
      max_turns: +turnsIn.value || -1, max_wall_clock_min: +minsIn.value || -1,
      max_total_tokens: +tokIn.value || -1, max_cost: +costIn.value || -1,
      // never `|| -1`: an unlimited ask timeout is what a stated default exists to end, so a
      // blank or zero field keeps the server's own value rather than lifting the ceiling.
      ...(+askIn.value > 0 ? { ask_timeout_min: +askIn.value } : {}) } } }),
    "budgets saved — they cap EACH reply, from the next one");
  const budgetField = (label, input) => el("label", { style: "flex-direction:column" },
    el("span", { class: "faint" }, label), input);
  capBody.append(el("div", { class: "row", style: "gap:12px;flex-wrap:wrap;align-items:flex-end" },
    budgetField("turns / reply (-1=∞)", turnsIn), budgetField("minutes / reply (-1=∞)", minsIn),
    budgetField("tokens / reply (-1=∞)", tokIn),
    budgetField("$ / reply (-1=∞)", costIn),
    budgetField("ask timeout (min)", askIn), saveBudgets));
  // Folder access (D82): the same read/write roots the composer grants at create time,
  // editable mid-conversation. Saved to config wholesale; they reach the NEXT reply's
  // boot (a live reply keeps the roots it booted with) — same contract as budgets above.
  const readRoots = rootsEditor(detail.fs_read_roots, { pickTitle: "add a read root" });
  const writeRoots = rootsEditor(detail.fs_write_roots, { pickTitle: "add a write root" });
  const saveRoots = el("button", { class: "btn small" }, "save folder access");
  saveRoots.onclick = () => act(saveRoots,
    () => api(`/api/conversations/${slug}`, { method: "PATCH", body: {
      fs_read_roots: readRoots.value(), fs_write_roots: writeRoots.value() } }),
    "folder access saved — applies from the next reply");
  capBody.append(el("div", { class: "mt" },
    el("div", { class: "faint small" }, "folder access — directories the conversation may "
      + "use beyond its own; the first write root is the project folder"),
    el("div", { class: "row", style: "gap:20px;flex-wrap:wrap;align-items:flex-start" },
      el("div", {}, el("span", { class: "faint small" }, "read"), readRoots.node),
      el("div", {}, el("span", { class: "faint small" }, "write"), writeRoots.node)),
    el("div", { class: "row mt" }, saveRoots)));
  // Deliberation: saved to config on release (next reply composes with it) AND, when a
  // reply is live, the current run is re-leveled too — a conversation IS one run, so the
  // durable/live distinction collapses here.
  const delib = deliberationControl(detail.deliberation || "deliberate", {
    onCommit: async (level) => {
      try {
        await api(`/api/conversations/${slug}`, { method: "PATCH",
          body: { deliberation: level } });
        if (isLive() && detail.run_id) {
          await api(`/api/runs/${detail.run_id}/deliberation`,
            { method: "POST", body: { level } }).catch(() => {});
        }
        toast(`deliberation: ${level}`);
      } catch (err) { toastError(err); }
    },
  });
  capBody.append(el("div", { class: "row mt", style: "gap:10px;align-items:flex-start" },
    el("span", { class: "faint small", style: "min-width:150px;padding-top:4px" },
      "deliberation — thinking on paper"),
    delib.node));
  // The ESCALATION LADDER (D216 part d): whether this thread's replies are supervised, how high
  // the ladder may go, and its two turn knobs. The engine never gated it on being a routine —
  // `engine/oversight/ladder.ladder_settings` reads the config object composed at each reply's boot, and a
  // conversation IS a RoutineConfig — so only this surface and the PATCH vocabulary were missing.
  // Saves on commit (no accept bar here) and reaches the NEXT reply, like every other field on
  // this panel. One panel, the routine page's own controls, so the floors cannot drift.
  capBody.append(el("div", { class: "faint small mt" }, "escalation ladder — whether a reply in "
    + "this thread is supervised by a rung above it, how high the ladder may go, and how often "
    + "a rung may be asked for. The switch and rung height are config; the two turn numbers are "
    + "tuning. A change applies from the next reply"),
    ladderPanel(detail, {
      onPatch: async (body) => {
        try {
          await api(`/api/conversations/${slug}`, { method: "PATCH", body });
          toast("ladder saved — applies from the next reply");
        } catch (err) { toastError(err); }
      },
    }).node);
  capBody.append(abilitiesPanel(detail.permissions, detail.capabilities, {
    onSave: async (payload) => {
      try {
        await api(`/api/conversations/${slug}/permissions`, { method: "PUT", body: payload });
        toast("permissions saved — they apply from the next reply");
      } catch (err) { toastError(err); }
    },
  }).node);
  // Connections: bind an OAuth account per provider so connector utils (google-api, notion…)
  // get a live access token — the same card routines use. D55 closes R70: a conversation could
  // not bind a Google connection because this surface existed only on routine pages.
  capBody.append(el("div", { class: "faint small mt" }, "connections — bind an OAuth account so "
    + "connector utils get a live token (google-api, notion…)"),
    connectionsCard(detail.connections || {}, {
      onSave: (connections) => api(`/api/conversations/${slug}`,
        { method: "PATCH", body: { connections } }),
    }));
  // Machines: bind a catalog SSH host so the `remote` util reaches it — the same card the
  // routine page uses (D102, R475/R496: heavy conversation work had no way onto the GPU box;
  // the machine:<name> access request is the in-run twin of this panel).
  capBody.append(el("div", { class: "faint small mt" }, "machines — bind a remote SSH host so "
    + "the remote util can act on it; applies from the next reply"),
    machinesCard(detail.machine_catalog || [], detail.machines || [], {
      onSave: (machines) => api(`/api/conversations/${slug}`,
        { method: "PATCH", body: { machines } }),
    }));
  capBody.append(rootCheckControl(detail.root_check, {
    onSave: (mode) => api(`/api/conversations/${slug}`, { method: "PATCH", body: { root_check: mode } }),
  }));
  // Own secrets (D216 rank 1): credentials belonging to THIS conversation. The engine has
  // always injected `secrets.d/<slug>.env` into a conversation's util calls — the slug keys
  // the scoped store whichever home it lives in — but there was no way to PUT one there, so
  // the only credentials a conversation could use were the central store's, exposure gate and
  // all. The same card the routine page mounts, pointed at the conversation router.
  capBody.append(el("div", { class: "faint small mt" }, "own secrets — credentials belonging to "
    + "THIS conversation; they need no exposure decision and override a central name of the "
    + "same value for its runs"),
    ownSecretsCard(slug, { base: "/api/conversations", subject: "conversation" }));
  // Secret exposure (D216 part a): which of the SHARED store's secrets this conversation's util
  // calls may receive — the three-state dial a routine's settings page has carried since D103
  // and no conversation had. The clear routes beside it can only remove a row that already
  // EXISTS, so before this the exposure decision for a thread was reachable only by the engine
  // asking at first use, and withholding a name in advance meant hand-editing routine.yaml.
  // One named row per change, because this panel writes on click and has no draft to accept.
  capBody.append(el("div", { class: "faint small mt" }, "secret exposure — which of the SHARED "
    + "store's secrets this conversation's util calls may receive. An undecided secret is asked "
    + "about the FIRST time a util call declares it; a change applies from the next reply"),
    secretExposureCard(slug));
  // Held grants (D216 rank 1): the allow-forever rows this conversation's `grants:` mapping
  // carries — what a Decisions `allow_forever` wrote for the one class with no native switch
  // (`secret:`). The engine honours such a row for a conversation exactly as for a routine, but
  // no surface ever showed it: the operator could not read what a thread had been granted, nor
  // take it back short of hand-editing routine.yaml. The routine page has both (its *Secret
  // exposure* dial sets a name back to "ask on first use"); this is a conversation's.
  capBody.append(el("div", { class: "faint small mt" }, "granted forever — access this "
    + "conversation's requests were allowed FOREVER; the engine hands it over without asking. "
    + "Removing a row returns the entity to undecided (asked on first use again)"),
    heldGrantsCard(slug));
  // Declined access (F783): the deny-forever tombstones this conversation carries. A
  // Decisions-page deny writes the row into its own routine.yaml and the engine then refuses
  // the entity and stops asking — and the only editor that removed such a row was the ROUTINE
  // page's, which no conversation has, so one mis-click denied a capability for the life of
  // the thread. Clearing a row only ever loosens a denial (back to undecided/requestable).
  capBody.append(el("div", { class: "faint small mt" }, "declined access — what this "
    + "conversation's requests were declined FOREVER; it no longer asks and the engine refuses "
    + "them. Removing a row returns the entity to undecided (requestable again)"),
    declinedAccessCard(slug));
  // General rules: a conversation shifts topic mid-thread, so a newly bound rule is pushed
  // to the reply in flight as well as saved for every reply after it (the server does both).
  const ruleHost = el("div", { class: "mt" });
  const buildRules = async () => {
    const lib = await api("/api/library").catch(() => ({ rules: [] }));
    return rulePicker(lib.rules || [], detail.rules || [], {
      live: isLive(),
      onSave: async (payload) => {
        await api(`/api/conversations/${slug}/rules`, { method: "POST", body: payload });
      },
    }).node;
  };
  capBody.append(el("div", { class: "faint small mt" }, "general rules — shared library prose "
    + "it applies to this thread; binding one applies from the current reply on"), ruleHost);
  buildRules().then((n) => ruleHost.replaceChildren(n));
  caps.append(capBody);
  // Branching (F325): fork this thread at a turn, or hand a branch's result back. Sits beside
  // delete because both are lifecycle decisions about the conversation as a whole.
  // `family` (D306 pt 5): the lineage route is asked only when the list rows say this thread
  // HAS a parent or a branch — it reads every conversation's routine.yaml to answer.
  // `railBody` (D306 pt 2): the rail's BRANCHES section, fed by the lineage read this bar
  // already makes. One read answers both the header's line and the rail's live rows.
  const branchBar = branchControls(slug, { family, railBody });
  head.replaceChildren(
    el("div", { class: "conv-head-row" }, stateChip, title,
      el("span", { style: "margin-left:auto" }), branchBar.node, del),
    el("div", { class: "conv-head-row sub" }, modelControl(detail, slug, isLive),
      el("span", { class: "conv-tagwrap" }, el("span", { class: "faint small" }, "tags"), tagsRow)),
    caps);
  // The branch bar is returned so the view can ask for a fresh lineage when a run of THIS
  // conversation's family starts or finishes — the rail's rows carry live state, and the
  // alternative to one event-driven read is a poll (D306 pt 2 says never polled).
  return branchBar;
}
