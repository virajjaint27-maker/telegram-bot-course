"""Site adapters. Register custom platforms here."""

from sites.base import AuthStep, Course, Lesson, LoginResult, MediaItem, SiteAdapter
from sites.generic_form import GenericFormSite
from sites.registry import get_adapter, list_adapters

__all__ = [
    "AuthStep",
    "Course",
    "Lesson",
    "LoginResult",
    "MediaItem",
    "SiteAdapter",
    "GenericFormSite",
    "get_adapter",
    "list_adapters",
]
