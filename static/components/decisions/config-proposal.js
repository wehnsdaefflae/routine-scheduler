// The config bridge on a decision: a run cannot edit config, so it proposes a `config_patch`, and
// approving it here PATCHes the config that owns it and records that on the decision. One factory
// for every surface that renders a question — each mounts its OWN band, because an answered card is
// a different element tree from the open one.
//
// This module is the only writer. The band is a drawn surface (proposal-surface.js) that sends an
// event; the PATCH, the check that every key landed, and the record of it are made here.

import { api } from "/static/data/api.js";
import { chip, el, toast, toastError } from "/static/lib/util.js";
import { markAnswered } from "/static/data/questions-store.js";
import { PROPOSAL_EVENTS, proposalSurface } from "/static/components/decisions/proposal-surface.js";
import { surfaceHost } from "/static/components/decisions/surface-host.js";

//: The patch keys that name another config than the asker's own: the instance's, and one row of
//: its model catalog (the same words as in rsched's config-patch routing).
const SERVER_KEY = "server";
const MODEL_ROW_KEY = "model_row";

/** Where a patch lands: `{ url, noun, body, label }`, plus `target` when that is another routine
 *  than the asker. An empty `url` makes the band read-only. The patch body decides first, then the
 *  target the server resolved, then the asker's home. */
function destination(q) {
  const patch = q.config_patch;
  if (Object.hasOwn(patch, SERVER_KEY)) {
    return { url: "/api/settings/server", noun: "instance", body: patch[SERVER_KEY],
             label: "proposed instance config change — a run can't edit config.yaml, so "
                    + "approve it here:" };
  }
  if (Object.hasOwn(patch, MODEL_ROW_KEY)) {
    // the row's name travels in the URL, so the body is the changed fields alone
    const { name, ...rest } = patch[MODEL_ROW_KEY] || {};
    return { url: `/api/settings/models/${encodeURIComponent(name || "")}/row`,
             noun: `model catalog row "${name}"`, body: rest,
             label: `proposed change to the model catalog row "${name}" — a run can't edit `
                    + "config.yaml, so approve it here:" };
  }
  // The server says when a PATCH could only fail: the target was deleted, or the filing check
  // would refuse the body today. Both are read-only with the reason.
  if (q.config_target_gone) {
    return { url: "",
             label: `proposed config change for ${q.config_target}, which this instance no `
                    + "longer holds — there is nothing left to patch. Answer in text; the "
                    + "change belongs to whatever replaced it, if anything did:" };
  }
  if (q.config_patch_unfit) {
    return { url: "",
             label: "proposed config change this instance would refuse, so there is nothing "
                    + `to approve — ${q.config_patch_unfit} Answer in text, or dismiss it:` };
  }
  const home = q.config_target ? "routines"
    : q.conversation ? "conversations" : q.background ? "" : "routines";
  if (!home) {
    return { url: "",
             label: "proposed config change — this decision's home has no config to patch "
                    + "(a detached task / setup workspace is one-shot); answer in text, and make "
                    + "any lasting change on the owning conversation or routine:" };
  }
  // named by what it patches, never by who asked: a proposal may be for another routine
  const noun = home === "conversations" ? "conversation" : "routine";
  const target = q.config_target || q.routine;
  const elsewhere = target !== q.routine;
  return {
    url: `/api/${home}/${target}`, noun, body: patch, target: elsewhere ? target : "",
    label: elsewhere
      ? `proposed config change for ${target} — ${q.routine} asked for it on that `
        + `${noun}'s behalf; approving it patches ${target}, not ${q.routine}:`
      : "proposed config change — a run can't edit routine.yaml, so approve it here:",
  };
}

/** PATCH the config, refusing to call it applied unless the endpoint names every key it was sent:
 *  a field an endpoint does not support is dropped there without an error. */
