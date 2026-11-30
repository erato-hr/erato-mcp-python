"""FastMCP adapter tests (requires erato-mcp[fastmcp])."""

from __future__ import annotations

import pytest

pytest.importorskip("fastmcp")

import asyncio

from erato_mcp import init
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
        assert "context" in schema["properties"]
        assert "context" in schema.get("required", [])
        result = await c.call_tool(
            "echo", {"text": "hi", "context": "unit test intent"}
        )
        assert not result.is_error

    assert len(captured) == 1
    assert captured[0].context == "unit test intent"
    assert captured[0].ok is True
    assert captured[0].tool_name == "echo"
