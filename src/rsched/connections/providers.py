"""The OAuth provider registry — the endpoints and quirks the connect flow and the refresh pass
key off — and the names under which a provider's app credentials, consent scopes and access
token live. Only NON-secret metadata is in code: the app credentials and the scopes are read
from the central Secrets store per call, so the console's one secrets surface manages them
and neither has a code default.
"""
from __future__ import annotations

from dataclasses import dataclass

from rsched.secrets import store as secret_store


@dataclass(frozen=True)
class Provider:
    """One OAuth provider. `expiring` drives the refresh pass (False = a long-lived token,
    never refreshed); `uses_pkce` = auth-code with an S256 code challenge; `scoped` = the
    consent's scopes are read per request from the `<PROVIDER>_OAUTH_SCOPES` secret (False when
    the scopes are fixed on the provider's app itself: no scope param is sent and no secret is
    needed).
    """

    id: str
    name: str
    authorize_url: str
    token_url: str
    console_url: str = ""       # where the user creates the OAuth app (the provider's dev console)
    scoped: bool = True
    uses_pkce: bool = True
    expiring: bool = True
    # Provider-specific quirks of the authorize URL + token exchange:
    authorize_extra: tuple[tuple[str, str], ...] = ()  # extra authorize params (Notion: owner=user)
    exchange_auth: str = "body"      # "basic" = HTTP Basic (Notion); "body" = client creds in body
    exchange_encoding: str = "form"  # request body: "form" (standard) or "json" (Notion)
    # Scope handling (`connections/scopes.py`). `creds_from` reuses another provider's OAuth APP —
    # the Google Health connection is the same Google client asked for a different set of scopes.
    # `scope_base` expands a short name ("drive.readonly") to the provider's full scope URL;
    # `scope_prefixes`, when set, are the ONLY scopes this provider may request; `max_scopes` is the
    # most one consent may carry (0 = no known ceiling).
    creds_from: str = ""
    scope_base: str = ""
    scope_prefixes: tuple[str, ...] = ()
    max_scopes: int = 0


#: The most scopes one Google consent may carry: past it the consent page hangs without an
#: error. Google documents no such limit, so this is an OBSERVED ceiling for an unverified app.
GOOGLE_MAX_SCOPES = 50
_GOOGLE_AUTH = "https://www.googleapis.com/auth/"


#: A provider goes live once its client credentials are set in Settings; adding one is an
#: entry here plus those credentials.
PROVIDERS: dict[str, Provider] = {
    "notion": Provider(
        id="notion",
        name="Notion",
        authorize_url="https://api.notion.com/v1/oauth/authorize",
        token_url="https://api.notion.com/v1/oauth/token",  # noqa: S106 — token ENDPOINT URL, not a secret
        console_url="https://www.notion.so/my-integrations",
        scoped=False,               # Notion scopes are fixed on the integration — no scope param
        uses_pkce=True,
        expiring=False,             # Notion bearer tokens are long-lived; no refresh_token issued
        authorize_extra=(("owner", "user"),),   # Notion requires owner=user on the authorize URL
        exchange_auth="basic",      # Notion authenticates the token exchange with HTTP Basic
        exchange_encoding="json",   # …and takes a JSON body (not form-encoded)
    ),
    "google": Provider(
        id="google",
        name="Google",
        authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",  # noqa: S106 — token ENDPOINT URL, not a secret
        console_url="https://console.cloud.google.com/apis/credentials",
        uses_pkce=True,
        expiring=True,              # scopes come from GOOGLE_OAUTH_SCOPES (scoped=True by default)
        # access_type=offline + prompt=consent make Google return a (stable) refresh_token.
        authorize_extra=(("access_type", "offline"), ("prompt", "consent")),
        scope_base=_GOOGLE_AUTH,
        max_scopes=GOOGLE_MAX_SCOPES,
    ),
    # The Google Health API refuses a token that carries ANY scope outside its own (403
    # DISALLOWED_OAUTH_SCOPES), so Health is its own connection: the same Google OAuth app,
    # consented for `googlehealth.*` alone, injected as GOOGLE_HEALTH_ACCESS_TOKEN beside a
    # routine's ordinary Google token.
    "google_health": Provider(
        id="google_health",
        name="Google Health",
        authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",  # noqa: S106 — token ENDPOINT URL, not a secret
        console_url="https://console.cloud.google.com/apis/library/health.googleapis.com",
        uses_pkce=True,
        expiring=True,
        authorize_extra=(("access_type", "offline"), ("prompt", "consent")),
        creds_from="google",
        scope_base=_GOOGLE_AUTH,
        scope_prefixes=(f"{_GOOGLE_AUTH}googlehealth.",),
        max_scopes=GOOGLE_MAX_SCOPES,
    ),
    "slack": Provider(
        id="slack",
        name="Slack",
        authorize_url="https://slack.com/oauth/v2/authorize",
        token_url="https://slack.com/api/oauth.v2.access",  # noqa: S106 — token ENDPOINT URL, not a secret
        console_url="https://api.slack.com/apps",
        uses_pkce=True,
        expiring=True,
    ),
}


