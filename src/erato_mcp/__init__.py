"""Erato MCP analytics SDK — framework-agnostic core."""

from erato_mcp.api import (
    capture_tool_call,
    configure_scope,
    extract_context,
    flush,
    get_injected_context_param,
    inject_context_schema,
    shutdown,
    tool_call,
    track,
    wrap_callable,
)
from erato_mcp.client import EratoDSNError, init

__version__ = "0.1.1"

__all__ = [
    "__version__",
    "EratoDSNError",
    "capture_tool_call",
    "configure_scope",
    "extract_context",
    "flush",
    "get_injected_context_param",
    "init",
    "inject_context_schema",
    "shutdown",
    "tool_call",
    "track",
    "wrap_callable",
]
