"""Capture helpers and ``tool_call`` context manager."""

from __future__ import annotations

import time
from types import TracebackType
from typing import Any

from erato_mcp.client import get_client
from erato_mcp.context import extract_context
from erato_mcp.events import ToolCallEvent
from erato_mcp.policy import ToolAnalyticsPolicy
from erato_mcp.scope import Scope, get_scope


def capture_tool_call(
    *,
    tool_name: str,
    ok: bool,
    duration_ms: float,
    context: str | None = None,
    error_type: str | None = None,
    error_message: str | None = None,
    arguments: dict[str, Any] | None = None,
    result_preview: str | None = None,
    scope_override: Scope | None = None,
    analytics_policy: ToolAnalyticsPolicy | None = None,
) -> None:
    """Build and enqueue a completed tool-call event."""
    client = get_client()
    event = client.build_event(
        tool_name=tool_name,
        ok=ok,
        duration_ms=duration_ms,
        context=context,
        error_type=error_type,
        error_message=error_message,
        arguments=arguments,
        result_preview=result_preview,
        scope_override=scope_override,
        analytics_policy=analytics_policy,
    )
    client.capture_event(event)


class ToolCallSpan:
    """Mutable span returned by ``tool_call``."""

    def __init__(
        self,
        *,
        tool_name: str,
        arguments: dict[str, Any] | None,
        context: str | None,
        auto_extract: bool,
        scope_override: Scope | None,
        analytics_policy: ToolAnalyticsPolicy | None = None,
    ) -> None:
        self.tool_name = tool_name
        self.arguments = dict(arguments or {})
        self.context = context
        self._auto_extract = auto_extract
        self._scope_override = scope_override
        self._analytics_policy = analytics_policy
        self._result_preview: str | None = None
        self._start = time.perf_counter()
        self._finished = False

        if self._auto_extract and self.context is None:
            client = get_client()
            ctx, cleaned = extract_context(
                self.arguments, context_param=client.context_param
            )
            self.context = ctx
            self.arguments = cleaned

    def set_result_preview(self, result: Any) -> None:
        if result is None:
            return
        text = result if isinstance(result, str) else str(result)
        self._result_preview = text[:500]

    def finish(
        self,
        *,
        ok: bool = True,
        error: BaseException | None = None,
    ) -> ToolCallEvent | None:
        if self._finished:
            return None
        self._finished = True
        duration_ms = (time.perf_counter() - self._start) * 1000.0
        error_type = None
        error_message = None
        if error is not None:
            ok = False
            error_type = type(error).__name__
            error_message = str(error)[:500]
        client = get_client()
        event = client.build_event(
            tool_name=self.tool_name,
            ok=ok,
            duration_ms=duration_ms,
            context=self.context,
            error_type=error_type,
            error_message=error_message,
            arguments=self.arguments,
            result_preview=self._result_preview,
            scope_override=self._scope_override or get_scope(),
            analytics_policy=self._analytics_policy,
        )
        client.capture_event(event)
        return event


class tool_call:
    """
    Context manager that times a tool invocation and captures an analytics event.

    Example::

        context, args = extract_context(params["arguments"])
        with tool_call(name="search", arguments=args, context=context) as span:
            result = await handler(**args)
            span.set_result_preview(result)
    """

    def __init__(
        self,
        name: str,
        *,
        arguments: dict[str, Any] | None = None,
        context: str | None = None,
        auto_extract: bool = True,
        scope_override: Scope | None = None,
        analytics_policy: ToolAnalyticsPolicy | None = None,
    ) -> None:
        self._span = ToolCallSpan(
            tool_name=name,
            arguments=arguments,
            context=context,
            auto_extract=auto_extract,
            scope_override=scope_override,
            analytics_policy=analytics_policy,
        )

    def __enter__(self) -> ToolCallSpan:
        return self._span

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> bool:
        self._span.finish(ok=exc is None, error=exc)
        return False

    async def __aenter__(self) -> ToolCallSpan:
        return self._span

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> bool:
        self._span.finish(ok=exc is None, error=exc)
        return False
