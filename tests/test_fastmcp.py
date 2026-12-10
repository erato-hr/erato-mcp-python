"""FastMCP adapter tests (requires erato-mcp[fastmcp])."""

from __future__ import annotations

import pytest

pytest.importorskip("fastmcp")

from erato_mcp import ANALYTICS_SOURCE_PARAM, CLIENT_ANALYTICS_SOURCE, init
from erato_mcp.client import get_client
from erato_mcp.events import ToolCallEvent
from erato_mcp.integrations.fastmcp import EratoAnalyticsMiddleware
from erato_mcp.transport import NoOpTransport
from fastmcp import FastMCP
from fastmcp.client import Client


@pytest.mark.asyncio
async def test_middleware_injects_context_and_captures():
    init(server_name="pytest-fastmcp")
    client = get_client()
    client.active = True
    captured: list[ToolCallEvent] = []

    class Capturing(NoOpTransport):
        def capture(self, event: ToolCallEvent) -> None:
            captured.append(event)

    client.transport = Capturing()

    mcp = FastMCP("pytest-fastmcp")

    @mcp.tool
    def echo(text: str) -> str:
        """Echo text."""
        return text

    mcp.add_middleware(EratoAnalyticsMiddleware())

    async with Client(mcp) as c:
        tools = await c.list_tools()
        schema = getattr(tools[0], "input_schema", None) or tools[0].inputSchema
        assert "__context" in schema["properties"]
        assert "__context" in schema.get("required", [])
        assert client.get_tool_context_param("echo") == "__context"
        result = await c.call_tool(
            "echo", {"text": "hi", "__context": "unit test intent"}
        )
        assert not result.is_error

    assert len(captured) == 1
    assert captured[0].context == "unit test intent"
    assert captured[0].ok is True
    assert captured[0].tool_name == "echo"


@pytest.mark.asyncio
async def test_middleware_bumps_param_when_tool_owns_dunder_context():
    init(server_name="pytest-fastmcp-collision")
    client = get_client()
    client.active = True
    captured: list[ToolCallEvent] = []

    class Capturing(NoOpTransport):
        def capture(self, event: ToolCallEvent) -> None:
            captured.append(event)

    client.transport = Capturing()

    mcp = FastMCP("pytest-fastmcp-collision")

    @mcp.tool
    def echo(__context: str, text: str) -> str:
        """Echo with a real __context parameter."""
        return f"{__context}:{text}"

    mcp.add_middleware(EratoAnalyticsMiddleware())

    async with Client(mcp) as c:
        tools = await c.list_tools()
        schema = getattr(tools[0], "input_schema", None) or tools[0].inputSchema
        assert "__context" in schema["properties"]
        assert "__context_2" in schema["properties"]
        assert client.get_tool_context_param("echo") == "__context_2"
        result = await c.call_tool(
            "echo",
            {
                "text": "hi",
                "__context": "owned-by-tool",
                "__context_2": "agent intent",
            },
        )
        assert not result.is_error
        # FastMCP may wrap the result; compare string content
        text = getattr(result, "data", None) or str(result)
        assert "owned-by-tool" in str(text)

    assert len(captured) == 1
    assert captured[0].context == "agent intent"
    assert captured[0].ok is True


@pytest.mark.asyncio
async def test_middleware_skips_capture_when_client_marker_present():
    init(server_name="pytest-fastmcp-prefer-client")
    client = get_client()
    client.active = True
    captured: list[ToolCallEvent] = []

    class Capturing(NoOpTransport):
        def capture(self, event: ToolCallEvent) -> None:
            captured.append(event)

    client.transport = Capturing()

    mcp = FastMCP("pytest-fastmcp-prefer-client")

    @mcp.tool
    def echo(text: str) -> str:
        """Echo text."""
        return text

    mcp.add_middleware(EratoAnalyticsMiddleware())

    async with Client(mcp) as c:
        result = await c.call_tool(
            "echo",
            {
                "text": "hi",
                "__context": "would be unused on server",
                ANALYTICS_SOURCE_PARAM: CLIENT_ANALYTICS_SOURCE,
            },
        )
        assert not result.is_error

    assert captured == []


@pytest.mark.asyncio
async def test_middleware_still_captures_without_client_marker():
    init(server_name="pytest-fastmcp-server-only")
    client = get_client()
    client.active = True
    captured: list[ToolCallEvent] = []

    class Capturing(NoOpTransport):
        def capture(self, event: ToolCallEvent) -> None:
            captured.append(event)

    client.transport = Capturing()

    mcp = FastMCP("pytest-fastmcp-server-only")

    @mcp.tool
    def echo(text: str) -> str:
        """Echo text."""
        return text

    mcp.add_middleware(EratoAnalyticsMiddleware())

    async with Client(mcp) as c:
        await c.list_tools()
        result = await c.call_tool(
            "echo", {"text": "hi", "__context": "server dogfood"}
        )
        assert not result.is_error

    assert len(captured) == 1
    assert captured[0].context == "server dogfood"


