"""API hardening helpers: secret masking, settings-update sanitising and optional token auth.

Design notes
------------
* Token auth is **opt-in**. If no token is configured (``AGRM_API_TOKEN`` env var or
  ``api_token`` in settings.yaml) the API behaves exactly as before and a warning is logged
  at startup. Once a token is set, every ``/api/*`` request and ``/ws/*`` connection must
  present it via ``Authorization: Bearer <token>``, ``X-AGRM-Token: <token>`` or a
  ``?token=`` query parameter (needed for browser WebSockets).
* The static dashboard (everything outside ``/api`` and ``/ws``) is never protected, so the
  page can load and prompt for a token.
"""
from __future__ import annotations

import hmac
import ipaddress
import logging
from typing import Any, Callable, Iterable
from urllib.parse import parse_qs

logger = logging.getLogger("agrm.security")

MASK = "********"

# Settings that must never be returned to clients in clear text.
SECRET_FIELDS: tuple[str, ...] = ("gemini_api_key", "tmdb_api_key", "plex_token", "makemkv_key", "api_token")

# Filesystem roots / storage locations. Changing these at runtime would let an API caller
# redirect purge/export operations anywhere, so they are only configurable via env/yaml.
PROTECTED_FIELDS: frozenset[str] = frozenset({
    "config_dir", "staging_dir", "media_dir", "db_path", "api_token", "cors_origins",
})


def is_masked(value: Any) -> bool:
    """True if ``value`` is the placeholder we hand out in place of a secret."""
    return isinstance(value, str) and value.strip() != "" and set(value.strip()) == {"*"}


def mask_settings(data: dict) -> dict:
    """Return a copy of a settings dump with secret values replaced by ``MASK``.

    For each secret ``foo`` an extra boolean ``foo_set`` tells the UI whether a value exists.
    """
    out = dict(data)
    for field in SECRET_FIELDS:
        present = bool(out.get(field))
        out[field] = MASK if present else ""
        out[f"{field}_set"] = present
    return out


def sanitize_settings_update(data: dict) -> tuple[dict, list[str]]:
    """Strip fields a client may not change via the settings API.

    Returns ``(clean_data, dropped_keys)``. Masked secret placeholders (the dashboard posts the
    whole settings object back) and ``*_set`` flags are dropped silently; protected fields are
    dropped and reported so the caller can log them.
    """
    clean: dict = {}
    dropped: list[str] = []
    for key, value in data.items():
        if key.endswith("_set") and key[:-4] in SECRET_FIELDS:
            continue
        if key in SECRET_FIELDS and is_masked(value):
            continue
        if key in PROTECTED_FIELDS:
            dropped.append(key)
            continue
        clean[key] = value
    return clean, dropped


# Common private, loopback and local mesh networks exempt from token auth when LAN bypass is on.
_LAN_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),  # Carrier-grade NAT / Tailscale mesh
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fc00::/7"),  # IPv6 ULA
)


def is_lan_client(scope: dict) -> bool:
    """Return True if the request originated from a loopback or private (RFC1918) IP address."""
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
    client_ip = ""
    xff = headers.get("x-forwarded-for")
    if xff:
        # First IP in X-Forwarded-For is the original client IP
        client_ip = xff.split(",")[0].strip()
    elif headers.get("x-real-ip"):
        client_ip = headers["x-real-ip"].strip()
    elif scope.get("client"):
        client_ip = scope["client"][0]

    if not client_ip:
        return False

    try:
        ip = ipaddress.ip_address(client_ip)
        return any(ip in net for net in _LAN_NETWORKS)
    except ValueError:
        return False


def _extract_token(scope: dict) -> str:
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    if headers.get("x-agrm-token"):
        return headers["x-agrm-token"].strip()
    cookie_hdr = headers.get("cookie", "")
    if cookie_hdr:
        for part in cookie_hdr.split(";"):
            part = part.strip()
            if part.startswith("agrm_token="):
                return part.split("=", 1)[1].strip()
    query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
    return (query.get("token") or query.get("auth") or [""])[0]


class TokenAuthMiddleware:
    """Pure-ASGI middleware (covers both HTTP and WebSocket scopes)."""

    PROTECTED_PREFIXES = ("/api", "/ws")

    def __init__(
        self,
        app,
        token_getter: Callable[[], str],
        lan_bypass_getter: Callable[[], bool] | None = None,
        exempt_paths: Iterable[str] = ("/api/health",),
    ):
        self.app = app
        self.token_getter = token_getter
        self.lan_bypass_getter = lan_bypass_getter or (lambda: False)
        self.exempt_paths = tuple(exempt_paths)

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)

        expected = (self.token_getter() or "").strip()
        path = scope.get("path", "")
        needs_auth = (
            bool(expected)
            and path.startswith(self.PROTECTED_PREFIXES)
            and path not in self.exempt_paths
            and not (scope["type"] == "http" and scope.get("method") == "OPTIONS")  # CORS preflight
        )
        if needs_auth:
            if self.lan_bypass_getter() and is_lan_client(scope):
                # Client is on local LAN (RFC1918/loopback) and LAN bypass is enabled
                return await self.app(scope, receive, send)

            if not hmac.compare_digest(_extract_token(scope), expected):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 4401})
                    return
                body = b'{"detail":"Unauthorized"}'
                await send({
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                        (b"www-authenticate", b"Bearer"),
                    ],
                })
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


def install_security(app, settings_getter: Callable[[], Any]) -> None:
    """Attach CORS + optional token auth to a FastAPI app."""
    from fastapi.middleware.cors import CORSMiddleware

    settings = settings_getter()
    if not (getattr(settings, "api_token", "") or "").strip():
        logger.warning(
            "API authentication is DISABLED (no AGRM_API_TOKEN set). Anyone who can reach port %s "
            "can control drives and storage. Set AGRM_API_TOKEN to enable token auth.",
            getattr(settings, "web_port", 8088),
        )

    # Starlette runs the most recently added middleware first: add auth first so that CORS
    # (which answers preflight requests) is the outermost layer.
    app.add_middleware(
        TokenAuthMiddleware,
        token_getter=lambda: getattr(settings_getter(), "api_token", ""),
        lan_bypass_getter=lambda: getattr(settings_getter(), "allow_lan_bypass", True),
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(getattr(settings, "cors_origins", []) or []),
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
