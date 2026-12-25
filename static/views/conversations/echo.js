// The optimistic ECHO of a sent message. No transcript event carries a message until the woken reply
// (or the live reply's next turn) picks it up, so the thread shows it at once and keeps showing it
// across remounts until the matching `user_injection` arrives. Until then the message is still the
// person's: the bubble revises or withdraws it.

import { api } from "/static/data/api.js";
import { el, toast, toastError } from "/static/lib/util.js";
import { typedBody, userEcho } from "/static/views/conversations/bubbles.js";

/** The echo of the conversation `slug`, as `{ node, show, settle }`. One message at a time: a second
 *  send replaces the first's bubble. */
export function createEcho(slug) {
  const node = el("div", { class: "chat-echo" });
  let pending = null;      // { text, id } — the message shown, until the transcript carries it

  const paint = () => node.replaceChildren(
    ...(pending ? [userEcho(pending.text, controls(pending))] : []));

  /** What the bubble can do to `message`, or undefined without an id to name it by. The message may
   *  be read by the model while a request is out, so only a still-shown one is repainted. */
  function controls(message) {
    if (!message.id) return undefined;
    const url = `/api/conversations/${slug}/messages/${message.id}`;
    const repaint = () => { if (pending === message) paint(); };
    return {
      async onRevise(text) {
        if (!text.trim()) return;
        try {
          await api(url, { method: "PUT", body: { text } });
          message.text = text;
          toast("revised — the model reads this version");
        } catch (err) { toastError(err, 5000); }
        repaint();
      },
      async onWithdraw() {
        try {
          await api(url, { method: "DELETE" });
          if (pending === message) { pending = null; paint(); }
          toast("withdrawn — the model never sees it");
        } catch (err) { toastError(err, 5000); repaint(); }
      },
      onCancel: repaint,
    };
  }

  return {
    node,
    show(text, id = "") { pending = { text, id }; paint(); },
    /** Drop the echo when `ev` is its message arriving. Compared by the typed body on both sides:
     *  the transcript's text is dressed with the reference line and the attachment block. */
    settle(ev) {
      if (!pending || ev.type !== "user_injection") return;
      if (typedBody(ev.payload?.text) !== typedBody(pending.text)) return;
      pending = null;
      paint();
    },
  };
}
