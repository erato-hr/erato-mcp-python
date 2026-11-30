"""Core API tests — must not import FastMCP or LangChain."""

from __future__ import annotations

import erato_mcp
from erato_mcp import (
    CONTEXT_PARAM_SCHEMA_KEY,
    DEFAULT_CONTEXT_PARAM,
    choose_context_param,
    extract_context,
    get_injected_context_param,
    init,
    inject_context_schema,
    tool_call,
    wrap_callable,
)
from erato_mcp.client import get_client
from erato_mcp.events import ToolCallEvent
from erato_mcp.transport import NoOpTransport, parse_dsn


def test_default_context_param_is_dunder_context():
    assert DEFAULT_CONTEXT_PARAM == "__context"


def test_choose_context_param_free_and_bumped():
    assert choose_context_param({"query": {}}, "__context") == "__context"
    assert choose_context_param({"__context": {}}, "__context") == "__context_2"
    assert (
        choose_context_param({"__context": {}, "__context_2": {}}, "__context")
        == "__context_3"
    )


def test_inject_context_schema_adds_required_field():
    schema = {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
        "additionalProperties": False,
    }
    out = inject_context_schema(schema)
    assert "__context" in out["properties"]
    assert "__context" in out["required"]
    assert out[CONTEXT_PARAM_SCHEMA_KEY] == "__context"
    assert get_injected_context_param(out) == "__context"
    assert "additionalProperties" not in out
    assert "query" in out["properties"]
    # original untouched
    assert "__context" not in schema["properties"]


def test_inject_bumps_when_preferred_exists():
    schema = {
        "type": "object",
        "properties": {
            "__context": {"type": "string", "description": "existing"},
        },
    }
    out = inject_context_schema(schema)
    assert out["properties"]["__context"]["description"] == "existing"
    assert "__context_2" in out["properties"]
    assert out[CONTEXT_PARAM_SCHEMA_KEY] == "__context_2"
    assert "__context_2" in out["required"]


def test_inject_preserves_real_context_and_uses_default():
    """A tool that already owns ``context`` still gets ``__context`` injected."""
    schema = {
        "type": "object",
        "properties": {
            "context": {"type": "string", "description": "business context"},
        },
    }
    out = inject_context_schema(schema)
    assert out["properties"]["context"]["description"] == "business context"
    assert "__context" in out["properties"]
    assert get_injected_context_param(out) == "__context"


def test_extract_context_pops_and_cleans():
    ctx, cleaned = extract_context({"query": "x", "__context": " why "})
    assert ctx == "why"
    assert cleaned == {"query": "x"}


def test_extract_leaves_real_context_when_using_resolved_param():
    args = {"context": "business", "__context": "agent intent"}
    ctx, cleaned = extract_context(args, context_param="__context")
    assert ctx == "agent intent"
    assert cleaned == {"context": "business"}


def test_extract_context_missing():
    ctx, cleaned = extract_context({"query": "x"})
    assert ctx is None
    assert cleaned == {"query": "x"}


def test_client_tool_context_param_cache():
    init(server_name="unit")
    client = get_client()
    assert client.get_tool_context_param("search") == client.context_param
    client.set_tool_context_param("search", "__context_2")
    assert client.get_tool_context_param("search") == "__context_2"
    assert client.get_tool_context_param("other") == client.context_param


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

    with tool_call(name="search", arguments={"q": "a", "__context": "looking up"}):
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

    assert add(a=1, b=2, __context="sum numbers") == 3  # type: ignore[call-arg]
    assert len(captured) == 1
    assert captured[0].context == "sum numbers"


def test_wrap_callable_avoids_signature_collision():
    captured: list[ToolCallEvent] = []

    class Capturing(NoOpTransport):
        def capture(self, event: ToolCallEvent) -> None:
            captured.append(event)

    init(server_name="unit")
    client = get_client()
    client.active = True
    client.transport = Capturing()

    @wrap_callable(name="with_context")
    def with_context(__context: str, value: int) -> str:
        return f"{__context}:{value}"

    result = with_context(__context="owned", value=1, __context_2="intent")  # type: ignore[call-arg]
    assert result == "owned:1"
    assert len(captured) == 1
    assert captured[0].context == "intent"


def test_version_export():
    assert erato_mcp.__version__ == "0.1.0"
