"""Adapter registry + auto-detect by hostname."""

from __future__ import annotations

from typing import Type
from urllib.parse import urlparse

from sites.base import SiteAdapter
from sites.generic_form import GenericFormSite

_ADAPTERS: dict[str, Type[SiteAdapter]] = {
    GenericFormSite.name: GenericFormSite,
}


def register(adapter_cls: Type[SiteAdapter]) -> Type[SiteAdapter]:
    _ADAPTERS[adapter_cls.name] = adapter_cls
    return adapter_cls


def list_adapters() -> list[tuple[str, str]]:
    return [
        (name, getattr(cls, "description", "") or "")
        for name, cls in sorted(_ADAPTERS.items())
    ]


def get_adapter(name: str | None = None, config: dict | None = None) -> SiteAdapter:
    if not name:
        name = GenericFormSite.name
    cls = _ADAPTERS.get(name)
    if not cls:
        raise KeyError(f"Unknown site adapter: {name}. Known: {', '.join(_ADAPTERS)}")
    return cls(config)


def detect_adapter(url: str, config: dict | None = None) -> SiteAdapter:
    host = urlparse(url).netloc.lower().removeprefix("www.")
    for cls in _ADAPTERS.values():
        hosts = [h.lower().removeprefix("www.") for h in getattr(cls, "hosts", []) or []]
        if host and host in hosts:
            return cls(config)
    cfg = dict(config or {})
    if host and not cfg.get("base_url"):
        parsed = urlparse(url)
        cfg["base_url"] = f"{parsed.scheme}://{parsed.netloc}"
    return GenericFormSite(cfg)
