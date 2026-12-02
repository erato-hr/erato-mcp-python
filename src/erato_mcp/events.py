"""Tool call event and envelope schemas."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4


def _get_version() -> str:
    """Get package version without circular import."""
    try:
        from importlib.metadata import version

        return version("erato-mcp")
    except Exception:
        return "0.0.0+unknown"


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


@dataclass
class ToolCallEvent:
    """One captured MCP / tool invocation."""

    tool_name: str
    ok: bool
    duration_ms: float
    action: str = "MCP_TOOL_CALL"
    event_id: str = field(default_factory=lambda: str(uuid4()))
    timestamp: str = field(default_factory=_utcnow_iso)
    context: str | None = None
    context_missing: bool = False
    error_type: str | None = None
    error_message: str | None = None
    server_id: str | None = None
    server_name: str | None = None
    environment: str | None = None
    session_id: str | None = None
    agent_id: str | None = None
    source: str | None = None  # "server" | "client"
    sample_rate: float = 1.0
    arguments_digest: str | None = None
    arguments_preview: dict[str, Any] | None = None
    result_preview: str | None = None
    tags: dict[str, str] = field(default_factory=dict)
    sdk_name: str = "erato-mcp"
    sdk_version: str = field(default_factory=_get_version)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["@timestamp"] = data.pop("timestamp")
        # Drop empty optional blobs
        if data.get("arguments_preview") is None:
            data.pop("arguments_preview", None)
        if data.get("result_preview") is None:
            data.pop("result_preview", None)
        if not data.get("tags"):
            data.pop("tags", None)
        return data


@dataclass
class Envelope:
    """Batch payload posted to EEW ingest."""

    events: list[ToolCallEvent]
    server: dict[str, Any] = field(default_factory=dict)
    sdk: dict[str, str] = field(
        default_factory=lambda: {"name": "erato-mcp", "version": _get_version()}
    )
    sent_at: str = field(default_factory=_utcnow_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sdk": self.sdk,
            "server": self.server,
            "sent_at": self.sent_at,
            "events": [e.to_dict() for e in self.events],
        }
