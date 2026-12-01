"""Stable framework-agnostic public surface."""

from erato_mcp.capture import capture_tool_call, tool_call
from erato_mcp.client import EratoDSNError, flush, get_client, init, shutdown
from erato_mcp.context import (
    CONTEXT_PARAM_SCHEMA_KEY,
    DEFAULT_CONTEXT_DESCRIPTION,
    DEFAULT_CONTEXT_PARAM,
    choose_context_param,
    extract_context,
    get_injected_context_param,
    inject_context_schema,
)
from erato_mcp.scope import clear_isolation_scope, configure_scope, get_scope, push_scope
from erato_mcp.wrap import track, wrap_callable

__all__ = [
    "CONTEXT_PARAM_SCHEMA_KEY",
    "DEFAULT_CONTEXT_DESCRIPTION",
    "DEFAULT_CONTEXT_PARAM",
    "EratoDSNError",
    "capture_tool_call",
    "choose_context_param",
    "clear_isolation_scope",
    "configure_scope",
    "extract_context",
    "flush",
    "get_client",
    "get_injected_context_param",
    "get_scope",
    "init",
    "inject_context_schema",
    "push_scope",
    "shutdown",
    "tool_call",
    "track",
    "wrap_callable",
]
