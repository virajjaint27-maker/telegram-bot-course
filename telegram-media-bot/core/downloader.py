"""
Download files (up to 5 GB) with progress/resume, and upload to Telegram DM
(up to 5 GB when using a local Bot API server).
"""

from __future__ import annotations

import asyncio
import re
import shutil
from pathlib import Path
from typing import Awaitable, Callable, Optional
from urllib.parse import unquote, urlparse

import aiofiles
import httpx
from telegram import Bot, InputFile
from telegram.error import TelegramError

ProgressCb = Callable[[int, Optional[int], str], Awaitable[None]]

DEFAULT_MAX_BYTES = 5 * 1024 * 1024 * 1024  # 5 GiB


class DownloadTooLargeError(RuntimeError):
    """Raised when remote file exceeds configured max download size."""


class DiskSpaceError(RuntimeError):
    """Raised when free disk space is insufficient for the download."""


def sanitize_filename(name: str, max_len: int = 180) -> str:
    name = unquote(name).strip().replace("\x00", "")
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        name = "download"
    if len(name) > max_len:
        stem, dot, ext = name.rpartition(".")
        if dot and len(ext) <= 12:
            keep = max_len - len(ext) - 1
            name = f"{stem[:keep]}.{ext}"
        else:
            name = name[:max_len]
    return name


def sanitize_dirname(name: str, max_len: int = 80) -> str:
    return sanitize_filename(name, max_len=max_len) or "course"


def filename_from_response(
    url: str, response: httpx.Response, fallback: str | None = None
) -> str:
    cd = response.headers.get("content-disposition") or ""
    m = re.search(r"filename\*=UTF-8''([^;]+)", cd, re.I)
    if m:
        return sanitize_filename(m.group(1))
    m = re.search(r'filename="?([^";]+)"?', cd, re.I)
    if m:
        return sanitize_filename(m.group(1))
    path = urlparse(str(response.url or url)).path
    base = Path(path).name
    if base and base not in ("", "/", "."):
        return sanitize_filename(base)
    return sanitize_filename(fallback or "download.bin")


def fmt_size(n: int | None) -> str:
    if n is None:
        return "?"
    units = ["B", "KB", "MB", "GB", "TB"]
    f = float(n)
    for u in units:
        if f < 1024 or u == units[-1]:
            return f"{f:.2f} {u}" if u != "B" else f"{int(f)} {u}"
        f /= 1024
    return f"{n} B"


def free_disk_bytes(path: Path) -> int:
    path.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(str(path))
    return int(usage.free)


class DownloadManager:
    def __init__(
        self,
        download_dir: Path,
        max_concurrent: int = 2,
        max_bytes: int = DEFAULT_MAX_BYTES,
    ) -> None:
        self.download_dir = download_dir
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max_bytes
        self._sem = asyncio.Semaphore(max_concurrent)

    def unique_path(self, directory: Path, filename: str) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        candidate = directory / filename
        if not candidate.exists():
            return candidate
        stem, suffix = candidate.stem, candidate.suffix
        for i in range(1, 10_000):
            alt = directory / f"{stem}_{i}{suffix}"
            if not alt.exists():
                return alt
        raise RuntimeError(f"Could not find free filename for {filename}")

    def _progress_interval(self, total: int | None) -> int:
        if total and total >= 1024**3:
            return 8 * 1024 * 1024
        if total and total >= 100 * 1024 * 1024:
            return 2 * 1024 * 1024
        return 512 * 1024

    async def download(
        self,
        client: httpx.AsyncClient,
        url: str,
        *,
        dest_dir: Path | None = None,
        filename: str | None = None,
        headers: dict[str, str] | None = None,
        on_progress: ProgressCb | None = None,
        progress_every_bytes: int | None = None,
        max_bytes: int | None = None,
        allow_resume: bool = True,
    ) -> Path:
        async with self._sem:
            return await self._download_unlocked(
                client,
                url,
                dest_dir=dest_dir,
                filename=filename,
                headers=headers,
                on_progress=on_progress,
                progress_every_bytes=progress_every_bytes,
                max_bytes=max_bytes if max_bytes is not None else self.max_bytes,
                allow_resume=allow_resume,
            )

    async def _download_unlocked(
        self,
        client: httpx.AsyncClient,
        url: str,
        *,
        dest_dir: Path | None,
        filename: str | None,
        headers: dict[str, str] | None,
        on_progress: ProgressCb | None,
        progress_every_bytes: int | None,
        max_bytes: int,
        allow_resume: bool,
    ) -> Path:
        directory = dest_dir or self.download_dir
        directory.mkdir(parents=True, exist_ok=True)

        expected_total: int | None = None
        try:
            head = await client.head(
                url, headers={"Referer": url, **(headers or {})}
            )
            if head.status_code < 400:
                cl = head.headers.get("content-length")
                if cl and cl.isdigit():
                    expected_total = int(cl)
        except httpx.HTTPError:
            pass

        if expected_total is not None and expected_total > max_bytes:
            raise DownloadTooLargeError(
                f"Remote file is {fmt_size(expected_total)} which exceeds the "
                f"{fmt_size(max_bytes)} limit (MAX_DOWNLOAD_GB)."
            )

        need = (expected_total or 0) + 50 * 1024 * 1024
        free = free_disk_bytes(directory)
        if expected_total and free < need:
            raise DiskSpaceError(
                f"Not enough disk space: need ~{fmt_size(need)}, free {fmt_size(free)}."
            )
        if free < 100 * 1024 * 1024:
            raise DiskSpaceError(
                f"Low disk space ({fmt_size(free)} free). Free up space first."
            )

        provisional_name = sanitize_filename(filename) if filename else None
        if provisional_name:
            path = self.unique_path(directory, provisional_name)
        else:
            path = self.unique_path(directory, "download.bin")

        part = path.with_suffix(path.suffix + ".part")
        existing = part.stat().st_size if part.exists() else 0

        req_headers = {"Referer": url, **(headers or {})}
        resume = allow_resume and existing > 0
        if resume:
            req_headers["Range"] = f"bytes={existing}-"

        async with client.stream("GET", url, headers=req_headers) as response:
            if resume and response.status_code == 200:
                existing = 0
                resume = False
            elif resume and response.status_code not in (200, 206):
                existing = 0
                resume = False
            response.raise_for_status()

            total = expected_total
            cl = response.headers.get("content-length")
            if response.status_code == 206:
                cr = response.headers.get("content-range") or ""
                m = re.search(r"/(\d+)\s*$", cr)
                if m:
                    total = int(m.group(1))
                elif cl and cl.isdigit() and existing:
                    total = existing + int(cl)
            elif cl and cl.isdigit():
                total = int(cl)

            if total is not None and total > max_bytes:
                raise DownloadTooLargeError(
                    f"Remote file is {fmt_size(total)} which exceeds the "
                    f"{fmt_size(max_bytes)} limit (MAX_DOWNLOAD_GB)."
                )

            name = (
                sanitize_filename(filename)
                if filename
                else filename_from_response(url, response)
            )
            final_path = self.unique_path(directory, name) if not filename else path
            if filename:
                final_path = path

            interval = progress_every_bytes or self._progress_interval(total)
            downloaded = existing
            last_report = existing
            mode = "ab" if resume and existing > 0 else "wb"
            if mode == "wb" and part.exists() and not resume:
                part.unlink(missing_ok=True)

            try:
                async with aiofiles.open(part, mode) as f:
                    async for chunk in response.aiter_bytes(chunk_size=1024 * 1024):
                        if not chunk:
                            continue
                        await f.write(chunk)
                        downloaded += len(chunk)

                        if downloaded > max_bytes:
                            raise DownloadTooLargeError(
                                f"Download exceeded {fmt_size(max_bytes)} limit "
                                f"(got {fmt_size(downloaded)}). Aborting."
                            )

                        if on_progress and (
                            downloaded - last_report >= interval
                            or (total is not None and downloaded >= total)
                        ):
                            last_report = downloaded
                            await on_progress(downloaded, total, name)
            except DownloadTooLargeError:
                part.unlink(missing_ok=True)
                raise

            if final_path.exists() and final_path != part:
                final_path.unlink()
            part.replace(final_path)

            if on_progress:
                await on_progress(downloaded, total or downloaded, final_path.name)
            return final_path


