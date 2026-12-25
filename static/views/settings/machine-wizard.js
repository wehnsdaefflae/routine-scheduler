// Settings → Machines, the set-up dialog, one short step at a time:
//   machine  the host and the name routines bind; "next" scans and pins its host key
//   account  a new restricted user or an existing account; "next" saves the machine
//   key      the server generates the login key into Secrets, and installs it over one password
//            login — or the operator pastes one line on the box
//   done     the connection a run makes, tested
// A row's "set up access" opens it at the key step. The password is sent once and leaves its field
// with that request, whatever the answer.

import { api } from "/static/data/api.js";
import { newestRead } from "/static/lib/latest.js";
import { pollUntil } from "/static/lib/poll.js";
import { openModal } from "/static/components/ui/dialog.js";
import { savedToast, showOutcome, takeSecret } from "/static/views/settings/panel.js";
import { act, el } from "/static/lib/util.js";

const POLL_MS = 5000, POLL_FOR_MS = 180_000;   // after a copy: re-test until the key lands

const input = (placeholder, value = "") =>
  el("input", { type: "text", placeholder, value, style: "width:100%" });
/** A machine name out of a host name: its first label, in the characters a name may hold. */
const nameFrom = (host) =>
  host.toLowerCase().split(".")[0].replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "");

/** Open the dialog, for a new machine or on a catalog row (`machine`), whose key step it then
 *  starts at. `taken` are the names in the catalog: saving a new machine under one would replace
 *  it. `onChanged` runs once the dialog has closed, if it changed the catalog — and again for a
 *  save that was still out when it closed. */
