"""Framework-free callable wrappers."""

from __future__ import annotations

import functools
import inspect
from typing import Any, Callable, TypeVar

from erato_mcp.capture import tool_call
from erato_mcp.client import get_client
from erato_mcp.context import choose_context_param, extract_context
from erato_mcp.policy import POLICY_ATTR, ToolAnalyticsPolicy

F = TypeVar("F", bound=Callable[..., Any])


def _resolve_context_param_for_fn(fn: Callable[..., Any], preferred: str) -> str:
    """Pick an intent kwarg name that does not collide with ``fn``'s real parameters."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return preferred
    return choose_context_param(params, preferred)


def wrap_callable(
    name: str | None = None,
    *,
    tool_name: str | None = None,
    log_arguments: bool | None = None,
    log_result: bool | None = None,
    argument_params: dict[str, bool] | None = None,
    analytics_policy: ToolAnalyticsPolicy | None = None,
    **_opts: Any,
) -> Callable[[F], F]:
    """
    Decorator/wrapper that captures analytics around any sync or async callable.

    Extracts and strips the configured intent kwarg before calling ``fn``.
    If that name is already a real parameter of ``fn``, a free variation is used.

    Optional I/O policy kwargs (``log_arguments``, ``log_result``,
    ``argument_params``) override process defaults for this callable only.
    """

    def decorator(fn: F) -> F:
        resolved_name = tool_name or name or getattr(fn, "__name__", "tool")
        policy = analytics_policy or ToolAnalyticsPolicy(
            log_arguments=log_arguments,
            log_result=log_result,
            argument_params=argument_params,
        )
        if (
            policy.log_arguments is not None
            or policy.log_result is not None
            or policy.argument_params is not None
        ):
            get_client().set_tool_analytics_policy(resolved_name, policy=policy)
            setattr(fn, POLICY_ATTR, policy)

        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                client = get_client()
                context_param = _resolve_context_param_for_fn(fn, client.context_param)
                context, cleaned = extract_context(
                    kwargs, context_param=context_param
                )
                async with tool_call(
                    resolved_name,
                    arguments=cleaned,
                    context=context,
                    auto_extract=False,
                    analytics_policy=policy,
                ) as span:
                    result = await fn(*args, **cleaned)
                    span.set_result_preview(result)
                    return result

            setattr(async_wrapper, POLICY_ATTR, getattr(fn, POLICY_ATTR, policy))
            return async_wrapper  # type: ignore[return-value]

        @functools.wraps(fn)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            client = get_client()
            context_param = _resolve_context_param_for_fn(fn, client.context_param)
            context, cleaned = extract_context(
                kwargs, context_param=context_param
            )
            with tool_call(
                resolved_name,
                arguments=cleaned,
                context=context,
                auto_extract=False,
                analytics_policy=policy,
            ) as span:
                result = fn(*args, **cleaned)
                span.set_result_preview(result)
                return result

        setattr(sync_wrapper, POLICY_ATTR, getattr(fn, POLICY_ATTR, policy))
        return sync_wrapper  # type: ignore[return-value]

    return decorator


def track(
    fn: F | None = None,
    *,
    name: str | None = None,
    log_arguments: bool | None = None,
    log_result: bool | None = None,
    argument_params: dict[str, bool] | None = None,
) -> Any:
    """``@track`` or ``@track(name=..., log_arguments=...)`` decorator."""
    kwargs = {
        "name": name,
        "log_arguments": log_arguments,
        "log_result": log_result,
        "argument_params": argument_params,
    }
    if fn is not None and callable(fn) and name is None and log_arguments is None and log_result is None and argument_params is None:
        return wrap_callable()(fn)
    if fn is not None and callable(fn):
        return wrap_callable(**kwargs)(fn)
    return wrap_callable(**kwargs)
