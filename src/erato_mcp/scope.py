"""Scope / tags for correlating tool call events."""

from __future__ import annotations

from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Scope:
    server_id: str | None = None
    server_name: str | None = None
    environment: str | None = None
    session_id: str | None = None
    agent_id: str | None = None
    client_name: str | None = None
    client_version: str | None = None
    user_id: str | None = None
    user_name: str | None = None
    source: str | None = None
    tags: dict[str, str] = field(default_factory=dict)
    session_source: str | None = None

    def merge(self, other: Scope) -> Scope:
        return Scope(
            server_id=other.server_id or self.server_id,
            server_name=other.server_name or self.server_name,
            environment=other.environment or self.environment,
            session_id=other.session_id or self.session_id,
            session_source=other.session_source if other.session_id else self.session_source,
            agent_id=other.agent_id or self.agent_id,
            client_name=other.client_name or self.client_name,
            client_version=other.client_version or self.client_version,
            user_id=other.user_id or self.user_id,
            user_name=other.user_name or self.user_name,
            source=other.source or self.source,
            tags={**self.tags, **other.tags},
        )

    def to_event_fields(self) -> dict[str, Any]:
        return {
            "server_id": self.server_id,
            "server_name": self.server_name,
            "environment": self.environment,
            "session_id": self.session_id,
            "session_source": self.session_source,
            "agent_id": self.agent_id,
            "client_name": self.client_name,
            "client_version": self.client_version,
            "user_id": self.user_id,
            "user_name": self.user_name,
            "source": self.source,
            "tags": dict(self.tags),
        }


_global_scope: Scope = Scope()
_isolation_scope: ContextVar[Scope | None] = ContextVar("erato_mcp_scope", default=None)


def get_scope() -> Scope:
    isolated = _isolation_scope.get()
    if isolated is None:
        return deepcopy(_global_scope)
    return _global_scope.merge(isolated)


def configure_scope(**kwargs: Any) -> Scope:
    """Update the process-wide scope (server_id, environment, tags, …)."""
    global _global_scope
    tags = kwargs.pop("tags", None)
    if "session_id" in kwargs and kwargs["session_id"] != _global_scope.session_id:
        _global_scope.session_source = None
    for key, value in kwargs.items():
        if hasattr(_global_scope, key):
            setattr(_global_scope, key, value)
    if tags:
        _global_scope.tags.update({str(k): str(v) for k, v in tags.items()})
    return get_scope()


def push_scope(**kwargs: Any) -> Scope:
    """Push a request-local scope overlay (ContextVar)."""
    current = _isolation_scope.get() or Scope()
    tags = kwargs.pop("tags", None)
    if kwargs.get("session_id") is not None and kwargs["session_id"] != current.session_id:
        current.session_source = None
    for key, value in kwargs.items():
        if hasattr(current, key) and value is not None:
            setattr(current, key, value)
    if tags:
        current.tags.update({str(k): str(v) for k, v in tags.items()})
    _isolation_scope.set(current)
    return get_scope()


def clear_isolation_scope() -> None:
    _isolation_scope.set(None)
