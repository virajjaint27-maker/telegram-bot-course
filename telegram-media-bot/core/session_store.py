"""Persist per-user HTTP cookies / tokens as JSON files."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


class SessionStore:
    def __init__(self, sessions_dir: Path) -> None:
        self.sessions_dir = sessions_dir
        self.sessions_dir.mkdir(parents=True, exist_ok=True)

    def _path(self, user_id: int) -> Path:
        return self.sessions_dir / f"user_{user_id}.json"

    def load(self, user_id: int) -> dict[str, Any] | None:
        path = self._path(user_id)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None
        return data if isinstance(data, dict) else None

    def save(self, user_id: int, data: dict[str, Any]) -> None:
        payload = {**data, "saved_at": time.time(), "user_id": user_id}
        path = self._path(user_id)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(path)

    def clear(self, user_id: int) -> bool:
        path = self._path(user_id)
        if path.exists():
            path.unlink()
            return True
        return False

    def is_authenticated(self, user_id: int) -> bool:
        data = self.load(user_id)
        if not data:
            return False
        return bool(data.get("authenticated")) and bool(data.get("cookies"))
