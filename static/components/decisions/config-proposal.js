// The config bridge on a decision card, as ONE factory both card shapes call (R2189). A run
// can't edit config, so it proposes the change as a `config_patch` on the decision; approving
// it here PATCHes the owning config and resolves the ask.
//
// FOUR surfaces, each with its own PATCH route (R102: a conversation's decision must hit
// /api/conversations — PATCHing /api/routines with a conversation slug 404s, so the patch
// silently never landed):
//   - a routine        → PATCH /api/routines/<slug>
//   - a conversation   → PATCH /api/conversations/<slug>
//   - the INSTANCE     → PATCH /api/settings/server, when the patch names {"server": {...}}
//     (operator, 2026-10-19). Until that surface existed, an approved instance-wide change had
//     no door at all: two sat 10 and 3 days in config-optimizer's ledger (R2702).
//   - ONE MODEL CATALOG ROW → PATCH /api/settings/models/<row>/row, when the patch names
//     {"model_row": {"name": <row>, …}}. The instance surface reaches the role POINTERS and
//     seals the catalogs; this one lifts that seal for the non-credential leaves of a row that
//     already exists, so a routine that measured a symptom down to one field can propose it.
// A detached task / clarify workspace has none — its proposal renders read-only rather than
// pretending a button would work.
//
// Lives in its own module because `views/decisions/page.js` is at its size ceiling, and because the
// surface routing is now a table rather than a nested ternary.
//
// Why a factory and not one node moved between panels: an ANSWERED card renders through the
// settled-receipt branch of `item`, a different element tree with no proposal body in it, so
// the open card's node is not reachable from there. `append` RELOCATES a mounted node, so
// reusing one instance carried the live apply button into whatever had just been wiped. Each
// panel therefore mounts its OWN proposal with its own handler; `host` is the element that
// panel wants the applied-receipt written into, and `clearWarn` drops its blocking tint.
//
// IT RENDERS THROUGH A2UI (D321 step 2). The band is no longer built as DOM here: it is DECLARED
// as a surface (`proposal-surface.js`), fed to a `SurfaceStore` exactly as a transport would feed
// an agent's stream, and drawn by the protocol's renderer. The returned contract is unchanged —
// a node, or null when there is nothing to propose — so neither card shape was touched.
//
// WHAT THE PROTOCOL DOES NOT GET, and this is the whole reason the conversion is safe. The apply
// is an A2UI agent EVENT; the PATCH, the HONESTY GATE that verifies every key actually landed,
// and the answer-route call that records the application are all still THIS module's. One writer
// of a config change, one place that checks the endpoint's own `updated` list against what was
// sent. A surface that patched anything itself would put that gate on the wrong side of the
// boundary — and a proposal that reports success for a key the endpoint silently dropped is
// precisely the defect R102 named.
//
// The APPLIED RECEIPT is likewise the host's: applying REPLACES the band in the host element the
// calling panel chose (R2778), so the surface is deleted — the protocol's own way to say a
// proposal is no longer a proposal — and what is left in its place is the panel's receipt.

import { api } from "/static/data/api.js";
import { chip, el, toast, toastError } from "/static/lib/util.js";
import { markAnswered } from "/static/data/questions-store.js";
import { mountSurface } from "/static/a2ui/render.js";
import { PROPOSAL_EVENTS, proposalSurface } from "/static/components/decisions/proposal-surface.js";
import { SurfaceStore } from "/static/a2ui/surface.js";

// The server patch's routing key, and the one place this client knows it (engine:
// configflow.SERVER_KEY).
const SERVER_KEY = "server";
// One row of the MODEL CATALOG (engine: configflow.MODEL_ROW_KEY). Its body names the row in
// `name` and the leaves to change beside it; the row travels in the URL so the PATCHed body is
// the changed fields alone — which is what the honesty gate below compares `updated` against.
const MODEL_ROW_KEY = "model_row";

//: One surface id per BAND: both card shapes mount their own proposal for the same decision, so
//: two are live at once and a shared id is the integrity error the store is right to raise.
let bands = 0;