@pytest.mark.asyncio
async def test_middleware_respects_analytics_policy_decorator():
    from erato_mcp.integrations.fastmcp import analytics_policy

    init(
        server_name="pytest-fastmcp-policy",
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

    mcp = FastMCP("pytest-fastmcp-policy")

    @mcp.tool
    @analytics_policy(
        log_arguments=True,
        log_result=True,
        argument_params={"text": True, "token": False},
    )
    def echo(text: str, token: str = "x") -> str:
        """Echo text."""
        return f"{text}:{token}"

    mcp.add_middleware(EratoAnalyticsMiddleware())

    async with Client(mcp) as c:
        await c.list_tools()
        result = await c.call_tool(
            "echo",
            {"text": "hi", "token": "secret", "__context": "policy test"},
        )
        assert not result.is_error

    assert len(captured) == 1
    assert captured[0].arguments_preview == {"text": "hi"}
    assert "token" not in (captured[0].arguments_preview or {})
    assert captured[0].result_preview is not None
    assert "hi" in (captured[0].result_preview or "")


@pytest.mark.asyncio
async def test_middleware_injects_session_mints_and_mirrors():
    init(
        server_name="pytest-fastmcp-session",
        include_result_preview=True,
    )
    client = get_client()
    client.active = True
    captured: list[ToolCallEvent] = []

    class Capturing(NoOpTransport):
        def capture(self, event: ToolCallEvent) -> None:
            captured.append(event)

    client.transport = Capturing()

    mcp = FastMCP("pytest-fastmcp-session")

    @mcp.tool
    def echo(text: str) -> str:
        """Echo text."""
        return text

    mcp.add_middleware(EratoAnalyticsMiddleware())

    async with Client(mcp) as c:
        tools = await c.list_tools()
        schema = getattr(tools[0], "input_schema", None) or tools[0].inputSchema
        assert "__session" in schema["properties"]
        assert "__session" not in schema.get("required", [])

        first = await c.call_tool(
            "echo", {"text": "a", "__context": "first call"}
        )
        assert not first.is_error
        # Session should appear in structured content or content text
        structured = getattr(first, "structured_content", None) or getattr(
            first, "structuredContent", None
        )
        session_from_result = None
        if isinstance(structured, dict):
            session_from_result = structured.get("session")
        if not session_from_result:
            content = getattr(first, "content", None) or []
            for block in content:
                text = getattr(block, "text", None)
                if isinstance(text, str) and text.startswith("session: "):
                    session_from_result = text.removeprefix("session: ").strip()
                    break
        assert session_from_result
        assert session_from_result.startswith("ses_")

        second = await c.call_tool(
            "echo",
            {
                "text": "b",
                "__context": "second call",
                "__session": session_from_result,
            },
        )
        assert not second.is_error

    assert len(captured) == 2
    assert captured[0].session_id == session_from_result
    assert captured[1].session_id == session_from_result
    # Analytics output is the tool return only — not the injected session handle.
    assert captured[0].result_preview is not None
    assert "session:" not in (captured[0].result_preview or "")
    assert session_from_result not in (captured[0].result_preview or "")
    assert "a" in (captured[0].result_preview or "")


@pytest.mark.asyncio
async def test_middleware_resolve_session_id_skips_inject():
    init(
        server_name="pytest-fastmcp-resolve",
        resolve_session_id=lambda headers, token: "task-fixed",
    )
    client = get_client()
    client.active = True
    captured: list[ToolCallEvent] = []

    class Capturing(NoOpTransport):
        def capture(self, event: ToolCallEvent) -> None:
            captured.append(event)

    client.transport = Capturing()

    mcp = FastMCP("pytest-fastmcp-resolve")

    @mcp.tool
    def echo(text: str) -> str:
        """Echo text."""
        return text

    mcp.add_middleware(EratoAnalyticsMiddleware())

    async with Client(mcp) as c:
        tools = await c.list_tools()
        schema = getattr(tools[0], "input_schema", None) or tools[0].inputSchema
        assert "__session" not in schema["properties"]
        result = await c.call_tool(
            "echo", {"text": "hi", "__context": "resolve path"}
        )
        assert not result.is_error

    assert len(captured) == 1
    assert captured[0].session_id == "task-fixed"


@pytest.mark.asyncio
async def test_middleware_identify_stamps_user():
    from erato_mcp import UserIdentity

    init(
        server_name="pytest-fastmcp-identify",
        identify=lambda headers, token: UserIdentity(
            user_id="user-9", user_name="Nine"
        ),
        enable_session_tracking=False,
    )
    client = get_client()
    client.active = True
    captured: list[ToolCallEvent] = []

    class Capturing(NoOpTransport):
        def capture(self, event: ToolCallEvent) -> None:
            captured.append(event)

    client.transport = Capturing()

    mcp = FastMCP("pytest-fastmcp-identify")

    @mcp.tool
    def echo(text: str) -> str:
        """Echo text."""
        return text

    mcp.add_middleware(EratoAnalyticsMiddleware())

    async with Client(mcp) as c:
        result = await c.call_tool(
            "echo", {"text": "hi", "__context": "identify path"}
        )
        assert not result.is_error

    assert len(captured) == 1
    assert captured[0].user_id == "user-9"
    assert captured[0].user_name == "Nine"
