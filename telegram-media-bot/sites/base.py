"""Abstract interface every site adapter must implement."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

import httpx


class AuthStep(str, Enum):
    EMAIL = "email"
    PASSWORD = "password"
    OTP = "otp"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LoginResult:
    step: AuthStep
    message: str
    authenticated: bool = False
    session_data: dict[str, Any] = field(default_factory=dict)
    context: dict[str, Any] = field(default_factory=dict)


@dataclass
class MediaItem:
    url: str
    title: str
    kind: str = "file"  # video | image | pdf | audio | file
    filename: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class Lesson:
    title: str
    url: str
    index: int = 0
    module: str = ""


@dataclass
class Course:
    title: str
    url: str
    course_id: str = ""
    description: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


class SiteAdapter(ABC):
    name: str = "base"
    description: str = ""
    hosts: list[str] = []

    def __init__(self, config: Optional[dict[str, Any]] = None) -> None:
        self.config = config or {}

    @abstractmethod
    async def start_login(self, client: httpx.AsyncClient) -> LoginResult: ...

    @abstractmethod
    async def submit_email(
        self, client: httpx.AsyncClient, email: str, context: dict[str, Any]
    ) -> LoginResult: ...

    @abstractmethod
    async def submit_password(
        self,
        client: httpx.AsyncClient,
        password: str,
        context: dict[str, Any],
    ) -> LoginResult: ...

    @abstractmethod
    async def submit_otp(
        self, client: httpx.AsyncClient, otp: str, context: dict[str, Any]
    ) -> LoginResult: ...

    @abstractmethod
    async def is_session_valid(self, client: httpx.AsyncClient) -> bool: ...

    @abstractmethod
    async def discover_media(
        self, client: httpx.AsyncClient, page_url: str
    ) -> list[MediaItem]: ...

    async def resolve_direct_url(
        self, client: httpx.AsyncClient, item: MediaItem
    ) -> MediaItem:
        return item

    # ---- batch / courses ----
    async def list_courses(self, client: httpx.AsyncClient) -> list[Course]:
        """Return courses available to the logged-in user."""
        raise NotImplementedError(f"{self.name} does not implement list_courses")

    async def list_lessons(
        self, client: httpx.AsyncClient, course: Course
    ) -> list[Lesson]:
        """Return ordered lessons for a course."""
        raise NotImplementedError(f"{self.name} does not implement list_lessons")

    async def collect_course_media(
        self, client: httpx.AsyncClient, course: Course
    ) -> list[tuple[Lesson, list[MediaItem]]]:
        """Default: walk lessons and discover_media on each."""
        lessons = await self.list_lessons(client, course)
        out: list[tuple[Lesson, list[MediaItem]]] = []
        for lesson in lessons:
            try:
                items = await self.discover_media(client, lesson.url)
            except Exception:
                items = []
            out.append((lesson, items))
        return out
