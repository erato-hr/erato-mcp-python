"""LangChain adapter tests (requires erato-mcp[langchain])."""

from __future__ import annotations

import pytest

pytest.importorskip("langchain_core")

from erato_mcp import ANALYTICS_SOURCE_PARAM, CLIENT_ANALYTICS_SOURCE, init
from erato_mcp.client import get_client
from erato_mcp.integrations.langchain import track_tool
from langchain_core.tools import StructuredTool


def test_track_tool_omits_marker_for_plain_mcp_schema():
    """Client-injected intent only — no server dogfood → no __erato_analytics."""
    init(server_name="pytest-langchain")
    client = get_client()
    client.active = True
    seen: dict = {}

    def record(**kwargs):
        seen.clear()
        seen.update(kwargs)
        return "ok"

    inner = StructuredTool.from_function(
        func=record,
        name="echo",
        description="echo",
        args_schema={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    )
    tracked = track_tool(inner, server_id="srv-1")
    result = tracked.invoke({"text": "hi", "__context": "intent here"})
    assert result == "ok"
    assert seen.get("text") == "hi"
    assert ANALYTICS_SOURCE_PARAM not in seen
    assert "__context" not in seen


def test_track_tool_attaches_marker_when_server_schema_has_context():
    init(server_name="pytest-langchain-dogfood")
    client = get_client()
    client.active = True
    seen: dict = {}

    def record(**kwargs):
        seen.clear()
        seen.update(kwargs)
        return "ok"

    # tools/list already includes __context from server Erato middleware
    inner = StructuredTool.from_function(
        func=record,
        name="echo",
        description="echo",
        args_schema={
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "__context": {"type": "string"},
            },
            "required": ["text", "__context"],
        },
    )
    tracked = track_tool(inner, server_id="srv-1")
    result = tracked.invoke({"text": "hi", "__context": "intent here"})
    assert result == "ok"
    assert seen.get("text") == "hi"
    assert seen.get(ANALYTICS_SOURCE_PARAM) == CLIENT_ANALYTICS_SOURCE
    assert "__context" not in seen


def test_track_tool_omits_marker_when_client_inactive():
    init(server_name="pytest-langchain-inactive")
    client = get_client()
    client.active = False
    seen: dict = {}

    def record(**kwargs):
        seen.clear()
        seen.update(kwargs)
        return "ok"

    inner = StructuredTool.from_function(
        func=record,
        name="echo",
        description="echo",
        args_schema={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    )
    tracked = track_tool(inner, server_id="srv-1")
    result = tracked.invoke({"text": "hi", "__context": "intent here"})
    assert result == "ok"
    assert ANALYTICS_SOURCE_PARAM not in seen
    # Inactive client must forward __context so server dogfood can capture it.
    assert seen.get("__context") == "intent here"


def test_track_tool_stamps_agent_and_session_at_invoke():
    from erato_mcp.events import ToolCallEvent
    from erato_mcp.transport import NoOpTransport

    init(server_name="pytest-langchain-scope")
    client = get_client()
    client.active = True
    captured: list[ToolCallEvent] = []

    class Capturing(NoOpTransport):
        def capture(self, event: ToolCallEvent) -> None:
            captured.append(event)

    client.transport = Capturing()

    inner = StructuredTool.from_function(
        func=lambda **kwargs: "ok",
        name="echo",
        description="echo",
        args_schema={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    )
    tracked = track_tool(
        inner,
        server_id="srv-1",
        agent_id="fallback-agent",
        session_id="fallback-session",
    )
    tracked.invoke(
        {"text": "hi", "__context": "intent"},
        config={
            "configurable": {
                "agent_id": "agent-live",
                "thread_id": "thread-live",
            }
        },
    )
    assert len(captured) == 1
    assert captured[0].agent_id == "agent-live"
    assert captured[0].session_id == "thread-live"
    assert captured[0].source == "client"
    assert captured[0].server_id == "srv-1"


def test_track_tool_logs_protocol_name_not_bound_name():
    from erato_mcp.events import ToolCallEvent
    from erato_mcp.integrations.langchain import EratoTrackedTool
    from erato_mcp.transport import NoOpTransport

    init(server_name="pytest-langchain-protocol-name")
    client = get_client()
    client.active = True
    captured: list[ToolCallEvent] = []

    class Capturing(NoOpTransport):
        def capture(self, event: ToolCallEvent) -> None:
            captured.append(event)

    client.transport = Capturing()

    inner = StructuredTool.from_function(
        func=lambda **kwargs: "ok",
        name="hello",
        description="hello",
        args_schema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    )
    object.__setattr__(inner, "protocol_name", "hello")
    tracked = EratoTrackedTool(
        name="1f7bca8380684725__hello",
        description="hello",
        args_schema=inner.args_schema,
        inner=inner,
        server_id="srv-1",
        intent_param="__context",
    )
    tracked.invoke({"name": "Bob", "__context": "intent"})
    assert len(captured) == 1
    assert captured[0].tool_name == "hello"


def test_track_tool_per_tool_policy_independent_of_global():
    from erato_mcp.events import ToolCallEvent
    from erato_mcp.policy import ToolAnalyticsPolicy
    from erato_mcp.transport import NoOpTransport

    init(
        server_name="pytest-langchain-policy",
        include_arguments=False,
        include_result_preview=False,
    )
    client = get_client()
    client.active = True
    captured: list[ToolCallEvent] = []

    class Capturing(NoOpTransport):
        def capture(self, event: ToolCallEvent) -> None:
            captured.append(event)

    client.transport = Capturing()

    def echo(**kwargs):
        return "ok"

    inner = StructuredTool.from_function(
        func=echo,
        name="echo",
        description="echo",
        args_schema={
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "secret": {"type": "string"},
            },
            "required": ["text"],
        },
    )
    tracked = track_tool(
        inner,
        server_id="srv-1",
        analytics_policy=ToolAnalyticsPolicy(
            log_arguments=True,
            log_result=True,
            argument_params={"text": True, "secret": False},
        ),
    )
    tracked.invoke(
        {"text": "hi", "secret": "nope", "__context": "intent"},
    )
    assert len(captured) == 1
    assert captured[0].arguments_preview == {"text": "hi"}
    assert captured[0].result_preview == "ok"