async def upload_to_dm(
    bot: Bot,
    chat_id: int,
    path: Path,
    *,
    kind: str = "file",
    caption: str | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    read_timeout: float = 6 * 60 * 60,
    write_timeout: float = 6 * 60 * 60,
    connect_timeout: float = 60.0,
    uses_local_api: bool = False,
) -> tuple[bool, str]:
    """
    Upload a local file into the user's Telegram DM.

    Official cloud Bot API: ~50 MB max.
    Local Bot API server: up to ~2000–5000 MB depending on server config.
    """
    size = path.stat().st_size
    if size > max_bytes:
        return (
            False,
            f"Saved on disk ({fmt_size(size)}) — over configured upload limit "
            f"{fmt_size(max_bytes)}. Path: {path}",
        )

    # Soft warning for cloud API without local server
    cloud_soft_limit = 50 * 1024 * 1024
    if size > cloud_soft_limit and not uses_local_api:
        return (
            False,
            f"Saved on disk ({fmt_size(size)}). Official Telegram cloud API only "
            f"allows ~50 MB uploads. For up to 5 GB DM uploads, run a local Bot API "
            f"server and set TELEGRAM_API_BASE_URL in .env. Path: {path}",
        )

    cap = caption or path.name
    # Stream from disk; do not load whole file into memory
    timeout_kwargs = {
        "read_timeout": read_timeout,
        "write_timeout": write_timeout,
        "connect_timeout": connect_timeout,
        "pool_timeout": 60.0,
    }

    try:
        with path.open("rb") as f:
            media = InputFile(f, filename=path.name)
            if kind == "video":
                await bot.send_video(
                    chat_id,
                    video=media,
                    caption=cap,
                    supports_streaming=True,
                    **timeout_kwargs,
                )
            elif kind == "image" and size <= 10 * 1024 * 1024:
                await bot.send_photo(
                    chat_id, photo=media, caption=cap, **timeout_kwargs
                )
            elif kind == "audio":
                await bot.send_audio(
                    chat_id, audio=media, caption=cap, **timeout_kwargs
                )
            else:
                # Documents support the largest payloads on local Bot API
                await bot.send_document(
                    chat_id, document=media, caption=cap, **timeout_kwargs
                )
        return True, f"Uploaded to DM ({fmt_size(size)})"
    except TelegramError as exc:
        return (
            False,
            f"Telegram upload failed: {exc}. File kept on disk: {path}",
        )
    except Exception as exc:  # noqa: BLE001
        return False, f"Upload failed: {exc}. File on disk: {path}"
