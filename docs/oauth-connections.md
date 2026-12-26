# OAuth connections

A **connection** lets a routine act on an account at a third-party service. The operator connects the
account once in the web UI, by OAuth consent in a browser; the instance stores and refreshes the
token; a routine's utils receive a current access token at run time.

A connection is a **resource binding**, like a model role or a filesystem root, not a permission. The
`connections:` map in `routine.yaml` is the grant, `{provider: account}`, and no run writes it. The
token reaches a util only when two things hold: the routine binds the connection, **and** the util
declares the token's variable on its `secrets:` line ([sandboxing](sandboxing.md)).

## Providers

| provider | id | consent scopes | token variable |
|---|---|---|---|
| Notion | `notion` | fixed on the integration; the token does not expire | `NOTION_ACCESS_TOKEN` |
| Google | `google` | `GOOGLE_OAUTH_SCOPES` | `GOOGLE_ACCESS_TOKEN` |
| Google Health | `google_health` | `GOOGLE_HEALTH_OAUTH_SCOPES`, `googlehealth.*` only | `GOOGLE_HEALTH_ACCESS_TOKEN` |
| Slack | `slack` | `<PROVIDER>_OAUTH_SCOPES`, as for the others | `SLACK_ACCESS_TOKEN` |

The registry is `PROVIDERS` in `src/rsched/connections/providers.py`; it holds no secret. A
provider's app credentials are in the Secrets store as `<PROVIDER>_OAUTH_CLIENT_ID` and
`<PROVIDER>_OAUTH_CLIENT_SECRET`.

**Google Health is a connection of its own** because its API refuses a token that carries any other
scope. It uses Google's app credentials, so there is no second client to register. A routine that
needs both binds both.

GitHub is connected separately, for the `gh` CLI, by a device flow in Settings.

## Setting one up

1. **Create an OAuth app** at the provider. The card in Settings → Connections links to its console.
2. **Store its credentials** in Settings → Secrets, under the two names above.
3. **Set the public URL** in Settings → Connections (`public_url` in the server config): the
   console's external https base, without a path. The card then shows the callback to register at the
   provider, `<base>/oauth/callback`. See `deploy/DOCKER.md`, "HTTPS for the console".
4. **Choose the scopes**, for every provider but Notion, in the scope editor on the card.
5. **Connect**: enter an account label in lowercase, such as `personal`, click *connect* and consent
   in the new tab.
6. **Bind it**: on the routine's page, *Limits & reach* → *more* → *Connections*, pick the account and
   accept the change.

The redirect happens in the browser that consents, so only that browser must reach the base URL. It
must not resolve to a private address, though: Google refuses such a target before it shows a consent
screen. The console warns when it sees one and lets you continue, because acceptance is the
provider's decision and names may resolve differently elsewhere.

### Scopes

There is no default. Without the scopes secret a consent does not start, so a connection never
silently covers less than you meant.

The scope editor groups the list by API, expands a short name such as `drive.readonly`, and compares
each connected account's GRANTED scopes with the list. It refuses more than 50 scopes for Google,
whose consent page fails beyond that.

- **Saving the list changes no token.** Use *save & reconnect*, or the row's *reconnect*.
- **Reconnect; do not disconnect first.** The working token stays in place until the new consent has
  succeeded.
- **A Google scope works only when its API is enabled** in the Google Cloud project. The editor links
  to that page.

## A run that lacks a binding

A failing util that declares a connection's token, in a routine that binds none it could use, is
answered with the request to make: `ask_user` with `request: "connection:<provider>"`
([rules and permissions](rules-permissions.md)). Allowing it forever binds the provider's connected
account in `routine.yaml`; allowing it now gives that account's token to this run only. With no
connected account, or several, the request is corrected instead, because choosing the account is the
operator's decision.

## How it works

OAuth has two halves in two processes, because a run is headless and jailed:

- **Consent and refresh** belong to the daemon and web process, the only writer of the store.
- **Use** belongs to the run, which only reads a current access token from disk.

| part | what it does |
|---|---|
| `src/rsched/connections/store.py` | the store: `connections.json` beside `config.yaml`, mode 0600, keyed `<provider>:<account>` |
| `src/rsched/connections/scopes.py` | reads and judges a scope list |
| `src/rsched/connections/redirecturi.py` | the private-address warning |
| `src/rsched/web/connections/` | the card, the consent flow and its pending consents |
| `src/rsched/daemon/oauth_refresh.py` | keeps expiring tokens valid |

**Refresh.** A pass starts with every scheduler tick and runs beside it, so a slow provider delays no
fire. It renews a token within five minutes of its expiry. When the provider REFUSES (HTTP 400, 401 or
403), the connection is flagged `needs_reauth`: it is withheld from runs, and Settings → Connections
shows "needs re-auth" until you reconnect. Any other failure is retried at the next tick, since an
outage says nothing about the grant. No message is sent for either.

An error inside the pass affects only its own connection, and files one `scheduler_tick_error` naming
it until that connection refreshes again.

## Security

- `/oauth/callback` takes no bearer token, because a redirect cannot carry one. A random `state`,
  valid once and for ten minutes, ties the callback to the consent that was started, and PKCE protects
  the exchange.
- Token values are never returned by an API and never enter a prompt or a transcript. Refresh tokens
  stay in the daemon and web process; only an access token reaches a util.

## Limits

- **One account per provider in a run**, since the variable's name is fixed by the provider.
- Every connection belongs to the instance's one operator.
