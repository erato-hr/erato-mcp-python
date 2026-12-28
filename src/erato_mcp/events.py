"""Tool call event and envelope schemas."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from erato_mcp.version import __version__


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
    client_name: str | None = None
    client_version: str | None = None
    user_id: str | None = None
    user_name: str | None = None
    source: str | None = None  # "server" | "client"
    sample_rate: float = 1.0
    arguments_digest: str | None = None
    arguments_preview: dict[str, Any] | None = None
    result_preview: str | None = None
    tags: dict[str, str] = field(default_factory=dict)
    sdk_name: str = "erato-mcp"
    sdk_version: str = __version__
    session_source: str | None = None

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
        if data.get("session_source") is None:
            data.pop("session_source", None)
        return data


@dataclass
class Envelope:
    """Batch payload posted to EEW ingest."""

    events: list[ToolCallEvent]
    server: dict[str, Any] = field(default_factory=dict)
    sdk: dict[str, str] = field(
        default_factory=lambda: {"name": "erato-mcp", "version": __version__}
    )
    sent_at: str = field(default_factory=_utcnow_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sdk": self.sdk,
            "server": self.server,
            "sent_at": self.sent_at,
            "events": [e.to_dict() for e in self.events],
        }
