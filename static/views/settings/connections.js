// Settings → Connections: the external accounts routines act for, through each provider's OAuth
// consent. A connect button stays disabled until the provider's app credentials are in Secrets and
// the instance has a public URL to be redirected back to. No token ever reaches this page.

import { api } from "/static/data/api.js";
import { pollUntil } from "/static/lib/poll.js";
import { confirmDialog } from "/static/components/ui/dialog.js";
import { copyButton } from "/static/components/ui/copy-button.js";
import { deleteButton, panelSection, partHead, rowTable }
  from "/static/views/settings/panel.js";
import { scopeEditor } from "/static/views/settings/scope-editor.js";
import { act, el, toast, toastError } from "/static/lib/util.js";

const CONSENT_POLL_MS = 2000, CONSENT_FOR_MS = 600_000;

export function renderConnections(view) {
  return panelSection(view, "/api/settings/oauth", ["60%", "85%"], (box, d, reload) => {
    // Consent for one account, a new one or a connected one: the callback replaces its token only
    // once the new consent SUCCEEDED, so reconnecting never leaves an account with none.
    const connect = (providerId, account) => requestConsent(box, providerId, account, reload);
    box.replaceChildren(
      el("div", { class: "muted small", style: "margin-bottom:6px" },
        "Connect external accounts (e.g. Notion) via OAuth so routines can act on your behalf. Bind a ",
        "connection on a routine's page; its access token is injected only into utils that declare it."),
      ...publicUrlPart(d.public_url || "", reload),
      partHead("Providers"),
      ...d.providers.flatMap((p) => providerRows(p, d, { connect, reload })),
      ...(d.public_url_set ? [] : [el("div", { class: "muted small mt" },
        "set the redirect URL above to enable connecting")]),
      partHead("Connected accounts"),
      d.connections.length ? rowTable(d.connections.map((c) => accountRow(c, d, { connect, reload })))
        : el("div", { class: "muted small", "data-conn-empty": "" }, "none yet"));
  });
}

/** Open the provider's consent page in a new tab and wait here until its callback has landed. */
async function requestConsent(box, providerId, account, reload) {
  if (!account) { toast("enter an account label first"); return; }
  let flow;
  try {
    flow = await api(`/api/settings/oauth/${providerId}/authorize-start`,
      { method: "POST", body: { account } });
  } catch (err) { toastError(err, 6000); return; }
  // The server expects the provider to refuse this redirect target, whose own page would not say
  // why. That is an inference about another party's policy, so the operator may overrule it.
  if (flow.caveat && !(await confirmDialog(`${flow.caveat} Try the authorization anyway?`,
    { confirmLabel: "authorize anyway", danger: false }))) return;
  window.open(flow.authorize_url, "_blank", "noopener");
  toast("authorize in the new tab, then return here");
  awaitConsent(box, providerId, flow.flow_id, reload);
}

async function awaitConsent(box, providerId, flowId, reload) {
  let answer;
  try {
    const ended = await pollUntil(box, async () => {
      answer = await api(`/api/settings/oauth/flow/${flowId}`);
      return answer.status === "connected" || answer.status === "error";
    }, { everyMs: CONSENT_POLL_MS, forMs: CONSENT_FOR_MS });
    if (ended !== "done") return;
  } catch { return; }   // the flow is no longer known: there is nothing to report on
  if (answer.status === "error") {
    toast(`✗ ${answer.error || "authorization failed"}`, 6000, { error: true });
    return;
  }
  toast(`${providerId} connected`);
  reload();
}

/** The base URL providers redirect back to, and the callback derived from it. An unset one is
 *  pre-filled with this browser's own address when that is https. */
