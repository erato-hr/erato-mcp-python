"""Framework-free callable wrappers."""

from __future__ import annotations

import functools
import inspect
from typing import Any, Callable, TypeVar

from erato_mcp.capture import tool_call
from erato_mcp.client import get_client
from erato_mcp.context import extract_context

F = TypeVar("F", bound=Callable[..., Any])


def wrap_callable(
    name: str | None = None,
    *,
    tool_name: str | None = None,
    **_opts: Any,
) -> Callable[[F], F]:
    """
    Decorator/wrapper that captures analytics around any sync or async callable.

    Extracts and strips the configured ``context`` kwarg before calling ``fn``.
    """

    def decorator(fn: F) -> F:
        resolved_name = tool_name or name or getattr(fn, "__name__", "tool")

        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                client = get_client()
                context, cleaned = extract_context(
                    kwargs, context_param=client.context_param
                )
                async with tool_call(
                    resolved_name, arguments=cleaned, context=context, auto_extract=False
                ) as span:
                    result = await fn(*args, **cleaned)
                    span.set_result_preview(result)
                    return result

            return async_wrapper  # type: ignore[return-value]

        @functools.wraps(fn)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            client = get_client()
            context, cleaned = extract_context(
                kwargs, context_param=client.context_param
            )
            with tool_call(
                resolved_name, arguments=cleaned, context=context, auto_extract=False
            ) as span:
                result = fn(*args, **cleaned)
                span.set_result_preview(result)
                return result

        return sync_wrapper  # type: ignore[return-value]

    return decorator


def track(fn: F | None = None, *, name: str | None = None) -> Any:
    """``@track`` or ``@track(name=...)`` decorator."""
    if fn is not None and callable(fn) and name is None:
        return wrap_callable()(fn)
    return wrap_callable(name=name)