async function patchConfig({ url, body, noun }) {
  const res = await api(url, { method: "PATCH", body });
  const missing = Object.keys(body).filter((k) => !(res.updated || []).includes(k));
  if (missing.length) {
    throw new Error(`${missing.join(", ")}: not applicable to a ${noun} — `
      + "the proposal needs a different route; answer in text instead");
  }
}

/** Record the application where the asking run reads it. On an open question that IS its answer;
 *  an answered one keeps its answer, because filing another would re-open the decision. */
async function recordApplied(q) {
  if (q.answered) {
    await api(`/api/questions/${q.qid}/patch-applied`, { method: "POST" });
    return;
  }
  const text = "approved & applied the proposed config change";
  await api(`/api/questions/${q.qid}/answer`,
    { method: "POST", body: { text, config_patch_applied: true } });
  markAnswered(q.qid, text);   // or a read begun before this POST repaints the card as open
}

/** Whether the band of `q` has a control that can apply its change. */
export const canApply = (q) => Boolean(destination(q).url);

/** What stands beside the change `q` proposes: how answering and applying relate, and what is still
 *  open. Where nothing can apply it, no hint sends the reader to a control that is not there.
 *  `afterwards` says where the change of an open question can still be taken once it is answered. */
export function proposalHint(q, afterwards = "") {
  if (q.answered) {
    return "the proposed config change was NOT applied" + (canApply(q)
      ? " — answering never applies it; approve it here while it is still offered"
      : ", and nothing here can apply it");
  }
  return canApply(q)
    ? `answering never applies it — take the change here first; afterwards ${afterwards}`
    : "nothing can apply this change — your answer is only words to the run";
}

/** The proposal of `q` in a slot of its own, over the form that answers it, or null when there is
 *  nothing to approve. It stands ABOVE the form because answering never applies a patch, and an
 *  answer clears the form away. `clearWarn` and `onApplied` are configProposal's, `afterwards` is
 *  proposalHint's. */
export function proposalSlot(q, { clearWarn, onApplied,
                                  afterwards = "the proposal waits on the Decisions page" } = {}) {
  const slot = el("div", {});
  const band = configProposal(q, { host: slot, clearWarn, onApplied });
  if (!band) return null;
  slot.append(band, el("div", { class: "small faint mt", "data-proposal-hint": "" },
    proposalHint(q, afterwards)));
  return slot;
}

/** The proposal band for `q`, or null when there is nothing left to approve: no patch, an audit
 *  decision, a patch already applied, or a card its routine took back, which takes no further act.
 *  `host` is the element the applied receipt replaces, `clearWarn` drops the panel's warning tint,
 *  `onApplied` runs once the change is live and recorded. */
export function configProposal(q, { host, clearWarn = null, onApplied = null }) {
  if (!q.config_patch || q.meta || q.config_patch_applied || q.withdrawn) return null;
  const dest = destination(q);
  const where = dest.target || `the ${dest.noun}`;
  const node = el("div", { "data-config-proposal": String(q.qid ?? "") });

  // ONE apply in flight. The lock is data: a drawn button is a new element on every repaint.
  let applying = false;
  const lock = (on) => { applying = on; surface.set("/applying", on); };
  const apply = async () => {
    if (applying) return;
    lock(true);
    try {
      await patchConfig(dest);
      await recordApplied(q);
    } catch (err) { toastError(err, 5000); lock(false); return; }
    q.config_patch_applied = true;
    toast(`config change applied to ${where}`);
    clearWarn?.();
    surface.close();
    host.replaceChildren(el("div", { class: "flow-note" },
      chip("applied", "ok"),
      el("span", {}, `the config change was applied to ${where}`)));
    onApplied?.();
  };

  const surface = surfaceHost(node, { kind: "proposal", qid: q.qid, what: "this proposal",
                                      handlers: { [PROPOSAL_EVENTS.apply]: apply } });
  surface.show((surfaceId) => proposalSurface({
    surfaceId, label: dest.label, patch: q.config_patch,
    applyLabel: dest.url ? "approve & apply" : null, qid: q.qid }));
  return node;
}
