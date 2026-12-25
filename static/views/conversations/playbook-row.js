// A conversation's playbook CAPTURE: the save and update controls under the composer, and the offer
// that asks for a save when the conversation earned one. The server decides whether and why to ask
// (rsched/readmodels/playbook_offer.py): `why: "turns"` asks in the composer row, `why: "final"` under
// the final reply, never both. Its `reason` is a fragment; the sentence around it is composed here.

import { api } from "/static/data/api.js";
import { el, toast, toastError } from "/static/lib/util.js";

/** A button that distils the conversation into a NEW playbook or, with `update`, folds it back into the
 *  playbook it was started from. Disabled while the model works, so a second click cannot start a
 *  second distillation. */
function saveButton(slug, cls, { update = "" } = {}) {
  const btn = el("button", { class: cls,
    title: update ? `revise the “${update}” playbook from this conversation`
                  : "distil this conversation into a reusable playbook" },
    update ? `⟳ update playbook: ${update}` : "＋ save as playbook");
  btn.onclick = async () => {
    btn.disabled = true;
    toast(update ? "revising the playbook…" : "distilling a playbook — a few seconds…");
    try {
      const r = await api(`/api/conversations/${slug}/playbook`, { method: update ? "PUT" : "POST" });
      toast(update ? `updated playbook “${r.slug}”`
                   : `saved playbook “${r.slug}”${r.axis ? `  ·  varies: ${r.axis}` : ""}`, 6000);
    } catch (err) { toastError(err, 6000); }
    btn.disabled = false;
  };
  return btn;
}

const offerFor = (detail, why) =>
  (detail.playbook_offer?.show && detail.playbook_offer.why === why ? detail.playbook_offer : null);

/** The row under the composer: always the save control, the update control when the conversation came
 *  from a playbook, and the `turns` offer when it did real work. */
export function playbookRow(slug, detail) {
  const offer = offerFor(detail, "turns");
  return el("div", { class: "row", style: "gap:8px;margin-top:6px;flex-wrap:wrap" },
    offer ? el("div", { class: "muted small", style: "flex-basis:100%", "data-pb-offer": true,
      title: `${offer.turns} turns of work, offered from ${offer.threshold}` },
      `This conversation did real work — ${offer.reason}?`) : null,
    saveButton(slug, offer ? "btn small" : "btn small ghost"),
    detail.playbook ? saveButton(slug, "btn small ghost", { update: detail.playbook }) : null);
}

/** The offer under the FINAL reply, as `{ node, refresh(isFinal) }`: an empty wrapper until something is
 *  offered, stamped with the verdict either way.
 *
 *  `refresh` re-reads the detail, once per conversation and only when the reply that just ended
 *  declared itself final: an ordinary ending must not cost a detail read per message. */
export function finalOffer(slug, detail) {
  const node = el("div", {});

  const paint = (d) => {
    const offer = offerFor(d, "final");
    node.setAttribute("data-final-offer", offer ? "final" : (d.playbook_offer?.why || "none"));
    if (!offer) { node.replaceChildren(); return; }
    // the composer row was painted at mount and may still carry the `turns` ask, which the ending
    // supersedes
    document.querySelector("[data-pb-offer]")?.remove();
    node.replaceChildren(el("div", { class: "pb-final" },
      el("div", { class: "pb-final-ask", "data-pb-final": true },
        `This conversation is done — ${offer.reason}?`),
      saveButton(slug, "btn small", { update: offer.mode === "update" ? d.playbook : "" })));
  };

  paint(detail);
  let asked = false;
  return {
    node,
    async refresh(isFinal) {
      if (!isFinal || asked) return;
      asked = true;
      try { paint(await api(`/api/conversations/${slug}`)); }
      catch { asked = false; /* the next final reply asks again */ }
    },
  };
}
