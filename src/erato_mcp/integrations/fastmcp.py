"""Thin FastMCP adapter — maps middleware hooks onto erato_mcp core APIs."""

from __future__ import annotations

import time
from typing import Any

from erato_mcp.capture import capture_tool_call
from erato_mcp.client import get_client
from erato_mcp.context import extract_context, inject_context_schema
from erato_mcp.scope import configure_scope

try:
    from fastmcp.server.middleware import Middleware, MiddlewareContext
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        "erato_mcp.integrations.fastmcp requires the 'fastmcp' extra. "
        "Install with: pip install 'erato-mcp[fastmcp]'"
    ) from exc


class EratoAnalyticsMiddleware(Middleware):
    """
    FastMCP middleware that injects ``context`` into tool schemas and captures calls.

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
                        mcp_tool.inputSchema = inject_context_schema(
                            dict(mcp_tool.inputSchema or {}),
                            context_param=client.context_param,
                            description=client.custom_context_description,
                            required=client.context_required,
                        )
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

        intent, cleaned = extract_context(
            raw_args, context_param=client.context_param
        )
        # Strip context from the message so the handler never sees it
        try:
            object.__setattr__(message, "arguments", cleaned)
        except Exception:
            try:
                message.arguments = cleaned  # type: ignore[attr-defined]
            except Exception:
                pass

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
