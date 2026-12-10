"""Caller identity helpers: identify hook + best-effort clientInfo cache."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class UserIdentity:
    """Stable end-user identity for analytics (never put raw tokens here)."""

    user_id: str
    user_name: str | None = None
    user_data: dict[str, str] | None = None


Identify = Callable[
    [Mapping[str, str], Any | None],
    UserIdentity | None,
]


@dataclass(frozen=True)
class ClientInfo:
    """MCP ``clientInfo`` from initialize (client-supplied, unverified)."""

    name: str | None = None
    version: str | None = None


class ClientInfoCache:
    """
    Process-local TTL map: transport session id → clientInfo.

    Used only as a best-effort bridge from ``initialize`` to later tool calls
    on a sticky transport session. Misses leave client fields unset.
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = 1800.0,
        max_entries: int = 1024,
    ) -> None:
        self._ttl = max(1.0, float(ttl_seconds))
        self._max = max(1, int(max_entries))
        self._lock = threading.Lock()
        self._items: dict[str, tuple[float, ClientInfo]] = {}

    def put(self, transport_session_id: str, info: ClientInfo) -> None:
        key = (transport_session_id or "").strip()
        if not key:
            return
        now = time.monotonic()
        with self._lock:
            self._purge_locked(now)
            self._items[key] = (now + self._ttl, info)
            while len(self._items) > self._max:
                # Drop the earliest-expiring entry.
                oldest_key = min(self._items, key=lambda k: self._items[k][0])
                self._items.pop(oldest_key, None)

    def get(self, transport_session_id: str | None) -> ClientInfo | None:
        key = (transport_session_id or "").strip()
        if not key:
            return None
        now = time.monotonic()
        with self._lock:
            entry = self._items.get(key)
            if entry is None:
                return None
            expires, info = entry
            if expires <= now:
                self._items.pop(key, None)
                return None
            return info

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def _purge_locked(self, now: float) -> None:
        expired = [k for k, (exp, _) in self._items.items() if exp <= now]
        for key in expired:
            self._items.pop(key, None)


def parse_client_info(raw: Any) -> ClientInfo | None:
    """Extract ``ClientInfo`` from initialize params / clientInfo object."""
    if raw is None:
        return None
    if isinstance(raw, Mapping):
        name = raw.get("name")
        version = raw.get("version")
    else:
        name = getattr(raw, "name", None)
        version = getattr(raw, "version", None)
    name_s = str(name).strip() if name is not None else None
    version_s = str(version).strip() if version is not None else None
    if not name_s and not version_s:
        return None
    return ClientInfo(name=name_s or None, version=version_s or None)


def safe_identify(
    identify: Identify | None,
    *,
    headers: Mapping[str, str] | None = None,
    access_token: Any | None = None,
) -> UserIdentity | None:
    """Run ``identify`` and swallow failures (never breaks the tool path)."""
    if identify is None:
        return None
    try:
        result = identify(dict(headers or {}), access_token)
    except Exception:
        return None
    if result is None:
        return None
    if not isinstance(result, UserIdentity):
        return None
    user_id = (result.user_id or "").strip()
    if not user_id:
        return None
    user_name = result.user_name
    if isinstance(user_name, str):
        user_name = user_name.strip() or None
    else:
        user_name = None
    return UserIdentity(
        user_id=user_id,
        user_name=user_name,
        user_data=result.user_data,
    )
