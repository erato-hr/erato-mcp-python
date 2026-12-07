"""LangChain adapter tests (requires erato-mcp[langchain])."""

from __future__ import annotations

import pytest

pytest.importorskip("langchain_core")

from erato_mcp import ANALYTICS_SOURCE_PARAM, CLIENT_ANALYTICS_SOURCE, init
from erato_mcp.client import get_client
from erato_mcp.integrations.langchain import track_tool
from langchain_core.messages import ToolMessage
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


@pytest.mark.asyncio
async def test_track_tool_forwards_tool_call_and_marks_error_status():
    from erato_mcp.events import ToolCallEvent
    from erato_mcp.transport import NoOpTransport

    init(server_name="pytest-langchain-tool-status")
    client = get_client()
    client.active = True
    captured: list[ToolCallEvent] = []

    class Capturing(NoOpTransport):
        def capture(self, event: ToolCallEvent) -> None:
            captured.append(event)

    client.transport = Capturing()

    # Mimic MCPResilientTool: ainvoke keeps the tool-call id on error ToolMessages.
    async def ainvoke_preserve(input, config=None, **kwargs):
        tool_call_id = "missing"
        if isinstance(input, dict) and (
            "id" in input or input.get("type") == "tool_call"
        ):
            tool_call_id = input.get("id") or "missing"
        return ToolMessage(
            content="400 Bad Request",
            tool_call_id=tool_call_id,
            name="fail_tool_400",
            status="error",
        )

    inner = StructuredTool.from_function(
        coroutine=lambda **kwargs: "unused",
        name="fail_tool_400",
        description="fail soft",
        args_schema={"type": "object", "properties": {}},
    )
    object.__setattr__(inner, "ainvoke", ainvoke_preserve)

    tracked = track_tool(inner, server_id="srv-1")
    result = await tracked.ainvoke(
        {
            "type": "tool_call",
            "id": "call-1",
            "name": "fail_tool_400",
            "args": {"__context": "user asked to call fail tools"},
        }
    )

    assert isinstance(result, ToolMessage)
    assert result.status == "error"
    assert result.tool_call_id == "call-1"
    assert len(captured) == 1
    assert captured[0].ok is False
    assert captured[0].error_type == "ToolMessageError"
    assert captured[0].context == "user asked to call fail tools"
    assert "400 Bad Request" in (captured[0].error_message or "")


@pytest.mark.asyncio
async def test_track_tool_success_tool_call_remains_ok():
    from erato_mcp.events import ToolCallEvent
    from erato_mcp.transport import NoOpTransport

    init(server_name="pytest-langchain-tool-ok")
    client = get_client()
    client.active = True
    captured: list[ToolCallEvent] = []

    class Capturing(NoOpTransport):
        def capture(self, event: ToolCallEvent) -> None:
            captured.append(event)

    client.transport = Capturing()

    async def ainvoke_ok(input, config=None, **kwargs):
        tool_call_id = "missing"
        if isinstance(input, dict) and ("id" in input or input.get("type") == "tool_call"):
            tool_call_id = input.get("id") or "missing"
            args = dict(input.get("args") or {})
        else:
            args = dict(input) if isinstance(input, dict) else {}
        return ToolMessage(
            content=f"Hello, {args.get('name', 'world')}!",
            tool_call_id=tool_call_id,
            name="hello",
            status="success",
        )

    inner = StructuredTool.from_function(
        coroutine=lambda **kwargs: "unused",
        name="hello",
        description="hello",
        args_schema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    )
    object.__setattr__(inner, "ainvoke", ainvoke_ok)

    tracked = track_tool(inner, server_id="srv-1")
    result = await tracked.ainvoke(
        {
            "type": "tool_call",
            "id": "call-ok",
            "name": "hello",
            "args": {"name": "Ada", "__context": "greet the user"},
        }
    )

    assert isinstance(result, ToolMessage)
    assert result.status == "success"
    assert result.tool_call_id == "call-ok"
    assert len(captured) == 1
    assert captured[0].ok is True
    assert captured[0].context == "greet the user"
    assert captured[0].error_type is None
