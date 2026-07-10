"""Shared async HTTP client with cookie restore/save and large-file timeouts."""

from __future__ import annotations

from typing import Any

import httpx

from core.config import Settings


def build_client(
    settings: Settings,
    cookies: dict[str, str] | None = None,
    base_url: str | None = None,
) -> httpx.AsyncClient:
    jar = httpx.Cookies()
    if cookies:
        for name, value in cookies.items():
            jar.set(name, value)

    # Connect is quick; read stays open for multi‑GB streams (up to 5 GB).
    timeout = httpx.Timeout(
        connect=getattr(settings, "http_connect_timeout", 30.0),
        read=getattr(settings, "http_read_timeout", settings.http_timeout),
        write=120.0,
        pool=30.0,
    )

    return httpx.AsyncClient(
        base_url=base_url or "",
        cookies=jar,
        headers={
            "User-Agent": settings.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
        timeout=timeout,
        follow_redirects=True,
        # No default response size limit — we stream large bodies ourselves.
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
    )


def cookies_to_dict(client: httpx.AsyncClient) -> dict[str, str]:
    out: dict[str, str] = {}
    for cookie in client.cookies.jar:
        out[cookie.name] = cookie.value
    return out


def merge_cookie_records(
    existing: dict[str, Any] | None, client: httpx.AsyncClient
) -> dict[str, Any]:
    simple = cookies_to_dict(client)
    rich = [
        {
            "name": c.name,
            "value": c.value,
            "domain": c.domain,
            "path": c.path,
        }
        for c in client.cookies.jar
    ]
    base = dict(existing or {})
    base["cookies"] = simple
    base["cookies_detail"] = rich
    return base
