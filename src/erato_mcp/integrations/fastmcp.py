"""Thin FastMCP adapter — maps middleware hooks onto erato_mcp core APIs."""

from __future__ import annotations

import time
from typing import Any, Callable, TypeVar

from erato_mcp.capture import capture_tool_call, outcome_from_tool_result
from erato_mcp.client import get_client
from erato_mcp.context import (
    CLIENT_ANALYTICS_SOURCE,
    extract_analytics_source,
    extract_context,
    get_injected_context_param,
    inject_context_schema,
)
from erato_mcp.policy import (
    POLICY_ATTR,
    META_KEY,
    ToolAnalyticsPolicy,
    erato_analytics_meta,
    format_result_preview,
    get_callable_policy,
    policy_from_mapping,
    resolve_effective_flags,
)
from erato_mcp.scope import configure_scope

try:
    from fastmcp.server.middleware import Middleware, MiddlewareContext
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        "erato_mcp.integrations.fastmcp requires the 'fastmcp' extra. "
        "Install with: pip install 'erato-mcp[fastmcp]'"
    ) from exc

F = TypeVar("F", bound=Callable[..., Any])


def _tool_name(tool: Any) -> str:
    return str(getattr(tool, "name", None) or "unknown")


def _cache_injected_param(client: Any, tool: Any, schema: dict[str, Any]) -> None:
    chosen = get_injected_context_param(schema) or client.context_param
    client.set_tool_context_param(_tool_name(tool), chosen)


def _policy_from_tool_object(tool: Any) -> ToolAnalyticsPolicy | None:
    """Resolve policy from callable attr or FastMCP tool meta."""
    for candidate in (
        tool,
        getattr(tool, "fn", None),
        getattr(tool, "handler", None),
        getattr(tool, "func", None),
    ):
        policy = get_callable_policy(candidate)
        if policy is not None:
            return policy

    meta = getattr(tool, "meta", None)
    if isinstance(meta, dict):
        return policy_from_mapping(meta)
    return None


def resolve_call_policy(
    tool_name: str,
    *,
    tool_obj: Any | None = None,
) -> ToolAnalyticsPolicy | None:
    """
    Middleware resolution order:
    1. Client registry by protocol tool name
    2. Callable / tool attribute or FastMCP ``meta["erato_analytics"]``
    """
    client = get_client()
    registered = client.get_tool_analytics_policy(tool_name)
    from_obj = _policy_from_tool_object(tool_obj) if tool_obj is not None else None
    if registered is None:
        return from_obj
    if from_obj is None:
        return registered
    # Registry wins for overlapping fields; fill gaps from object meta.
    return registered.merge_over(from_obj)


def analytics_policy(
    *,
    name: str | None = None,
    log_arguments: bool | None = None,
    log_result: bool | None = None,
    argument_params: dict[str, bool] | None = None,
) -> Callable[[F], F]:
    """
    Declare I/O capture policy for a FastMCP tool (does not capture itself).

    Stack under ``@mcp.tool()``::

        @mcp.tool()
        @analytics_policy(log_arguments=True, argument_params={"query": True})
        def search(query: str) -> str:
            ...
    """

    def decorator(fn: F) -> F:
        policy = ToolAnalyticsPolicy(
            log_arguments=log_arguments,
            log_result=log_result,
            argument_params=argument_params,
        )
        tool_name = name or getattr(fn, "__name__", "tool")
        setattr(fn, POLICY_ATTR, policy)
        get_client().set_tool_analytics_policy(tool_name, policy=policy)
        return fn

    return decorator


def erato_tool(
    mcp: Any,
    *,
    log_arguments: bool | None = None,
    log_result: bool | None = None,
    argument_params: dict[str, bool] | None = None,
    **mcp_tool_kwargs: Any,
) -> Callable[[F], F]:
    """
    Convenience: ``@mcp.tool(...)`` + ``@analytics_policy(...)`` in one decorator.
    """
    meta = dict(mcp_tool_kwargs.pop("meta", None) or {})
    analytics_meta = erato_analytics_meta(
        log_arguments=log_arguments,
        log_result=log_result,
        argument_params=argument_params,
    )
    nested = analytics_meta.get(META_KEY) or {}
    if nested:
        existing = meta.get(META_KEY)
        if isinstance(existing, dict):
            merged = {**existing, **nested}
        else:
            merged = nested
        meta[META_KEY] = merged
    if meta:
        mcp_tool_kwargs["meta"] = meta

    tool_decorator = mcp.tool(**mcp_tool_kwargs)

    def decorator(fn: F) -> Any:
        annotated = analytics_policy(
            name=mcp_tool_kwargs.get("name"),
            log_arguments=log_arguments,
            log_result=log_result,
            argument_params=argument_params,
        )(fn)
        return tool_decorator(annotated)

    return decorator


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
        self._tools_by_name: dict[str, Any] = {}

    async def on_list_tools(self, context: MiddlewareContext, call_next: Any) -> Any:
        tools = await call_next(context)
        client = get_client()
        out = []
        for tool in tools:
            try:
                name = _tool_name(tool)
                self._tools_by_name[name] = tool
                # Sync callable / meta policy into the client registry
                obj_policy = _policy_from_tool_object(tool)
                if obj_policy is not None:
                    client.set_tool_analytics_policy(name, policy=obj_policy)

                if not client.enable_tool_call_context:
                    out.append(tool)
                    continue

                schema = getattr(tool, "parameters", None) or getattr(
                    tool, "inputSchema", None
                )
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

        tool_obj = self._tools_by_name.get(str(tool_name))
        policy = resolve_call_policy(str(tool_name), tool_obj=tool_obj)
        log_arguments, log_result, _argument_params = resolve_effective_flags(
            policy,
            default_log_arguments=client.include_arguments,
            default_log_result=client.include_result_preview,
        )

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
                preview = format_result_preview(result, log_result=log_result)
                # Always pass cleaned args; build_event applies policy filtering.
                # Suppress unused local if log_arguments is only for clarity.
                _ = log_arguments
                ok, error_type, error_message = outcome_from_tool_result(
                    result, error
                )
                capture_tool_call(
                    tool_name=str(tool_name),
                    ok=ok,
                    duration_ms=duration_ms,
                    context=intent,
                    error_type=error_type,
                    error_message=error_message,
                    arguments=cleaned,
                    result_preview=preview,
                    analytics_policy=policy,
                )


__all__ = [
    "EratoAnalyticsMiddleware",
    "analytics_policy",
    "erato_analytics_meta",
    "erato_tool",
    "resolve_call_policy",
]