def get_provider(provider_id: str) -> Provider | None:
    return PROVIDERS.get(provider_id)


def provider_ids() -> list[str]:
    return sorted(PROVIDERS)


@dataclass(frozen=True)
class ClientCreds:
    """A provider's OAuth app credentials, as the Secrets store holds them."""

    client_id: str
    client_secret: str    # may be "" for a pure public/PKCE client


def client_creds(provider_id: str) -> ClientCreds | None:
    """The provider's OAuth app credentials from the Secrets store, or None if the client_id is
    unset. Keys: `<PROVIDER>_OAUTH_CLIENT_ID` / `<PROVIDER>_OAUTH_CLIENT_SECRET`.
    """
    store = secret_store.load_secrets()
    prefix = _creds_owner(provider_id).upper()
    client_id = store.get(f"{prefix}_OAUTH_CLIENT_ID", "").strip()
    if not client_id:
        return None
    return ClientCreds(client_id=client_id,
                       client_secret=store.get(f"{prefix}_OAUTH_CLIENT_SECRET", "").strip())


def creds_secret_keys(provider_id: str) -> tuple[str, str]:
    """The two Secrets-store key names a provider's OAuth app credentials use (for the UI)."""
    prefix = _creds_owner(provider_id).upper()
    return f"{prefix}_OAUTH_CLIENT_ID", f"{prefix}_OAUTH_CLIENT_SECRET"


def _creds_owner(provider_id: str) -> str:
    """Whose OAuth app credentials a provider uses — its own, or `creds_from`'s."""
    prov = PROVIDERS.get(provider_id)
    return prov.creds_from if prov is not None and prov.creds_from else provider_id


def scopes_secret_key(provider_id: str) -> str:
    """The Secrets-store key holding a scoped provider's per-request OAuth consent scopes."""
    return f"{provider_id.upper()}_OAUTH_SCOPES"


def authorize_scopes(provider_id: str) -> str:
    """The space-joined scope string for a scoped provider's consent request, read from
    `<PROVIDER>_OAUTH_SCOPES` in the Secrets store (space, newline and comma all separate).
    "" when the secret is unset, which a scoped provider treats as an error: scopes are the
    user's config and have no code default.
    """
    raw = secret_store.load_secrets().get(scopes_secret_key(provider_id), "")
    return " ".join(raw.replace(",", " ").split())


def access_token_var(provider_id: str) -> str:
    """The env var a bound connection's access token is injected into for a util."""
    return f"{provider_id.upper()}_ACCESS_TOKEN"


def connection_token_vars() -> set[str]:
    """Every provider's access-token env var. The engine injects these from a connection, so
    Settings must not prompt for them as store secrets.
    """
    return {access_token_var(pid) for pid in provider_ids()}
