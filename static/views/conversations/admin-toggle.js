// The Admin toggle, mounted by both conversation composers. It holds the admin token for THIS browser
// session and sends it with each request, so that reply runs with capability gating lifted; the server
// re-validates it every time and never stores it, and turning admin off forgets it. One module, because
// both composers must agree on the storage key (arming one arms the other) and on the header name,
// `ADMIN_HEADER` in rsched/permissions/admin.py.

import { promptDialog } from "/static/components/ui/dialog.js";
import { el, session, toast } from "/static/lib/util.js";

const ADMIN_KEY = "rsched_admin_token";

/** `{ node, headers }`: the button, `danger` while armed, and the request headers it adds. `title`,
 *  `prompt`, `onMsg` and `offMsg` word it for the composer it sits in. */
export function adminToggle({ title, prompt, onMsg, offMsg }) {
  let token = session.get(ADMIN_KEY) || "";
  const node = el("button", { class: "btn small ghost", title }, "admin");
  const paint = () => {
    node.classList.toggle("danger", Boolean(token));
    node.classList.toggle("armed", Boolean(token));
    node.classList.toggle("ghost", !token);
    node.textContent = token ? "admin: on" : "admin";
  };
  node.onclick = async () => {
    if (token) {
      token = ""; session.remove(ADMIN_KEY); paint();
      toast(offMsg); return;
    }
    const t = await promptDialog(prompt, { placeholder: "paste the admin token" });
    if (!t) return;
    token = t; session.set(ADMIN_KEY, t); paint();
    toast(onMsg);
  };
  paint();
  return { node, headers: () => (token ? { "x-admin-token": token } : {}) };
}
