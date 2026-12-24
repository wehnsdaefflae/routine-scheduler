"""Connections: the external service accounts the operator links by OAuth. `providers` is the
registry and where each provider's app credentials are read, `scopes` the consent scope list,
`redirecturi` the check of a redirect target a provider would refuse, `exchange` the
token-endpoint POST, `store` the daemon-owned `connections.json`, and `github` the device-flow
connect for the `gh` CLI. Consent and refresh happen in the daemon and web process; a run only
ever reads a token, and a routine reaches one by its `connections:` binding, which is the
grant.
"""
