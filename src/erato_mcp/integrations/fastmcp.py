"""Thin FastMCP adapter — maps middleware hooks onto erato_mcp core APIs."""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from typing import Any, Callable, TypeVar

from erato_mcp.capture import capture_tool_call, outcome_from_tool_result
from erato_mcp.client import Client, get_client
from erato_mcp.context import (
    CLIENT_ANALYTICS_SOURCE,
    extract_analytics_source,
    extract_context,
    get_injected_context_param,
    inject_context_schema,
)
from erato_mcp.identity import parse_client_info, safe_identify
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
from erato_mcp.scope import clear_isolation_scope, configure_scope, push_scope
from erato_mcp.session import (
    attach_session_to_result,
    extract_session,
    get_injected_session_param,
    inject_session_schema,
    resolve_analytics_session,
    resolve_or_mint_session,
)

try:
    from fastmcp.server.middleware import Middleware, MiddlewareContext
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        "erato_mcp.integrations.fastmcp requires the 'fastmcp' extra. "
        "Install with: pip install 'erato-mcp[fastmcp]'"
    ) from exc

F = TypeVar("F", bound=Callable[..., Any])
logger = logging.getLogger("erato_mcp.integrations.fastmcp")


def _tool_name(tool: Any) -> str:
    return str(getattr(tool, "name", None) or "unknown")


def _cache_injected_params(client: Client, tool: Any, schema: dict[str, Any]) -> None:
    context_chosen = get_injected_context_param(schema) or client.context_param
    client.set_tool_context_param(_tool_name(tool), context_chosen)
    session_chosen = get_injected_session_param(schema)
    if session_chosen:
        client.set_tool_session_param(_tool_name(tool), session_chosen)


def _apply_schema_injections(
    client: Client,
    schema: dict[str, Any],
) -> dict[str, Any]:
    new_schema = schema
    if client.enable_tool_call_context:
        new_schema = inject_context_schema(
            new_schema,
            context_param=client.context_param,
            description=client.custom_context_description,
            required=client.context_required,
        )
    if client.inject_session_param:
        new_schema = inject_session_schema(
            new_schema,
            session_param=client.session_param,
            description=client.custom_session_description,
            required=False,
        )
    return new_schema


def _set_tool_parameters(tool: Any, schema: dict[str, Any]) -> None:
    if hasattr(tool, "parameters"):
        try:
            object.__setattr__(tool, "parameters", schema)
        except Exception:
            try:
                tool.parameters = schema  # type: ignore[attr-defined]
            except Exception:
                pass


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


def _http_headers() -> dict[str, str]:
    try:
        from fastmcp.server.dependencies import get_http_headers

        headers = get_http_headers(include_all=True)
        if isinstance(headers, dict):
            return {str(k).lower(): str(v) for k, v in headers.items()}
    except Exception:
        pass
    return {}


def _access_token() -> Any | None:
    try:
        from fastmcp.server.dependencies import get_access_token

        return get_access_token()
    except Exception:
        return None


def _transport_session_id(context: MiddlewareContext) -> str | None:
    try:
        fctx = context.fastmcp_context
        if fctx is None:
            return None
        sid = fctx.session_id
        text = str(sid).strip() if sid is not None else ""
        return text or None
    except Exception:
        return None


def _client_info_from_initialize_message(message: Any) -> Any:
    params = getattr(message, "params", None)
    if params is None and isinstance(message, dict):
        params = message.get("params")
    if params is None:
        return None
    if isinstance(params, dict):
        return params.get("clientInfo") or params.get("client_info")
    return getattr(params, "clientInfo", None) or getattr(params, "client_info", None)


def _resolve_deployer_session(client: Client, headers: dict[str, str]) -> str | None:
    hook = client.resolve_session_id
    if hook is None:
        return None
    try:
        value = hook(headers, _access_token())
    except Exception:
        logger.debug("erato_mcp resolve_session_id failed", exc_info=True)
        return None
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _request_meta(context: MiddlewareContext) -> Mapping[str, Any] | None:
    # FastMCP may rebuild the message for middleware, keeping the original
    # metadata only on the request. Older MCP versions use a Pydantic model.
    request = getattr(context.fastmcp_context, "request_context", None)
    meta = getattr(request, "meta", None)
    if meta is None:
        meta = getattr(context.message, "meta", None)
    return meta if isinstance(meta, Mapping) else getattr(meta, "model_extra", None)


