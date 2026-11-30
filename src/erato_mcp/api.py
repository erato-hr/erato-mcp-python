"""Stable framework-agnostic public surface."""

from erato_mcp.capture import capture_tool_call, tool_call
from erato_mcp.client import flush, get_client, init, shutdown
from erato_mcp.context import (
    DEFAULT_CONTEXT_DESCRIPTION,
    DEFAULT_CONTEXT_PARAM,
    extract_context,
    inject_context_schema,
)
from erato_mcp.scope import clear_isolation_scope, configure_scope, get_scope, push_scope
from erato_mcp.wrap import track, wrap_callable

__all__ = [
    "DEFAULT_CONTEXT_DESCRIPTION",
    "DEFAULT_CONTEXT_PARAM",
    "capture_tool_call",
    "clear_isolation_scope",
    "configure_scope",
    "extract_context",
    "flush",
    "get_client",
    "get_scope",
    "init",
    "inject_context_schema",
    "push_scope",
    "shutdown",
    "tool_call",
    "track",
    "wrap_callable",
]