function publicUrlPart(publicUrl, reload) {
  const guess = !publicUrl && location.origin.startsWith("https://") ? location.origin : "";
  const input = el("input", { type: "text", placeholder: "https://rsched.example.org",
    style: "flex:1", value: publicUrl || guess });
  const btn = el("button", { class: "btn small" }, "save");
  btn.onclick = () => act(btn, async () => {
    await api("/api/settings/oauth/public-url", { method: "PUT", body: { public_url: input.value.trim() } });
    toast("public URL saved");
    await reload();
  });
  const callback = `${publicUrl.replace(/\/+$/, "")}/oauth/callback`;
  return [
    partHead("Public URL"),
    el("div", { class: "muted small" },
      "Your instance's external https BASE url (e.g. https://rsched.example.org) — the base, ",
      "not a path. Providers redirect back to ", el("code", {}, "<this>/oauth/callback"), "."),
    el("div", { class: "row mt", "data-conn-url": "" }, input, btn),
    ...(guess ? [el("div", { class: "muted small mt" }, "Pre-filled from this browser's address (",
      el("code", {}, guess), ") — click save to use it.")] : []),
    el("div", { class: "small mt" }, publicUrl ? [
      el("span", { class: "muted" }, "Register this exact callback in each provider's OAuth app: "),
      el("code", { "data-conn-callback": "", style: "user-select:all" }, callback),
      copyButton(callback, "callback URL copied")] : null),
  ];
}

/** One provider: connect a new account, and its consent scopes where it has any. */
function providerRows(p, d, { connect, reload }) {
  const account = el("input", { type: "text", placeholder: "account label", style: "width:150px" });
  const btn = el("button", { class: "btn small primary" }, "connect");
  btn.disabled = !(p.configured && d.public_url_set);
  btn.onclick = () => act(btn, () => connect(p.id, account.value.trim()));
  const row = el("div", { class: "row", style: "margin:4px 0", "data-provider": p.id },
    el("span", { style: "width:82px;font-weight:600" }, p.name),
    p.console_url ? el("a", { href: p.console_url, target: "_blank", rel: "noopener", class: "small",
      "data-provider-link": p.id, title: `create the ${p.name} OAuth app` }, "create app ↗") : null,
    p.configured ? el("span", { class: "small", style: "color:var(--ok)" }, "✓ app configured")
      : el("span", { class: "small", style: "color:var(--warn)" }, `set ${p.client_id_key} + secret in Secrets`),
    account, btn);
  if (!p.scoped) return [row];
  return [row, el("details", { "data-scopes-of": p.id },
    el("summary", { class: "small muted", style: "margin-left:82px;cursor:pointer" },
      `scopes (${(p.requested || []).length}${p.max_scopes ? ` / ${p.max_scopes}` : ""})`),
    scopeEditor(p, d.connections.filter((c) => c.provider === p.id), { reload, reconnect: connect }))];
}

function accountRow(c, d, { connect, reload }) {
  const provider = d.providers.find((p) => p.id === c.provider);
  const btn = el("button", { class: c.needs_reauth ? "btn small primary" : "btn small",
    "data-conn-reconnect": "" }, "reconnect");
  btn.disabled = !(provider?.configured && d.public_url_set);
  btn.title = btn.disabled ? "set the redirect URL and the provider's app credentials first"
    : "re-consent this account — the current token stays until the new one arrives";
  btn.onclick = () => act(btn, () => connect(c.provider, c.account));
  return el("tr", { "data-conn": `${c.provider}:${c.account}` },
    el("td", {}, `${c.provider}:${c.account}`),
    el("td", { class: "muted small" }, c.label || ""),
    el("td", { class: "small", style: `color:${c.needs_reauth ? "var(--warn)" : "var(--ok)"}` },
      c.needs_reauth ? "needs re-auth — reconnect" : "ok"),
    el("td", {}, btn, " ", deleteButton({ label: "disconnect", confirmLabel: "disconnect",
      ask: `Disconnect ${c.provider}:${c.account}?`, reload,
      path: `/api/settings/oauth/${c.provider}/${encodeURIComponent(c.account)}` })));
}
