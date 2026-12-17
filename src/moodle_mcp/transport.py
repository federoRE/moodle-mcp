"""Transport selection: stdio (default) or Streamable HTTP on ``/mcp``.

Environment variables (read once at startup):

``MOODLE_MCP_TRANSPORT``
    ``stdio`` (default) or ``streamable-http`` (alias ``http``).
``MOODLE_MCP_HOST`` / ``MOODLE_MCP_PORT``
    Bind address for HTTP, default ``127.0.0.1:8000``. Use ``0.0.0.0`` only in
    a container or behind an authenticating proxy.
``MOODLE_MCP_ALLOWED_HOSTS``
    Comma-separated ``Host`` header values accepted on ``/mcp`` (DNS rebinding
    protection), e.g. ``moodle.example.com``. ``name:*`` accepts any port.
    Optional on loopback (defaults to localhost names), required otherwise.
``MOODLE_MCP_ALLOWED_ORIGINS``
    Comma-separated ``Origin`` values accepted on ``/mcp``. Defaults to
    ``https://<host>`` for each allowed host. Requests without ``Origin``
    (server-side clients such as claude.ai connectors) are not affected.
Cloudflare Access verification is configured in ``access.py``
(``MOODLE_MCP_CF_ACCESS_*``) and is on by default.

``MOODLE_MCP_STATELESS_HTTP``
    ``true`` (default) serves each request without an ``Mcp-Session-Id``. No
    tool keeps session state, and stateless mode avoids "Session not found"
    errors after the SDK reaps idle sessions.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field

from mcp.server.transport_security import TransportSecuritySettings

from . import access
from .utils import getenv

STDIO = "stdio"
HTTP = "streamable-http"
_TRANSPORT_ALIASES = {"stdio": STDIO, "streamable-http": HTTP, "http": HTTP}
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}
MCP_PATH = "/mcp"
HEALTH_PATH = "/healthz"
_LOOPBACK_HOSTS = ["127.0.0.1:*", "localhost:*", "[::1]:*", "127.0.0.1", "localhost", "[::1]"]


@dataclass(frozen=True)
class HttpConfig:
    host: str = "127.0.0.1"
    port: int = 8000
    stateless: bool = True
    allowed_hosts: list[str] = field(default_factory=list)
    allowed_origins: list[str] = field(default_factory=list)
    # None only when verification is explicitly disabled (MOODLE_MCP_CF_ACCESS_DISABLED).
    cf_access: access.AccessConfig | None = None

    def transport_security(self) -> TransportSecuritySettings:
        return TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=list(self.allowed_hosts),
            allowed_origins=list(self.allowed_origins),
        )


def _split(value: str | None) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def _bool(name: str, default: bool) -> bool:
    raw = (getenv(name) or "").strip().lower()
    if not raw:
        return default
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    raise ValueError(f"Invalid {name} {raw!r}; expected true or false")


def is_loopback(host: str) -> bool:
    host = host.strip().strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _default_origin(allowed_host: str) -> str:
    """``https://<host>`` for public names, ``http://<host>`` for loopback ones."""
    name = allowed_host.split("]")[0] + "]" if allowed_host.startswith("[") \
        else allowed_host.split(":", 1)[0]
    return ("http://" if is_loopback(name) else "https://") + allowed_host


def resolve_transport() -> str:
    raw = (getenv("MOODLE_MCP_TRANSPORT") or STDIO).strip().lower()
    if raw not in _TRANSPORT_ALIASES:
        raise ValueError(
            f"Invalid MOODLE_MCP_TRANSPORT {raw!r}; expected stdio or streamable-http"
        )
    return _TRANSPORT_ALIASES[raw]


def resolve_http_config() -> HttpConfig:
    """Read and validate the HTTP settings. Raises ValueError on bad input."""
    host = (getenv("MOODLE_MCP_HOST") or "127.0.0.1").strip()
    raw_port = (getenv("MOODLE_MCP_PORT") or "8000").strip()
    try:
        port = int(raw_port)
    except ValueError:
        raise ValueError(f"Invalid MOODLE_MCP_PORT {raw_port!r}") from None
    if not 1 <= port <= 65535:
        raise ValueError(f"Invalid MOODLE_MCP_PORT {port}; expected 1-65535")

    allowed_hosts = _split(getenv("MOODLE_MCP_ALLOWED_HOSTS"))
    if not allowed_hosts:
        if not is_loopback(host):
            raise ValueError(
                f"MOODLE_MCP_HOST={host} is reachable from other machines: set "
                "MOODLE_MCP_ALLOWED_HOSTS to the public hostname (e.g. moodle.example.com)"
            )
        allowed_hosts = list(_LOOPBACK_HOSTS)
    for value in allowed_hosts:
        if "/" in value or value == "*":
            raise ValueError(
                f"Invalid MOODLE_MCP_ALLOWED_HOSTS entry {value!r}; use host or host:port"
            )

    allowed_origins = _split(getenv("MOODLE_MCP_ALLOWED_ORIGINS"))
    if not allowed_origins:
        allowed_origins = [_default_origin(h) for h in allowed_hosts]

    return HttpConfig(
        host=host,
        port=port,
        stateless=_bool("MOODLE_MCP_STATELESS_HTTP", True),
        allowed_hosts=allowed_hosts,
        allowed_origins=allowed_origins,
        cf_access=access.resolve_access_config(),
    )


def build_http_app(server, config: HttpConfig, verifier: access.AccessVerifier | None = None):
    """Return the ASGI app serving ``server`` on ``/mcp``.

    Layers, outermost first: Cloudflare Access JWT check (unless disabled), then
    the SDK's Host/Origin check (DNS rebinding protection), then MCP itself.
    ``/healthz`` skips the JWT check so the container health probe works.
    """
    app = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=config.stateless,
        transport_security=config.transport_security(),
        host=config.host,
    )
    if config.cf_access is None:
        return app
    verifier = verifier or access.AccessVerifier(config.cf_access)
    return access.AccessJwtGate(app, verifier, open_paths=frozenset({HEALTH_PATH}))


def run_http(server, config: HttpConfig) -> None:
    import uvicorn

    app = build_http_app(server, config)
    # log_config=None: uvicorn's loggers propagate to the root handler, which
    # redacts tokens. Access logs show method, path and status only; /mcp
    # carries no secrets in the URL and request bodies are never logged.
    uvicorn.run(app, host=config.host, port=config.port, log_level="info", log_config=None,
                proxy_headers=False, server_header=False)
