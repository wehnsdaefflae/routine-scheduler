// Drafts: text typed into a form survives a page refresh and a quick tab switch, for as long as
// the browser tab lives (util.js `session`). A draft belongs to a view (the hash path) and a
// stable field key, so the same field of the same view restores and two views never collide.
// Installed once by app.js for the whole console: edits are captured by delegation, and a
// MutationObserver restores fields as views render. Only a field that mounts EMPTY is restored,
// so a value the view loaded from the server is never overwritten by an old draft.

import { parseHash } from "/static/lib/router.js";
import { session } from "/static/lib/util.js";

const PREFIX = "rsched.formpersist.";
const SEL = "input, textarea, select";

/** Fields never remembered: non-text controls, one opted out with `data-nopersist`, and — by
 *  default, because a per-field opt-out is a guard the next form forgets — anything shaped like
 *  a credential. */
function skip(node) {
  if (!node.matches || !node.matches(SEL)) return true;
  if (node.type === "file" || node.type === "hidden" || node.type === "checkbox"
      || node.type === "radio" || node.type === "submit" || node.type === "button") return true;
  if (node.hasAttribute("data-nopersist") || credentialShaped(node)) return true;
  return !fieldKey(node);
}

// Matched against what DESCRIBES a field (name, id, placeholder, aria-label). An explicit
// `data-persist` key is the author's statement that the field holds a draft worth keeping, so it
// overrules the words — but never a password type, a mask or an autocomplete hint.
const CREDENTIAL_WORDS = /token|secret|password|key|pass|code/i;
const CREDENTIAL_AUTOCOMPLETE = new Set(["off", "new-password", "current-password",
                                         "one-time-code"]);

function credentialShaped(node) {
  if (node.type === "password" || node.hasAttribute("data-secret")) return true;
  if (CREDENTIAL_AUTOCOMPLETE.has((node.getAttribute("autocomplete") || "").toLowerCase()))
    return true;
  const masked = node.style && node.style.webkitTextSecurity;      // a masked textarea
  if (masked && masked !== "none") return true;
  if (node.hasAttribute("data-persist")) return false;
  return [node.id, node.getAttribute("name"), node.getAttribute("placeholder"),
          node.getAttribute("aria-label")].some((s) => s && CREDENTIAL_WORDS.test(s));
}

/** A field's stable key within its view: `data-persist`, id or name, else its placeholder — with
 *  its position when several same-tag fields share one, so the identical inputs of two cards
 *  never swap drafts. "" when nothing identifies it, and then it is not remembered. */
function fieldKey(node) {
  const explicit = node.getAttribute("data-persist") || node.id || node.getAttribute("name");
  if (explicit) return explicit;
  const ph = node.getAttribute("placeholder");
  if (!ph) return "";
  const same = [...document.querySelectorAll(node.tagName)]
    .filter((n) => n.getAttribute("placeholder") === ph);
  return same.length > 1 ? `ph:${ph}#${same.indexOf(node)}` : "ph:" + ph;
}

function storeKey(node) {
  return PREFIX + parseHash().path + "::" + fieldKey(node);
}

function save(node) {
  if (skip(node)) return;
  const k = storeKey(node);
  const v = node.value;
  if (v === "" || v == null) session.remove(k);
  else session.set(k, v);
}

function restore(node) {
  if (skip(node)) return;
  if (node.value !== "" && node.value != null) return;
  const v = session.get(storeKey(node));
  if (v != null && v !== "") node.value = v;
}

function restoreTree(root) {
  if (!root || !root.querySelectorAll) return;
  if (root.matches && root.matches(SEL)) restore(root);
  root.querySelectorAll(SEL).forEach(restore);
}

/** Drop a field's saved draft. A view calls it once the content was SUBMITTED: text the server
 *  already has must not come back as a draft. */
export function forgetField(node) {
  session.remove(storeKey(node));
}

/** Capture edits everywhere and restore drafts as views render into #view. Called once, at boot. */
export function installFormPersistence() {
  document.addEventListener("input", (e) => { if (e.target) save(e.target); }, true);
  document.addEventListener("change", (e) => { if (e.target) save(e.target); }, true);

  const mount = document.getElementById("view") || document.body;
  const obs = new MutationObserver((records) => {
    for (const r of records) {
      r.addedNodes.forEach((n) => { if (n.nodeType === 1) restoreTree(n); });
    }
  });
  obs.observe(mount, { childList: true, subtree: true });
  restoreTree(mount);
}
