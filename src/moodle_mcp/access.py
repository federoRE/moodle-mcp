"""Cloudflare Access JWT verification for the HTTP transport.

Behind Cloudflare Access (including Managed OAuth for MCP clients), every
request that passed the Access policy reaches the origin with a signed
``Cf-Access-Jwt-Assertion`` header. Verifying it at the origin makes the edge
policy binding: a request that reaches the server some other way (another
tunnel route, the LAN, a misconfigured hostname) has no valid assertion and is
rejected. Checks follow Cloudflare's "Validate JWTs" guide: RS256 signature
against the team's published keys (rotated, fetched and cached), ``iss`` equal
to the team domain, ``aud`` containing the application's AUD tag, ``exp`` and
``nbf``.

Environment:

``MOODLE_MCP_CF_ACCESS_TEAM_DOMAIN``
    e.g. ``myteam.cloudflareaccess.com`` (``https://`` optional).
``MOODLE_MCP_CF_ACCESS_AUD``
    Application Audience (AUD) tag; comma-separated to accept several.
``MOODLE_MCP_CF_ACCESS_ALLOWED_EMAILS``
    Optional, comma-separated. When set, the token's ``email`` claim must be
    one of these (defence in depth on top of the Access policy).
``MOODLE_MCP_CF_ACCESS_DISABLED``
    ``true`` turns verification off, e.g. for local tests with MCP Inspector or
    to rely on the tunnel alone. Then anyone who can reach the server's port
    (LAN, other containers) can use it with the Moodle token: the server logs a
    warning at startup.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from urllib.parse import urlsplit

import anyio.to_thread
import jwt

from .utils import getenv

logger = logging.getLogger("moodle-mcp")

HEADER = b"cf-access-jwt-assertion"
LEEWAY_SECONDS = 60
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"", "0", "false", "no", "off"}


@dataclass(frozen=True)
class AccessConfig:
    team_domain: str  # https://<team>.cloudflareaccess.com
    audiences: tuple[str, ...]
    allowed_emails: frozenset[str] = frozenset()

    @property
    def certs_url(self) -> str:
        return self.team_domain + "/cdn-cgi/access/certs"


def _split(value: str | None) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def _normalize_team_domain(raw: str) -> str:
    value = raw.strip().rstrip("/")
    if "://" not in value:
        value = "https://" + value
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or parts.path or parts.query:
        raise ValueError(
            f"Invalid MOODLE_MCP_CF_ACCESS_TEAM_DOMAIN {raw!r}; "
            "expected e.g. myteam.cloudflareaccess.com")
    return f"https://{parts.netloc.lower()}"


def resolve_access_config() -> AccessConfig | None:
    """Read the Access settings. None means verification is explicitly disabled."""
    disabled = (getenv("MOODLE_MCP_CF_ACCESS_DISABLED") or "").strip().lower()
    if disabled not in _TRUE | _FALSE:
        raise ValueError(f"Invalid MOODLE_MCP_CF_ACCESS_DISABLED {disabled!r}; expected true or false")
    if disabled in _TRUE:
        return None
    team = getenv("MOODLE_MCP_CF_ACCESS_TEAM_DOMAIN") or ""
    audiences = _split(getenv("MOODLE_MCP_CF_ACCESS_AUD"))
    if not team.strip() or not audiences:
        raise ValueError(
            "The HTTP transport requires Cloudflare Access: set MOODLE_MCP_CF_ACCESS_TEAM_DOMAIN "
            "and MOODLE_MCP_CF_ACCESS_AUD, or explicitly set MOODLE_MCP_CF_ACCESS_DISABLED=true")
    emails = frozenset(e.lower() for e in _split(getenv("MOODLE_MCP_CF_ACCESS_ALLOWED_EMAILS")))
    return AccessConfig(_normalize_team_domain(team), tuple(audiences), emails)


class AccessDenied(Exception):
    """The assertion is valid but its identity is not allowed."""


class AccessVerifier:
    def __init__(self, config: AccessConfig, jwks_client=None):
        self.config = config
        self._jwks = jwks_client or jwt.PyJWKClient(
            config.certs_url, cache_keys=True, lifespan=3600, timeout=10)

    def verify(self, token: str) -> dict:
        """Return the claims of a valid assertion; raise jwt.PyJWTError otherwise."""
        key = self._jwks.get_signing_key_from_jwt(token).key
        claims = jwt.decode(
            token, key, algorithms=["RS256"], audience=list(self.config.audiences),
            issuer=self.config.team_domain, leeway=LEEWAY_SECONDS,
            options={"require": ["exp", "iss", "aud"]})
        if self.config.allowed_emails:
            email = str(claims.get("email", "")).lower()
            if email not in self.config.allowed_emails:
                raise AccessDenied("identity not allowed")
        return claims


async def _send_json(send, status: int, body: dict) -> None:
    payload = json.dumps(body).encode()
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]})
    await send({"type": "http.response.body", "body": payload})


class AccessJwtGate:
    """ASGI wrapper: every HTTP request needs a valid Cloudflare Access assertion."""

    def __init__(self, app, verifier: AccessVerifier, open_paths: frozenset[str] = frozenset()):
        self._app = app
        self._verifier = verifier
        self._open_paths = open_paths

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path") in self._open_paths:
            await self._app(scope, receive, send)
            return
        token = next((value.decode("latin-1") for name, value in scope.get("headers") or ()
                      if name.lower() == HEADER), "").strip()
        if not token:
            logger.warning("Rejected %s %s: missing Cf-Access-Jwt-Assertion",
                           scope.get("method"), scope.get("path"))
            await _send_json(send, 401, {"error": "unauthorized",
                                         "detail": "Cloudflare Access assertion required"})
            return
        try:
            claims = await anyio.to_thread.run_sync(self._verifier.verify, token)
        except AccessDenied:
            logger.warning("Rejected %s %s: identity not in MOODLE_MCP_CF_ACCESS_ALLOWED_EMAILS",
                           scope.get("method"), scope.get("path"))
            await _send_json(send, 403, {"error": "forbidden"})
            return
        except jwt.PyJWKClientConnectionError:
            logger.error("Cannot fetch Cloudflare Access keys from %s", self._verifier.config.certs_url)
            await _send_json(send, 503, {"error": "cannot verify access token"})
            return
        except jwt.PyJWTError as exc:
            # The class name says why (expired, wrong audience, bad signature...)
            # without logging the token itself.
            logger.warning("Rejected %s %s: invalid Cf-Access-Jwt-Assertion (%s)",
                           scope.get("method"), scope.get("path"), type(exc).__name__)
            await _send_json(send, 401, {"error": "unauthorized",
                                         "detail": "Invalid Cloudflare Access assertion"})
            return
        scope.setdefault("state", {})["cf_access_claims"] = claims
        await self._app(scope, receive, send)
