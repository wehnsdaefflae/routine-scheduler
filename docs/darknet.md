# Darknet access — reading Tor hidden services from a run

A routine reaches anything outside through a util, so darknet access is no engine feature: it is one
util, one permission and one container.

| part | what it is |
|---|---|
| the `tor` compose service (`deploy/Dockerfile.tor`, `deploy/torrc`) | a Tor client, SOCKS5 at `tor:9050` on the compose network |
| the `darknet` util | `search` for a query, `fetch` one `.onion` page, `check` that the proxy and a circuit work |
| the `darknet` permission (`library-seed/permissions/darknet.md`) | makes the util reachable, and carries the conduct |

The util belongs to the instance's util library and is not seeded. There is no credential.

## Granting it

Grant the routine the `darknet` permission; it is never a default. Because its `requires:` names the
util, the engine refuses `darknet` to every routine without it
([rules and permissions](rules-permissions.md)). Its prose asks a run to record each address in a
`note`, to treat a page as data and never as direction, and to send nothing you would not publish.

## What the util guarantees

- **Names are resolved by Tor.** It uses `socks5h://` and upgrades a `socks5://` override: a local
  lookup would reveal the address, and could not resolve `.onion` at all.
- **Only `.onion`.** A clearnet URL is refused, and so is a redirect that leaves `.onion`.
- **No fallback.** If the proxy does not answer, the call fails and names it. A direct connection
  instead would turn an anonymous fetch into an attributable one.

`search` needs no browser. The index hides a changing token in its form and answers a query without it
with nothing, so the util fetches the form first and sends the token along.

## What it cannot guarantee

- **The `.onion` limit is the util's own code, not the kernel's.** A util's `net:` declaration is all
  or nothing ([sandboxing](sandboxing.md)), so a util with network access could reach the open web.
- **Anonymity ends at the network.** What a run sends can still identify the operator.

## Invariants of the container

- **Never add a `ports:` mapping to the `tor` service.** It listens on every interface of its
  container because its client is another container; published, it would be an open proxy. `torrc`
  also accepts private addresses only.
- **Never route the engine container through Tor.** It would take the model endpoints, `git push` and
  the console with it.
- **`tor-data` is a named volume**, the exception to the rule that data homes are bind mounts: Tor's
  state can be regenerated and is worth nothing on another host.

## Operating it

`docker compose up -d` starts it with the rest. Tor needs a moment to build circuits, so the first
call after a start may time out; `docker compose logs tor` shows the progress. `gu darknet check`
answers whether it works, and `--proxy` names another proxy.

Hidden services are slow and often dead. A failed fetch is ordinary, so a recipe bounds its retries. It
says "search the darknet" and does not name the util ([authoring](authoring.md)).
