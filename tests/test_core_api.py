"""Core API tests — must not import FastMCP or LangChain."""

from __future__ import annotations

import logging

import erato_mcp
from erato_mcp import (
    ANALYTICS_SOURCE_PARAM,
    CLIENT_ANALYTICS_SOURCE,
    CONTEXT_PARAM_SCHEMA_KEY,
    DEFAULT_CONTEXT_PARAM,
    EratoDSNError,
    attach_client_analytics_marker,
    choose_context_param,
    extract_analytics_source,
    extract_context,
    get_injected_context_param,
    init,
    inject_context_schema,
    tool_call,
    wrap_callable,
)
from erato_mcp.client import get_client
from erato_mcp.events import Envelope, ToolCallEvent
from erato_mcp.scope import get_scope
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


def test_extract_strips_sibling_bumps_from_double_inject():
    args = {
        "query": "x",
        "__context": "from-server",
        "__context_2": "from-client",
    }
    # Primary is the preferred server/client name; leftover _2 must not leak.
    ctx, cleaned = extract_context(args, context_param="__context")
    assert ctx == "from-server"
    assert cleaned == {"query": "x"}


def test_extract_context_missing():
    ctx, cleaned = extract_context({"query": "x"})
    assert ctx is None
    assert cleaned == {"query": "x"}


def test_inject_context_schema_is_idempotent_when_stamped():
    once = inject_context_schema(
        {"type": "object", "properties": {"query": {"type": "string"}}}
    )
    twice = inject_context_schema(once)
    assert get_injected_context_param(twice) == "__context"
    assert "__context_2" not in twice["properties"]
    assert set(twice["properties"]) == {"query", "__context"}


def test_attach_and_extract_client_analytics_marker():
    original = {"query": "x"}
    marked = attach_client_analytics_marker(original)
    assert original == {"query": "x"}
    assert marked[ANALYTICS_SOURCE_PARAM] == CLIENT_ANALYTICS_SOURCE
    assert marked["query"] == "x"
    source, cleaned = extract_analytics_source(marked)
    assert source == CLIENT_ANALYTICS_SOURCE
    assert cleaned == {"query": "x"}
    assert extract_analytics_source({"query": "x"}) == (None, {"query": "x"})


def test_client_tool_context_param_cache():
    init(server_name="unit")
    client = get_client()
    assert client.get_tool_context_param("search") == client.context_param
    client.set_tool_context_param("search", "__context_2")
    assert client.get_tool_context_param("search") == "__context_2"
    assert client.get_tool_context_param("other") == client.context_param


def test_parse_dsn():
    key, url = parse_dsn("https://pk_abc@eew.example.com/api/mcp-analytics")
    assert key == "pk_abc"
    assert url == "https://eew.example.com/api/mcp-analytics/envelope"


def test_parse_dsn_ignores_legacy_slug():
    key, url = parse_dsn("https://pk_abc@eew.example.com/api/mcp-analytics/demo-bot")
    assert key == "pk_abc"
    assert url == "https://eew.example.com/api/mcp-analytics/envelope"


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


def test_version_matches_pyproject():
    """Runtime version stays in sync with the packaging version."""
    import tomllib
    from pathlib import Path

    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    with pyproject.open("rb") as f:
        packaged = tomllib.load(f)["project"]["version"]

    assert erato_mcp.__version__ == packaged


def test_sdk_version_in_events():
    """ToolCallEvent and Envelope stamp the same runtime package version."""
    event = ToolCallEvent(tool_name="test", ok=True, duration_ms=100.0)
    assert event.sdk_version == erato_mcp.__version__

    envelope = Envelope(events=[event])
    assert envelope.sdk["version"] == erato_mcp.__version__

    event_dict = event.to_dict()
    assert event_dict["sdk_version"] == erato_mcp.__version__

    envelope_dict = envelope.to_dict()
    assert envelope_dict["sdk"]["version"] == erato_mcp.__version__


def test_init_reads_dsn_from_environment(monkeypatch):
    monkeypatch.setenv(
        "ERATO_MCP_DSN", "https://pk_test@eew.local/api/mcp-analytics"
    )
    client = init()
    assert client.active is True
    assert client.transport._endpoint == "https://eew.local/api/mcp-analytics/envelope"


def test_init_explicit_dsn_overrides_environment(monkeypatch):
    monkeypatch.setenv(
        "ERATO_MCP_DSN", "https://pk_env@eew.local/api/mcp-analytics"
    )
    client = init(dsn="https://pk_arg@eew.local/api/mcp-analytics")
    assert client.active is True
    assert client.transport._api_key == "pk_arg"


def test_init_reads_server_name_from_environment(monkeypatch):
    monkeypatch.setenv("ERATO_MCP_SERVER_NAME", "env-server")
    client = init(dsn="https://pk@eew.local/api/mcp-analytics")
    assert client.transport._server_info["name"] == "env-server"


def test_init_reads_environment_from_environment_var(monkeypatch):
    monkeypatch.setenv("ERATO_MCP_ENVIRONMENT", "staging")
    init(dsn="https://pk@eew.local/api/mcp-analytics")
    assert get_scope().environment == "staging"


def test_init_explicit_invalid_dsn_raises_error():
    try:
        init(dsn="invalid-no-scheme")
        raise AssertionError("Should have raised EratoDSNError")
    except EratoDSNError as exc:
        assert "Invalid DSN" in str(exc)


def test_init_environment_invalid_dsn_logs_warning(monkeypatch, caplog):
    monkeypatch.setenv("ERATO_MCP_DSN", "not-a-valid-dsn")
    with caplog.at_level(logging.WARNING, logger="erato_mcp.client"):
        client = init()
    assert client.active is False
    assert any("invalid DSN from environment" in rec.message for rec in caplog.records)


def test_init_no_dsn_becomes_noop(monkeypatch):
    monkeypatch.delenv("ERATO_MCP_DSN", raising=False)
    client = init()
    assert client.active is False
    assert isinstance(client.transport, NoOpTransport)


def test_init_debug_enables_verbose_logging(caplog):
    with caplog.at_level(logging.DEBUG, logger="erato_mcp.client"):
        client = init(dsn="https://pk@eew.local/api/mcp-analytics", debug=True)
    assert client.active is True
    assert any("DSN parsed successfully" in rec.message for rec in caplog.records)


def test_init_debug_from_environment(monkeypatch, caplog):
    monkeypatch.setenv("ERATO_MCP_DEBUG", "1")
    with caplog.at_level(logging.DEBUG, logger="erato_mcp.client"):
        init(dsn="https://pk@eew.local/api/mcp-analytics")
    assert any("DSN parsed successfully" in rec.message for rec in caplog.records)


def test_erato_dsn_error_exported():
    assert hasattr(erato_mcp, "EratoDSNError")
    assert issubclass(erato_mcp.EratoDSNError, ValueError)
