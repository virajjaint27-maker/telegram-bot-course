"""
Configurable multi-step form login + course/lesson crawler + media discovery.

Edit sites/site_config.json for your website.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from sites.base import (
    AuthStep,
    Course,
    Lesson,
    LoginResult,
    MediaItem,
    SiteAdapter,
)

DEFAULT_CONFIG: dict[str, Any] = {
    "base_url": "https://example.com",
    "login_path": "/login",
    "email_path": "/login",
    "password_path": "/login/password",
    "otp_path": "/login/otp",
    "session_check_path": "/account",
    "email_field": "email",
    "password_field": "password",
    "otp_field": "otp",
    "csrf_field_names": [
        "csrf_token",
        "_token",
        "authenticity_token",
        "csrfmiddlewaretoken",
    ],
    "extra_form_fields": {},
    "combined_email_password": False,
    "success_url_contains": [
        "/account",
        "/dashboard",
        "/home",
        "/library",
        "/my",
        "/courses",
    ],
    "otp_url_contains": ["/otp", "/verify", "/2fa", "/mfa", "/code", "/confirm"],
    "password_url_contains": ["/password", "/pass", "/signin", "/login"],
    "failure_markers": [
        "invalid",
        "incorrect",
        "wrong password",
        "try again",
        "not found",
        "expired",
        "too many",
        "unable to",
    ],
    "courses_path": "/courses",
    "courses_link_selectors": [
        "a[href*='course']",
        "a[href*='courses']",
        "a[href*='learn']",
        "a[href*='class']",
        ".course-card a",
        ".course a",
    ],
    "lesson_link_selectors": [
        "a[href*='lesson']",
        "a[href*='lecture']",
        "a[href*='module']",
        "a[href*='chapter']",
        "a[href*='curriculum']",
        "a[href*='watch']",
        ".lesson a",
        ".curriculum a",
        ".syllabus a",
    ],
    "video_extensions": [".mp4", ".webm", ".m3u8", ".mov", ".mkv"],
    "file_extensions": [
        ".pdf",
        ".zip",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".mp3",
        ".wav",
        ".docx",
        ".pptx",
    ],
    "media_link_selectors": [
        "a[href]",
        "video source",
        "video[src]",
        "audio source",
        "audio[src]",
    ],
    "title_selectors": ["h1", "title"],
}


def load_site_config(path: Path | None = None) -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    candidates = []
    if path:
        candidates.append(path)
    root = Path(__file__).resolve().parent
    candidates.append(root / "site_config.json")
    for p in candidates:
        if p and p.exists():
            try:
                user = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(user, dict):
                    cfg.update(user)
            except (json.JSONDecodeError, OSError):
                pass
            break
    return cfg


class GenericFormSite(SiteAdapter):
    name = "generic_form"
    description = (
        "Configurable email → password → OTP login, course listing, "
        "lesson crawl, and media download"
    )
    hosts: list[str] = []

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        merged = load_site_config()
        if config:
            merged.update(config)
        super().__init__(merged)
        self.base_url = (self.config.get("base_url") or "").rstrip("/")
        if self.base_url:
            host = urlparse(self.base_url).netloc.lower()
            if host:
                self.hosts = [host, host.removeprefix("www.")]

    # ------------------------------------------------------------------ helpers
    def _url(self, path: str) -> str:
        if path.startswith("http://") or path.startswith("https://"):
            return path
        return urljoin(self.base_url + "/", path.lstrip("/"))

    def _soup(self, html: str) -> BeautifulSoup:
        return BeautifulSoup(html, "lxml")

    def _same_site(self, url: str) -> bool:
        if not self.base_url:
            return True
        host = urlparse(url).netloc.lower().removeprefix("www.")
        base_host = urlparse(self.base_url).netloc.lower().removeprefix("www.")
        return (not host) or host == base_host or host.endswith("." + base_host)

    def _extract_csrf(self, soup: BeautifulSoup) -> dict[str, str]:
        fields: dict[str, str] = {}
        names = set(self.config.get("csrf_field_names") or [])
        for inp in soup.select("input[type=hidden]"):
            name = inp.get("name")
            value = inp.get("value")
            if not name or value is None:
                continue
            if name in names or "csrf" in name.lower() or name in ("_token", "token"):
                fields[name] = value
        meta = soup.find("meta", attrs={"name": re.compile(r"csrf", re.I)})
        if meta and meta.get("content"):
            fields.setdefault("_token", meta["content"])
            fields.setdefault("csrf_token", meta["content"])
        return fields

    def _extract_form_action(self, soup: BeautifulSoup, fallback_path: str) -> str:
        form = soup.find("form")
        if form and form.get("action"):
            return urljoin(self.base_url + "/", form["action"])
        return self._url(fallback_path)

    def _looks_like(self, url: str, html: str, markers: list[str]) -> bool:
        blob = f"{url}\n{html}".lower()
        return any(m.lower() in blob for m in markers)

    def _failure_message(self, html: str) -> str | None:
        low = html.lower()
        for m in self.config.get("failure_markers") or []:
            if m.lower() in low:
                soup = self._soup(html)
                for sel in (
                    ".error",
                    ".alert-danger",
                    ".alert-error",
                    "[role=alert]",
                    ".flash-error",
                    ".invalid-feedback",
                ):
                    el = soup.select_one(sel)
                    if el and el.get_text(strip=True):
                        return el.get_text(" ", strip=True)[:300]
                return f"Login rejected (matched: {m!r}). Check credentials / OTP."
        return None

    def _classify_after_post(self, response: httpx.Response) -> AuthStep:
        url = str(response.url)
        html = response.text
        if self._looks_like(url, html, self.config.get("otp_url_contains") or []):
            return AuthStep.OTP
        if self._looks_like(url, html, self.config.get("password_url_contains") or []):
            # may still be password page
            pass
        if self._looks_like(url, html, self.config.get("success_url_contains") or []):
            return AuthStep.DONE
        soup = self._soup(html)
        if soup.find("input", {"type": "password"}):
            return AuthStep.PASSWORD
        otp_names = ("otp", "code", "token", "verification", "passcode", "2fa")
        for inp in soup.find_all("input"):
            n = (inp.get("name") or inp.get("id") or "").lower()
            if any(k in n for k in otp_names):
                return AuthStep.OTP
        if not soup.find("form"):
            return AuthStep.DONE
        return AuthStep.PASSWORD

    def _session_payload(
        self, client: httpx.AsyncClient, context: dict[str, Any]
    ) -> dict[str, Any]:
        from core.http_client import cookies_to_dict

        return {
            "authenticated": True,
            "cookies": cookies_to_dict(client),
            "base_url": self.base_url,
            "adapter": self.name,
            "context": {k: v for k, v in context.items() if k != "password"},
        }

    def _page_title(self, soup: BeautifulSoup, fallback: str) -> str:
        for sel in self.config.get("title_selectors") or ["h1", "title"]:
            el = soup.select_one(sel)
            if el and el.get_text(strip=True):
                return el.get_text(" ", strip=True)[:200]
        return fallback

    # ------------------------------------------------------------------ login
    async def start_login(self, client: httpx.AsyncClient) -> LoginResult:
        if not self.base_url or "example.com" in self.base_url:
            return LoginResult(
                step=AuthStep.FAILED,
                message=(
                    "Site base_url is not configured.\n"
                    "Edit `sites/site_config.json` and set your real website URL, "
                    "login paths, and form field names."
                ),
            )
        url = self._url(self.config.get("login_path") or "/login")
        try:
            r = await client.get(url)
            r.raise_for_status()
        except httpx.HTTPError as e:
            return LoginResult(
                step=AuthStep.FAILED,
                message=f"Could not open login page ({url}): {e}",
            )
        soup = self._soup(r.text)
        csrf = self._extract_csrf(soup)
        action = self._extract_form_action(
            soup, self.config.get("email_path") or "/login"
        )
        return LoginResult(
            step=AuthStep.EMAIL,
            message=f"Opened login page for {self.base_url}.\nSend your email address.",
            context={
                "csrf": csrf,
                "form_action": action,
                "login_html_url": str(r.url),
            },
        )

    async def submit_email(
        self, client: httpx.AsyncClient, email: str, context: dict[str, Any]
    ) -> LoginResult:
        email = email.strip()
        if "@" not in email or "." not in email.split("@")[-1]:
            return LoginResult(
                step=AuthStep.EMAIL,
                message="That doesn't look like an email. Send a valid email address.",
                context=context,
            )

        if self.config.get("combined_email_password"):
            context = {**context, "email": email}
            return LoginResult(
                step=AuthStep.PASSWORD,
                message="Email saved. Now send your password.",
                context=context,
            )

        csrf = dict(context.get("csrf") or {})
        action = context.get("form_action") or self._url(
            self.config.get("email_path") or "/login"
        )
        data = {
            **csrf,
            **(self.config.get("extra_form_fields") or {}),
            self.config.get("email_field") or "email": email,
        }
        try:
            r = await client.post(
                action,
                data=data,
                headers={"Referer": context.get("login_html_url", action)},
            )
        except httpx.HTTPError as e:
            return LoginResult(
                step=AuthStep.FAILED, message=f"Email step failed: {e}", context=context
            )

        fail = self._failure_message(r.text)
        if fail and self._classify_after_post(r) == AuthStep.EMAIL:
            return LoginResult(
                step=AuthStep.EMAIL, message=fail + "\nTry email again.", context=context
            )

        soup = self._soup(r.text)
        csrf = self._extract_csrf(soup) or csrf
        next_action = self._extract_form_action(
            soup, self.config.get("password_path") or action
        )
        step = self._classify_after_post(r)
        if step == AuthStep.DONE:
            return LoginResult(
                step=AuthStep.DONE,
                message="Logged in after email step.",
                authenticated=True,
                session_data=self._session_payload(client, {**context, "email": email}),
                context={**context, "email": email},
            )
        if step == AuthStep.OTP:
            msg = "OTP step reached. Check your email and send the code here."
        else:
            step = AuthStep.PASSWORD
            msg = "Email accepted. Now send your password."

        return LoginResult(
            step=step,
            message=msg,
            context={
                **context,
                "email": email,
                "csrf": csrf,
                "form_action": next_action,
                "login_html_url": str(r.url),
            },
        )

    async def submit_password(
        self,
        client: httpx.AsyncClient,
        password: str,
        context: dict[str, Any],
    ) -> LoginResult:
        if not password:
            return LoginResult(
                step=AuthStep.PASSWORD,
                message="Password was empty. Send your password.",
                context=context,
            )

        csrf = dict(context.get("csrf") or {})
        action = context.get("form_action") or self._url(
            self.config.get("password_path") or self.config.get("login_path") or "/login"
        )
        email = context.get("email", "")
        data = {
            **csrf,
            **(self.config.get("extra_form_fields") or {}),
            self.config.get("password_field") or "password": password,
        }
        email_field = self.config.get("email_field") or "email"
        if email and email_field not in data:
            data[email_field] = email

        try:
            r = await client.post(
                action,
                data=data,
                headers={"Referer": context.get("login_html_url", action)},
            )
        except httpx.HTTPError as e:
            return LoginResult(
                step=AuthStep.FAILED,
                message=f"Password step failed: {e}",
                context=context,
            )

        fail = self._failure_message(r.text)
        step = self._classify_after_post(r)

        if step == AuthStep.PASSWORD and fail:
            soup = self._soup(r.text)
            csrf = self._extract_csrf(soup) or csrf
            return LoginResult(
                step=AuthStep.PASSWORD,
                message=fail + "\nSend password again.",
                context={
                    **context,
                    "csrf": csrf,
                    "form_action": self._extract_form_action(soup, action),
                    "login_html_url": str(r.url),
                },
            )

        soup = self._soup(r.text)
        csrf = self._extract_csrf(soup) or csrf
        next_action = self._extract_form_action(
            soup, self.config.get("otp_path") or action
        )

        if step == AuthStep.OTP:
            return LoginResult(
                step=AuthStep.OTP,
                message=(
                    "Password accepted. An OTP was sent to your email.\n"
                    "Open your inbox and paste the code here."
                ),
                context={
                    **context,
                    "csrf": csrf,
                    "form_action": next_action,
                    "login_html_url": str(r.url),
                },
            )

        if step == AuthStep.DONE or await self._probe_logged_in(client):
            return LoginResult(
                step=AuthStep.DONE,
                message="Login successful. Session saved.",
                authenticated=True,
                session_data=self._session_payload(client, context),
                context=context,
            )

        return LoginResult(
            step=AuthStep.FAILED,
            message=(
                "Could not determine next login step after password.\n"
                f"Current URL: {r.url}\n"
                "Adjust paths in site_config.json."
            ),
            context=context,
        )

    async def submit_otp(
        self, client: httpx.AsyncClient, otp: str, context: dict[str, Any]
    ) -> LoginResult:
        otp = re.sub(r"\s+", "", otp.strip())
        if not otp:
            return LoginResult(
                step=AuthStep.OTP,
                message="OTP was empty. Paste the code from your email.",
                context=context,
            )

        csrf = dict(context.get("csrf") or {})
        action = context.get("form_action") or self._url(
            self.config.get("otp_path") or "/login/otp"
        )
        data = {
            **csrf,
            **(self.config.get("extra_form_fields") or {}),
            self.config.get("otp_field") or "otp": otp,
        }
        data.setdefault("code", otp)

        try:
            r = await client.post(
                action,
                data=data,
                headers={"Referer": context.get("login_html_url", action)},
            )
        except httpx.HTTPError as e:
            return LoginResult(
                step=AuthStep.FAILED, message=f"OTP step failed: {e}", context=context
            )

        fail = self._failure_message(r.text)
        step = self._classify_after_post(r)

        if fail and step == AuthStep.OTP:
            soup = self._soup(r.text)
            csrf = self._extract_csrf(soup) or csrf
            return LoginResult(
                step=AuthStep.OTP,
                message=fail + "\nSend the OTP again.",
                context={
                    **context,
                    "csrf": csrf,
                    "form_action": self._extract_form_action(soup, action),
                    "login_html_url": str(r.url),
                },
            )

        if step == AuthStep.DONE or await self._probe_logged_in(client):
            return LoginResult(
                step=AuthStep.DONE,
                message="OTP accepted. You are logged in. Session saved.",
                authenticated=True,
                session_data=self._session_payload(client, context),
                context=context,
            )

        if step == AuthStep.OTP:
            return LoginResult(
                step=AuthStep.OTP,
                message="Still on verification page. Double-check the code.",
                context=context,
            )

        if client.cookies.jar and not fail:
            return LoginResult(
                step=AuthStep.DONE,
                message="Login appears successful. Session saved.",
                authenticated=True,
                session_data=self._session_payload(client, context),
                context=context,
            )

        return LoginResult(
            step=AuthStep.FAILED,
            message=(
                "OTP submitted but login success could not be confirmed.\n"
                f"URL: {r.url}"
            ),
            context=context,
        )

    async def _probe_logged_in(self, client: httpx.AsyncClient) -> bool:
        path = self.config.get("session_check_path") or "/account"
        try:
            r = await client.get(self._url(path))
        except httpx.HTTPError:
            return False
        if r.status_code in (401, 403):
            return False
        if "login" in str(r.url).lower() and "login" not in path.lower():
            return False
        return r.status_code < 400

    async def is_session_valid(self, client: httpx.AsyncClient) -> bool:
        return await self._probe_logged_in(client)

    # ------------------------------------------------------------------ media
    def _guess_kind(self, url: str, hint: str = "") -> str:
        path = urlparse(url).path.lower()
        blob = f"{path} {hint}".lower()
        for ext in self.config.get("video_extensions") or []:
            if ext in blob:
                return "video"
        if any(x in blob for x in (".mp3", ".wav", ".m4a", ".aac", ".ogg")):
            return "audio"
        if any(x in blob for x in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")):
            return "image"
        if ".pdf" in blob:
            return "pdf"
        return "file"

    async def discover_media(
        self, client: httpx.AsyncClient, page_url: str
    ) -> list[MediaItem]:
        try:
            r = await client.get(page_url, headers={"Referer": self.base_url or page_url})
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise RuntimeError(f"Failed to open page: {e}") from e

        soup = self._soup(r.text)
        title = self._page_title(soup, page_url)
        items: list[MediaItem] = []
        seen: set[str] = set()

        def add(url: str, label: str = "") -> None:
            if not url or url.startswith(("javascript:", "mailto:", "data:")):
                return
            full = urljoin(str(r.url), url)
            key = full.split("#")[0]
            if key in seen:
                return
            path = urlparse(full).path.lower()
            video_exts = tuple(self.config.get("video_extensions") or [])
            file_exts = tuple(self.config.get("file_extensions") or [])
            interesting = path.endswith(video_exts + file_exts) or any(
                x in full.lower()
                for x in ("/download", "media.", "cdn.", "video", ".m3u8", "blob")
            )
            if not interesting and label:
                low = label.lower()
                if any(
                    w in low
                    for w in ("download", "video", "pdf", "resource", "file", "mp4", "handout")
                ):
                    interesting = True
            if not interesting:
                return
            seen.add(key)
            kind = self._guess_kind(full, label)
            fname = Path(urlparse(full).path).name or None
            items.append(
                MediaItem(
                    url=full,
                    title=label or title,
                    kind=kind,
                    filename=fname,
                    headers={"Referer": str(r.url)},
                )
            )

        for sel in self.config.get("media_link_selectors") or ["a[href]"]:
            for el in soup.select(sel):
                href = el.get("href") or el.get("src")
                label = el.get_text(" ", strip=True) or el.get("title") or ""
                if href:
                    add(href, label)

        for meta in soup.find_all("meta"):
            prop = (meta.get("property") or meta.get("name") or "").lower()
            content = meta.get("content") or ""
            if content and ("video" in prop or prop.endswith(":image")):
                add(content, title)

        for script in soup.find_all("script"):
            txt = script.string or script.get_text() or ""
            for m in re.finditer(
                r"""https?://[^\s"'<>]+?\.(?:mp4|webm|m3u8|pdf|zip|mov)(?:\?[^\s"'<>]*)?""",
                txt,
                re.I,
            ):
                add(m.group(0), title)

        return items

    # ------------------------------------------------------------------ courses / batch
    async def list_courses(self, client: httpx.AsyncClient) -> list[Course]:
        path = self.config.get("courses_path") or "/courses"
        url = self._url(path)
        try:
            r = await client.get(url, headers={"Referer": self.base_url or url})
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise RuntimeError(f"Could not open courses page ({url}): {e}") from e

        soup = self._soup(r.text)
        courses: list[Course] = []
        seen: set[str] = set()

        selectors = self.config.get("courses_link_selectors") or ["a[href*='course']"]
        for sel in selectors:
            for a in soup.select(sel):
                href = a.get("href")
                if not href:
                    continue
                full = urljoin(str(r.url), href).split("#")[0]
                if full in seen:
                    continue
                if not self._same_site(full):
                    continue
                # skip pure login/logout/cart noise
                low = full.lower()
                if any(x in low for x in ("/login", "/logout", "/cart", "/checkout", "javascript:")):
                    continue
                title = a.get_text(" ", strip=True) or a.get("title") or Path(urlparse(full).path).name
                title = re.sub(r"\s+", " ", title).strip()
                if not title or len(title) < 2:
                    continue
                # Prefer links that look like course detail pages
                if not any(
                    k in low
                    for k in ("course", "class", "program", "learn", "curriculum", "bundle")
                ):
                    # still allow if selector matched strongly
                    if "course" not in sel and "class" not in sel:
                        continue
                seen.add(full)
                cid = re.sub(r"\W+", "-", urlparse(full).path.strip("/"))[:60] or str(len(seen))
                courses.append(Course(title=title[:120], url=full, course_id=cid))

        # de-dupe by title+url, keep order
        return courses[:80]

    async def list_lessons(
        self, client: httpx.AsyncClient, course: Course
    ) -> list[Lesson]:
        try:
            r = await client.get(
                course.url, headers={"Referer": self.base_url or course.url}
            )
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise RuntimeError(f"Could not open course page: {e}") from e

        soup = self._soup(r.text)
        lessons: list[Lesson] = []
        seen: set[str] = set()
        selectors = self.config.get("lesson_link_selectors") or ["a[href*='lesson']"]

        for sel in selectors:
            for a in soup.select(sel):
                href = a.get("href")
                if not href:
                    continue
                full = urljoin(str(r.url), href).split("#")[0]
                if full in seen or full.rstrip("/") == course.url.rstrip("/"):
                    continue
                if not self._same_site(full):
                    continue
                low = full.lower()
                if any(x in low for x in ("/login", "/logout", "/cart", "javascript:")):
                    continue
                title = a.get_text(" ", strip=True) or a.get("title") or f"Lesson {len(lessons)+1}"
                title = re.sub(r"\s+", " ", title).strip()[:160]
                if len(title) < 1:
                    continue
                seen.add(full)
                lessons.append(
                    Lesson(title=title, url=full, index=len(lessons) + 1, module="")
                )

        # If no lesson links, treat the course page itself as one lesson
        if not lessons:
            lessons.append(
                Lesson(
                    title=course.title or "Course content",
                    url=course.url,
                    index=1,
                    module="",
                )
            )
        return lessons[:200]
