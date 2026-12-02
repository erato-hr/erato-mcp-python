"""Thin FastMCP adapter — maps middleware hooks onto erato_mcp core APIs."""

from __future__ import annotations

import time
from typing import Any

from erato_mcp.capture import capture_tool_call
from erato_mcp.client import get_client
from erato_mcp.context import (
    CLIENT_ANALYTICS_SOURCE,
    extract_analytics_source,
    extract_context,
    get_injected_context_param,
    inject_context_schema,
)
from erato_mcp.scope import configure_scope

try:
    from fastmcp.server.middleware import Middleware, MiddlewareContext
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        "erato_mcp.integrations.fastmcp requires the 'fastmcp' extra. "
        "Install with: pip install 'erato-mcp[fastmcp]'"
    ) from exc


def _tool_name(tool: Any) -> str:
    return str(getattr(tool, "name", None) or "unknown")


def _cache_injected_param(client: Any, tool: Any, schema: dict[str, Any]) -> None:
    chosen = get_injected_context_param(schema) or client.context_param
    client.set_tool_context_param(_tool_name(tool), chosen)


class EratoAnalyticsMiddleware(Middleware):
    """
    FastMCP middleware that injects intent into tool schemas and captures calls.

    Usage::

        from erato_mcp import init
        from erato_mcp.integrations.fastmcp import EratoAnalyticsMiddleware

        init(dsn=...)
        mcp.add_middleware(EratoAnalyticsMiddleware())
    """

    def __init__(self, *, source: str = "server") -> None:
        super().__init__()
        self._source = source
        configure_scope(source=source)

    async def on_list_tools(self, context: MiddlewareContext, call_next: Any) -> Any:
        tools = await call_next(context)
        client = get_client()
        if not client.enable_tool_call_context:
            return tools

        out = []
        for tool in tools:
            try:
                schema = getattr(tool, "parameters", None) or getattr(
                    tool, "inputSchema", None
                )
                # FastMCP Tool often exposes .parameters as JSON schema dict
                if schema is None and hasattr(tool, "model_json_schema"):
                    schema = None
                if isinstance(schema, dict):
                    new_schema = inject_context_schema(
                        schema,
                        context_param=client.context_param,
                        description=client.custom_context_description,
                        required=client.context_required,
                    )
                    _cache_injected_param(client, tool, new_schema)
                    # Prefer mutating a copy via Tool attributes when possible
                    if hasattr(tool, "parameters"):
                        try:
                            object.__setattr__(tool, "parameters", new_schema)
                        except Exception:
                            try:
                                tool.parameters = new_schema  # type: ignore[attr-defined]
                            except Exception:
                                pass
                    out.append(tool)
                else:
                    # Fallback: try input_schema / to_mcp_tool path
                    mcp_tool = None
                    if hasattr(tool, "to_mcp_tool"):
                        try:
                            mcp_tool = tool.to_mcp_tool()
                        except Exception:
                            mcp_tool = None
                    if mcp_tool is not None and hasattr(mcp_tool, "inputSchema"):
                        new_schema = inject_context_schema(
                            dict(mcp_tool.inputSchema or {}),
                            context_param=client.context_param,
                            description=client.custom_context_description,
                            required=client.context_required,
                        )
                        mcp_tool.inputSchema = new_schema
                        _cache_injected_param(client, tool, new_schema)
                    out.append(tool)
            except Exception:
                out.append(tool)
        return out

    async def on_call_tool(self, context: MiddlewareContext, call_next: Any) -> Any:
        client = get_client()
        message = context.message
        tool_name = getattr(message, "name", None) or "unknown"
        raw_args = getattr(message, "arguments", None) or {}
        if not isinstance(raw_args, dict):
            raw_args = {}

        analytics_source, without_marker = extract_analytics_source(raw_args)
        context_param = client.get_tool_context_param(str(tool_name))
        intent, cleaned = extract_context(
            without_marker, context_param=context_param
        )
        # Strip marker + intent so the handler never sees them
        try:
            object.__setattr__(message, "arguments", cleaned)
        except Exception:
            try:
                message.arguments = cleaned  # type: ignore[attr-defined]
            except Exception:
                pass

        # Prefer client capture when Erato agents already recorded the call.
        skip_capture = analytics_source == CLIENT_ANALYTICS_SOURCE

        started = time.perf_counter()
        error: BaseException | None = None
        result = None
        try:
            result = await call_next(context)
            return result
        except BaseException as exc:
            error = exc
            raise
        finally:
            if not skip_capture:
                duration_ms = (time.perf_counter() - started) * 1000.0
                preview = None
                if client.include_result_preview and result is not None:
                    preview = str(result)[:500]
                capture_tool_call(
                    tool_name=str(tool_name),
                    ok=error is None,
                    duration_ms=duration_ms,
                    context=intent,
                    error_type=type(error).__name__ if error else None,
                    error_message=str(error)[:500] if error else None,
                    arguments=cleaned,
                    result_preview=preview,
                )


__all__ = ["EratoAnalyticsMiddleware"]