export function openMachineWizard({ machine = null, taken = [], onChanged }) {
  const st = { name: machine?.name || "", host: machine?.host || "", port: machine?.port || 22,
    user: machine?.user || "agent", mode: machine ? "account" : "agent", admin: "", hostKey: "",
    keyNote: "", changed: false, closed: false };
  const url = (action = "") => `/api/settings/machines/${encodeURIComponent(st.name)}${action}`;
  const STEPS = {
    host: { title: "Machine", draw: hostStep },
    account: { title: "Login account", draw: accountStep, back: "host" },
    install: { title: "Install the key", draw: keyStep, back: machine ? null : "account" },
    done: { title: "Done", draw: doneStep },
  };
  // Which face of the dialog is up: what an earlier one was still waiting for changes nothing.
  const faces = newestRead();

  const heading = el("strong", {}, machine ? `Set up access to ${machine.name}` : "Set up a machine");
  const progress = el("div", { class: "muted small" });
  const body = el("div", { class: "mt" });
  const msg = el("div", { class: "small mt", style: "min-height:1.4em", "data-wiz-out": "" });
  const back = el("button", { class: "btn" }, "back");
  const next = el("button", { class: "btn primary", "data-wiz-next": "" }, "next");
  const panel = el("div", { class: "panel", style: "width:520px", "data-mach-wizard": machine?.name || "" },
    el("div", { class: "row", style: "justify-content:space-between" }, heading,
      el("button", { class: "btn small", title: "close", onclick: finish }, "✕")),
    progress, body, msg,
    el("div", { class: "row mt", style: "justify-content:space-between" }, back, next));
  const close = openModal(panel, { label: heading, onCancel: finish });

  function finish() {
    faces.dispose();
    close();
    st.closed = true;
    if (st.changed) onChanged();
  }
  function changed() {
    st.changed = true;
    if (st.closed) onChanged();
  }
  const say = (ok, text) => showOutcome(msg, ok, text);
  const fill = (...nodes) => body.replaceChildren(...nodes.filter(Boolean));

  function show(name, note = "") {
    const { title, draw, back: before } = STEPS[name];
    progress.textContent = `Step ${Object.keys(STEPS).indexOf(name) + 1} of 4 · ${title}`;
    body.setAttribute("data-wiz-step", name);
    say(note ? true : null, note);
    back.style.visibility = before ? "" : "hidden";
    back.onclick = () => show(before);
    draw(faces.begin());
  }

  /** What "next" does on this face: `run` as a button's action, or nothing yet (no `run`). A
   *  refused request is a toast, and must not leave the line saying it is still under way. */
  function onNext(isUp, label, run = null) {
    next.style.display = run ? "" : "none";
    next.textContent = label;
    next.onclick = run ? () => act(next, async () => {
      try { await run(); }
      catch (err) { if (isUp()) say(null, ""); throw err; }
    }) : null;
  }

  function hostStep(isUp) {
    const hostIn = input("host name or IP, e.g. 192.168.0.50", st.host);
    const nameIn = input("name", st.name);
    const portIn = el("input", { type: "number", value: String(st.port), style: "width:90px" });
    let named = Boolean(st.name);              // the name follows the host until it is typed
    hostIn.oninput = () => { if (!named) nameIn.value = nameFrom(hostIn.value); };
    nameIn.oninput = () => { named = true; };
    fill(
      el("label", { class: "field" }, el("span", {}, "Which machine?"), hostIn),
      el("div", { class: "row", style: "gap:8px" },
        el("label", { class: "field", style: "flex:1" }, el("span", {}, "Name routines use"), nameIn),
        el("label", { class: "field" }, el("span", {}, "SSH port"), portIn)));
    hostIn.focus();
    onNext(isUp, "next", async () => {
      Object.assign(st, { host: hostIn.value.trim(), name: nameIn.value.trim(),
        port: parseInt(portIn.value, 10) || 22 });
      if (!st.host || !st.name) { say(false, "enter the machine and a name"); return; }
      if (taken.includes(st.name)) {
        say(false, `there is already a machine called ${st.name} — choose another name, or use “set up access” on its row`);
        return;
      }
      say(null, `looking for ${st.host}…`);
      const r = await api("/api/settings/machines/scan", { method: "POST", body: { host: st.host, port: st.port } });
      if (!isUp()) return;
      if (!r.ok) { say(false, `✗ ${r.error}`); return; }
      st.hostKey = r.host_key;
      show("account", `✓ found ${st.host} — its identity is pinned`);
    });
  }

  function accountStep(isUp) {
    const userIn = input("account name", st.mode === "agent" ? st.user : "");
    const warn = el("div", { class: "small mt", style: "color:var(--warn)" },
      "Routines will act with this account's full rights. An admin account (sudo or docker) can ",
      "change anything on the box — including the scheduler, if it runs there.");
    const sync = () => { warn.style.display = st.mode === "account" ? "" : "none"; };
    const choice = (mode, title, detail) => el("label",
      { class: "row mt", style: "gap:8px;align-items:flex-start" },
      el("input", { type: "radio", name: "wiz-mode", "data-wiz-mode": mode, checked: st.mode === mode,
        onchange: () => {
          st.mode = mode;
          userIn.value = mode === "agent" ? "agent" : "";
          sync();
          userIn.focus();
        } }),
      el("span", {}, el("strong", {}, title), el("div", { class: "muted small" }, detail)));
    fill(el("div", {}, "Which account should the scheduler log in as?"),
      choice("agent", "A new restricted user (recommended)", "No sudo, key-only, its own home. Created for you."),
      choice("account", "An account that already exists", "e.g. your own user."),
      el("label", { class: "field mt" }, el("span", {}, "Account name"), userIn), warn);
    sync();
    onNext(isUp, "next", async () => {
      st.user = userIn.value.trim();
      if (!st.user) { say(false, "enter the account name"); return; }
      const r = await api(url(), { method: "PUT", body: { name: st.name, host: st.host, port: st.port,
        user: st.user, host_key: st.hostKey, workdir: `/home/${st.user}` } });
      changed();
      if (r.problems?.length) savedToast(r, `machine ${st.name} saved`);
      if (isUp()) show("install");
    });
  }

  async function keyStep(isUp) {
    fill(el("div", { class: "muted small" }, "creating the login key…"));
    onNext(isUp, "");
    let key;
    try { key = await api(url("/key"), { method: "POST" }); }
    catch (err) { if (isUp()) say(false, `✗ ${err.message}`); return; }
    changed();
    st.keyNote = key.generated ? `A login key was created and saved as the secret ${key.key_var}.`
      : `Using the login key saved as ${key.key_var}.`;
    if (isUp()) passwordFace();
  }

  /** The key step's first face: one password login, and the server does the rest. */
  function passwordFace() {
    const isUp = faces.begin();
    const agent = st.mode === "agent";
    const adminIn = input("admin account, e.g. mark", st.admin);
    const passwordIn = el("input", { type: "password", placeholder: "password", autocomplete: "new-password", style: "width:100%" });
    fill(el("div", { class: "muted small" }, st.keyNote),
      el("div", { class: "mt" }, agent
        ? `To create ${st.user} on ${st.host}, log in once as an admin who can sudo:`
        : `Log in once as ${st.user} on ${st.host}:`),
      agent ? el("label", { class: "field mt" }, el("span", {}, "Admin account"), adminIn) : null,
      el("label", { class: agent ? "field" : "field mt" }, el("span", {}, "Password"), passwordIn),
      el("div", { class: "muted small" }, "Used for this one login, then forgotten."),
      el("div", { class: "mt small" }, faceLink("I'd rather paste a command on the machine",
        pasteFace, { "data-wiz-paste": "" })),
      machine ? modeToggle(passwordFace) : null);
    (agent ? adminIn : passwordIn).focus();
    onNext(isUp, "install key", async () => {
      st.admin = adminIn.value.trim();
      if (agent && !st.admin) { say(false, "enter the admin account"); return; }
      if (!passwordIn.value) { say(false, "enter the password"); return; }
      say(null, "logging in and installing…");
      const r = await api(url("/install"), { method: "POST", body: { mode: st.mode,
        password: takeSecret(passwordIn), login_user: st.admin, coowner: agent ? st.admin : "" } });
      if (!isUp()) return;
      if (!r.ok) { say(false, `✗ ${r.error}`); return; }
      say(null, "installed — testing the connection…");
      const tested = await testConnection();
      if (!isUp()) return;
      if (tested.ok) show("done");
      else sayUnreachable(tested);
    });
  }

  /** Its second face: one line to paste on the box, tested until the key has landed. */
  async function pasteFace() {
    const isUp = faces.begin();
    const commandBox = el("textarea", { class: "code", rows: "3", readonly: true, style: "width:100%;min-height:0", "data-wiz-command": "" });
    const runAs = el("div", { class: "mt" });
    let watching = false;
    fill(el("div", { class: "muted small" }, st.keyNote), runAs, commandBox,
      el("div", { class: "muted small" }, "One long line — “copy command” takes all of it."),
      el("div", { class: "mt small" }, faceLink("use a password instead", passwordFace)),
      machine ? modeToggle(pasteFace) : null);
    onNext(isUp, "copy command", async () => {
      let copied = "copied — paste it";
      try { await navigator.clipboard.writeText(commandBox.value); }
      catch { commandBox.select(); copied = "clipboard blocked — press Ctrl-C to copy the line, then paste it"; }
      say(null, `${copied} on the machine; this window notices when it is done…`);
      if (watching) return;
      watching = true;
      watchForKey(isUp).finally(() => { watching = false; });
    });
    try {
      const c = await api(url(`/install-command?mode=${encodeURIComponent(st.mode)}`));
      commandBox.value = c.command;
      runAs.textContent = `Open a terminal on ${c.host}, ${c.run_as}, and paste this:`;
    } catch (err) { if (isUp()) say(false, `✗ ${err.message}`); }
  }

  /** A link to another face of the same step. */
  function faceLink(text, open, attrs = {}) {
    return el("a", { href: "#", ...attrs,
      onclick: (e) => { e.preventDefault(); say(null, ""); open(); } }, text);
  }

  /** A catalog row does not say whether its account exists on the box yet: one line to switch. */
  function modeToggle(redraw) {
    const exists = st.mode === "account";
    const link = el("a", { href: "#", "data-wiz-mode-toggle": "", onclick: (e) => {
      e.preventDefault();
      st.mode = exists ? "agent" : "account";
      redraw();
    } }, exists ? `${st.user} doesn't exist yet? create it as a restricted user`
      : `${st.user} already exists? add the key to it instead`);
    return el("div", { class: "small mt" }, link);
  }

  /** The very connection a run makes; a request that fails is a connection that does not work. */
  const testConnection = () => api(url("/test"), { method: "POST" })
    .catch((err) => ({ ok: false, error: err.message }));
  const sayUnreachable = (r) => say(false, `✗ not reachable with the key yet: ${r.error}`);

  async function watchForKey(isUp) {
    let last;
    const ended = await pollUntil(panel, async () => {
      if (!isUp()) return true;
      last = await testConnection();
      return last.ok || !isUp();
    }, { everyMs: POLL_MS, forMs: POLL_FOR_MS, immediate: true });
    if (ended === "gone" || !isUp()) return;
    if (ended === "done") show("done");
    else sayUnreachable(last);
  }

  function doneStep(isUp) {
    fill(
      el("div", { style: "color:var(--ok)" }, `✓ Connected as ${st.user}@${st.host}`),
      el("div", { class: "mt" }, `To let a routine use ${st.name}: open the routine → `,
        "Limits & reach → more → Machines, tick it and accept."));
    // an existing row changed too: the test asked the box who its login is
    changed();
    onNext(isUp, "done", finish);
    next.focus();
  }

  show(machine ? "install" : "host");
}