// What a patch is FOR → where it lands. Resolved from the PATCH BODY first (a `server` key
// names the instance whoever asked), then from the asker's home.
function surfaceOf(q) {
  if (q.config_patch && Object.hasOwn(q.config_patch, SERVER_KEY)) {
    // The instance config. There is no target slug and no "elsewhere": config.yaml is nobody's
    // routine, which is why the engine refuses a patch mixing `server` with routine fields.
    return { url: "/api/settings/server", noun: "instance", body: q.config_patch[SERVER_KEY],
             label: "proposed instance config change — a run can't edit config.yaml, so "
                    + "approve it here:" };
  }
  if (q.config_patch && Object.hasOwn(q.config_patch, MODEL_ROW_KEY)) {
    // One row of the instance's model catalog. The engine refuses a body without a `name` at
    // filing time, so the row is here; `rest` is what the route takes, and what the honesty
    // gate verifies came back in `updated`.
    const { name, ...rest } = q.config_patch[MODEL_ROW_KEY] || {};
    return { url: `/api/settings/models/${encodeURIComponent(name || "")}/row`,
             noun: `model catalog row "${name}"`, body: rest,
             label: `proposed change to the model catalog row "${name}" — a run can't edit `
                    + "config.yaml, so approve it here:" };
  }
  // The engine resolved and validated the target at ask time (engine/asks/protocol.py) against the
  // ROUTINES home whoever asked, so a named target is a routine that existed THEN — and a
  // DELETION since is what breaks that invariant. The server says so (`config_target_gone`,
  // readmodels/decisions/prospects); here it takes the same read-only shape a homeless proposal takes,
  // because a button whose PATCH can only 404 is worse than no button: it reads as an apply
  // that keeps failing, and one such card was clicked 17 times.
  if (q.config_target_gone) {
    return { url: "", noun: "routine", target: q.config_target, elsewhere: true,
             body: q.config_patch,
             label: `proposed config change for ${q.config_target}, which this instance no `
                    + "longer holds — there is nothing left to patch. Answer in text; the "
                    + "change belongs to whatever replaced it, if anything did:" };
  }
  // The server re-asks the filing check of the STORED body (`config_patch_unfit`,
  // readmodels/decisions/prospects): a record filed before a check existed, or a vocabulary that moved
  // since, would PATCH into a 4xx on every click. Read-only with the reason, like a gone target.
  if (q.config_patch_unfit) {
    return { url: "", noun: "routine", target: q.config_target || q.routine, elsewhere: false,
             body: q.config_patch,
             label: "proposed config change this instance would refuse, so there is nothing "
                    + `to approve — ${q.config_patch_unfit} Answer in text, or dismiss it:` };
  }
  const home = q.config_target ? "routines"
    : q.conversation ? "conversations" : q.background ? "" : "routines";
  // what the button patches is named by the surface it posts to, never by who asked: a
  // conversation's proposal for a routine patches a ROUTINE
  const noun = home === "conversations" ? "conversation" : "routine";
  // D123/F458: a config_patch may be FOR another routine (config-optimizer's whole job), so the
  // patch goes to the TARGET, not to whoever asked — the old hardwiring to q.routine silently
  // rewrote the asker's own config and reported success (R1343). That holds for a conversation
  // too: forcing q.routine here posted the patch to /api/routines/<the conversation>.
  const target = q.config_target || q.routine;
  const elsewhere = target !== q.routine;
  return {
    url: home ? `/api/${home}/${target}` : "", noun, target, elsewhere, body: q.config_patch,
    label: home
      ? (elsewhere
         ? `proposed config change for ${target} — ${q.routine} asked for it on that `
           + `${noun}'s behalf; approving it patches ${target}, not ${q.routine}:`
         : "proposed config change — a run can't edit routine.yaml, so approve it here:")
      : "proposed config change — this decision's home has no config to patch "
        + "(a detached task / setup workspace is one-shot); answer in text, and make "
        + "any lasting change on the owning conversation or routine:",
  };
}