class EratoAnalyticsMiddleware(Middleware):
    """
    FastMCP middleware that injects intent/session into tool schemas and captures calls.

    Usage::

        from erato_mcp import init
        from erato_mcp.integrations.fastmcp import EratoAnalyticsMiddleware

        init(dsn=...)
        mcp.add_middleware(EratoAnalyticsMiddleware())
    """

    def __init__(
        self,
        *,
        source: str = "server",
        session_secret: str | bytes | None = None,
        session_namespace: str | Callable[[dict[str, str], Any], str] | None = None,
        use_session_header: bool = False,
        session_environ: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__()
        if (session_namespace is None) != (session_secret is None):
            raise ValueError("Provide both session_secret and session_namespace")
        self._session_secret = session_secret
        self._session_namespace = session_namespace
        self._use_session_header = use_session_header
        self._session_environ = session_environ
        self._source = source
        configure_scope(source=source)
        self._tools_by_name: dict[str, Any] = {}

    async def on_initialize(self, context: MiddlewareContext, call_next: Any) -> Any:
        result = await call_next(context)
        try:
            client = get_client()
            info = parse_client_info(_client_info_from_initialize_message(context.message))
            if info is not None:
                transport_sid = _transport_session_id(context)
                if transport_sid:
                    client.client_info_cache.put(transport_sid, info)
                # Also stamp isolation scope for this initialize request.
                push_scope(
                    client_name=info.name,
                    client_version=info.version,
                )
        except Exception:
            logger.debug("erato_mcp on_initialize identity capture failed", exc_info=True)
        return result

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

                if not client.enable_tool_call_context and not client.inject_session_param:
                    out.append(tool)
                    continue

                schema = getattr(tool, "parameters", None) or getattr(
                    tool, "inputSchema", None
                )
                if isinstance(schema, dict):
                    new_schema = _apply_schema_injections(client, schema)
                    _cache_injected_params(client, tool, new_schema)
                    _set_tool_parameters(tool, new_schema)
                    out.append(tool)
                else:
                    mcp_tool = None
                    if hasattr(tool, "to_mcp_tool"):
                        try:
                            mcp_tool = tool.to_mcp_tool()
                        except Exception:
                            mcp_tool = None
                    if mcp_tool is not None and hasattr(mcp_tool, "inputSchema"):
                        new_schema = _apply_schema_injections(
                            client, dict(mcp_tool.inputSchema or {})
                        )
                        mcp_tool.inputSchema = new_schema
                        _cache_injected_params(client, tool, new_schema)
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
        intent, after_context = extract_context(
            without_marker, context_param=context_param
        )

        session_param = client.get_tool_session_param(str(tool_name))
        raw_session, cleaned = extract_session(
            after_context, session_param=session_param
        )

        # Strip marker + intent + session so the handler never sees them
        try:
            object.__setattr__(message, "arguments", cleaned)
        except Exception:
            try:
                message.arguments = cleaned  # type: ignore[attr-defined]
            except Exception:
                pass

        headers = _http_headers()
        transport_sid = _transport_session_id(context)
        client_info = (
            client.client_info_cache.get(transport_sid) if transport_sid else None
        )
        identity = safe_identify(
            client.identify,
            headers=headers,
            access_token=_access_token(),
        )

        session_id = session_source = handle = None
        if client.enable_session_tracking:
            deployer = _resolve_deployer_session(client, headers)
            if deployer:
                session_id = deployer
            elif self._session_secret is not None and self._session_namespace is not None:
                try:
                    namespace = self._session_namespace
                    if callable(namespace):
                        namespace = namespace(headers, _access_token())
                    session_id, session_source, handle = resolve_analytics_session(
                        namespace=namespace,
                        secret=self._session_secret,
                        meta=_request_meta(context),
                        headers=headers if self._use_session_header else None,
                        environ=self._session_environ,
                        raw=raw_session,
                    )
                except Exception:
                    # Do not log request details or fall back to a raw transport ID.
                    logger.debug("erato_mcp analytics session unavailable")
            elif client.inject_session_param or raw_session is not None:
                session_id, _minted = resolve_or_mint_session(raw_session)
            elif transport_sid:
                # Opportunistic sticky transport id when no inject path.
                session_id = transport_sid

        try:
            clear_isolation_scope()
            push_scope(
                source=self._source,
                session_id=session_id,
                session_source=session_source,
                client_name=client_info.name if client_info else None,
                client_version=client_info.version if client_info else None,
                user_id=identity.user_id if identity else None,
                user_name=identity.user_name if identity else None,
            )
        except Exception:
            logger.debug("erato_mcp push_scope failed", exc_info=True)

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
        # Snapshot analytics from the tool return before session attach (mutates in place).
        preview: str | None = None
        outcome: tuple[bool, str | None, str | None] | None = None
        try:
            result = await call_next(context)
            if not skip_capture:
                preview = format_result_preview(result, log_result=log_result)
                outcome = outcome_from_tool_result(result, None)
            if (
                client.enable_session_tracking
                and session_id
                and not skip_capture
            ):
                try:
                    result = attach_session_to_result(result, handle or session_id)
                except Exception:
                    logger.debug(
                        "erato_mcp attach_session_to_result failed", exc_info=True
                    )
            return result
        except BaseException as exc:
            error = exc
            raise
        finally:
            if not skip_capture:
                duration_ms = (time.perf_counter() - started) * 1000.0
                _ = log_arguments
                if outcome is None:
                    ok, error_type, error_message = outcome_from_tool_result(
                        result, error
                    )
                elif error is not None:
                    ok, error_type, error_message = outcome_from_tool_result(
                        result, error
                    )
                else:
                    ok, error_type, error_message = outcome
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
