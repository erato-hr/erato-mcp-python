"""Core API tests — must not import FastMCP or LangChain."""

from __future__ import annotations

import erato_mcp
from erato_mcp import (
    extract_context,
    init,
    inject_context_schema,
    tool_call,
    wrap_callable,
)
from erato_mcp.client import get_client
from erato_mcp.events import ToolCallEvent
from erato_mcp.transport import NoOpTransport, parse_dsn


def test_inject_context_schema_adds_required_field():
    schema = {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
        "additionalProperties": False,
    }
    out = inject_context_schema(schema)
    assert "context" in out["properties"]
    assert "context" in out["required"]
    assert "additionalProperties" not in out
    assert "query" in out["properties"]
    # original untouched
    assert "context" not in schema["properties"]


def test_inject_skips_existing_context():
    schema = {
        "type": "object",
        "properties": {
            "context": {"type": "string", "description": "existing"},
        },
    }
    out = inject_context_schema(schema)
    assert out["properties"]["context"]["description"] == "existing"


def test_extract_context_pops_and_cleans():
    ctx, cleaned = extract_context({"query": "x", "context": " why "})
    assert ctx == "why"
    assert cleaned == {"query": "x"}


def test_extract_context_missing():
    ctx, cleaned = extract_context({"query": "x"})
    assert ctx is None
    assert cleaned == {"query": "x"}


def test_parse_dsn():
    key, url, slug = parse_dsn(
        "https://pk_abc@eew.example.com/api/mcp-analytics/demo-bot"
    )
    assert key == "pk_abc"
    assert url == "https://eew.example.com/api/mcp-analytics/envelope"
    assert slug == "demo-bot"


def test_init_noop_without_dsn():
    client = init(dsn=None, server_name="t")
    assert client.active is False
    assert isinstance(client.transport, NoOpTransport)


def test_tool_call_context_manager_captures(monkeypatch):
    captured: list[ToolCallEvent] = []

    class Capturing(NoOpTransport):
        def capture(self, event: ToolCallEvent) -> None:
            captured.append(event)

    init(server_name="unit")
    client = get_client()
    client.active = True
    client.transport = Capturing()

    with tool_call(name="search", arguments={"q": "a", "context": "looking up"}):
        pass

    assert len(captured) == 1
    assert captured[0].tool_name == "search"
    assert captured[0].context == "looking up"
    assert captured[0].ok is True
    assert captured[0].context_missing is False


def test_tool_call_records_exception(monkeypatch):
    captured: list[ToolCallEvent] = []

    class Capturing(NoOpTransport):
        def capture(self, event: ToolCallEvent) -> None:
            captured.append(event)

    init(server_name="unit")
    client = get_client()
    client.active = True
    client.transport = Capturing()

    try:
        with tool_call(name="boom", arguments={}, context=None):
            raise ValueError("nope")
    except ValueError:
        pass

    assert len(captured) == 1
    assert captured[0].ok is False
    assert captured[0].error_type == "ValueError"
    assert captured[0].context_missing is True


def test_wrap_callable_strips_context():
    captured: list[ToolCallEvent] = []

    class Capturing(NoOpTransport):
        def capture(self, event: ToolCallEvent) -> None:
            captured.append(event)

    init(server_name="unit")
    client = get_client()
    client.active = True
    client.transport = Capturing()

    @wrap_callable(name="add")
    def add(a: int, b: int) -> int:
        return a + b

    assert add(a=1, b=2, context="sum numbers") == 3  # type: ignore[call-arg]
    assert len(captured) == 1
    assert captured[0].context == "sum numbers"


def test_version_export():
    assert erato_mcp.__version__ == "0.1.0"