export function configProposal(q, { host, clearWarn, onApplied }) {
  if (!q.config_patch || q.meta || q.config_patch_applied) return null;
  const s = surfaceOf(q);
  const where = s.elsewhere ? s.target : `the ${s.noun}`;

  bands += 1;
  const surfaceId = `proposal:${q.qid ?? "none"}:${bands}`;
  const store = new SurfaceStore();
  const node = el("div", { "data-config-proposal": String(q.qid ?? "") });

  // ONE apply in flight. The lock travels as DATA (`/applying`): a drawn button is a new element
  // on every paint, so a lock held on the element would be dropped by the first repaint the
  // protocol causes — and the control that could start a second PATCH is drawn disabled by that
  // one write rather than by anything touching the button.
  let applying = false;
  const lock = (on) => {
    applying = Boolean(on);
    if (store.get(surfaceId)) {
      store.apply({ updateDataModel: { surfaceId, path: "/applying", value: Boolean(on) } });
    }
  };

  const apply = async () => {
    if (applying) return;
    lock(true);
    try {
      const res = await api(s.url, { method: "PATCH", body: s.body });
      // Honesty gate (R102): a field the endpoint doesn't support is silently dropped
      // server-side — verify every patch key was actually applied before telling the routine
      // (and the user) it was. `updated` is the endpoint's applied-field list.
      const missing = Object.keys(s.body).filter((k) => !(res.updated || []).includes(k));
      if (missing.length) {
        throw new Error(`${missing.join(", ")}: not applicable to a ${s.noun} — `
          + "the proposal needs a different route; answer in text instead");
      }
      // An ALREADY-ANSWERED card must not be answered again: the answer route is what files a
      // decision, and re-filing one that is settled would resurrect it as open. Applying the
      // patch is the whole act there; the answer already exists.
      //
      // R2778: either way the RECORD has to say the patch was applied, because the asking run
      // reads that field now (messages/questions → the state digest). A fresh answer
      // carries the signal; an answer already filed is corrected through its own route, which
      // touches no answer text and re-opens nothing. Without this the run would be told "NOT
      // APPLIED" about a change that IS live — worse than the silence R2778 replaced.
      if (!q.answered) {
        const text = "approved & applied the proposed config change";
        await api(`/api/questions/${q.qid}/answer`,
          { method: "POST", body: { text, config_patch_applied: true } });
        // Apply files a real answer, so it has the same race as the answer form: record it in
        // the shared store or a read that began before this POST repaints the card as open
        // (F780). The form's own path goes through `settled`; this is the other writer.
        markAnswered(q.qid, text);
      } else {
        await api(`/api/questions/${q.qid}/patch-applied`, { method: "POST" });
      }
      q.config_patch_applied = true;
      toast(`config change applied to ${where}`);
      clearWarn();
      // The proposal is no longer a proposal, which the protocol spells `deleteSurface`; the
      // receipt that replaces it is the calling panel's, written into the host it chose.
      if (store.get(surfaceId)) store.apply({ deleteSurface: { surfaceId } });
      renderer?.destroy();
      host.replaceChildren(el("div", { class: "flow-note" },
        chip("applied", "ok"),
        el("span", {}, `the config change was applied to ${where}`)));
      onApplied();
    } catch (err) { toastError(err, 5000); lock(false); }
  };

  // The surface's agent events, routed. An event this host does not handle is REPORTED in place
  // and nothing is patched: an agent naming an event with no handler is a protocol mismatch, and
  // the band saying so is how that gets found — swallowing it is how a config change looks
  // applied and is not.
  const onEvent = (event) => {
    if (event.name === PROPOSAL_EVENTS.apply) { apply(); return; }
    node.append(el("div", { class: "a2-error", "data-code": "UNKNOWN_EVENT" },
                   `this surface sent "${event.name}", which this host does not handle`));
  };

  let renderer = null;
  try {
    store.apply(proposalSurface({ surfaceId, label: s.label, patch: q.config_patch,
                                  applyLabel: s.url ? "approve & apply" : null, qid: q.qid }));
    renderer = mountSurface(node, store, surfaceId, { onEvent });
  } catch (error) {
    // A PROTOCOL error is worth showing with its code: it means the envelope composed beside
    // this module is not one the renderer accepts, which is a defect in one of the two rather
    // than a problem with the proposal. Saying so beats an empty band, which a reader cannot
    // tell from a decision that proposes nothing.
    node.append(el("div", { class: "a2-error", "data-code": error?.code || "PROTOCOL_ERROR" },
                   error?.message || "this proposal could not be drawn"));
  }
  return node;
}
