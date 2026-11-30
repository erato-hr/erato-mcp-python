"""Erato MCP analytics SDK — framework-agnostic core."""

from erato_mcp.api import (
    CONTEXT_PARAM_SCHEMA_KEY,
    DEFAULT_CONTEXT_DESCRIPTION,
    DEFAULT_CONTEXT_PARAM,
    capture_tool_call,
    choose_context_param,
    clear_isolation_scope,
    configure_scope,
    extract_context,
    flush,
    get_client,
    get_injected_context_param,
    get_scope,
    init,
    inject_context_schema,
    push_scope,
    shutdown,
    tool_call,
    track,
    wrap_callable,
)

__version__ = "0.1.0"

__all__ = [
    "CONTEXT_PARAM_SCHEMA_KEY",
    "DEFAULT_CONTEXT_DESCRIPTION",
    "DEFAULT_CONTEXT_PARAM",
    "__version__",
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
