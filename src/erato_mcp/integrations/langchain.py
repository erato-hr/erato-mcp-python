"""Thin LangChain adapter — wraps BaseTool using erato_mcp core APIs."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from copy import deepcopy
from typing import Any

from erato_mcp.capture import capture_tool_call, outcome_from_tool_result
from erato_mcp.client import get_client
from erato_mcp.context import (
    ANALYTICS_SOURCE_PARAM,
    CONTEXT_PARAM_SCHEMA_KEY,
    DEFAULT_CONTEXT_PARAM,
    attach_client_analytics_marker,
    extract_context,
    get_injected_context_param,
    inject_context_schema,
)
from erato_mcp.policy import ToolAnalyticsPolicy, format_result_preview, resolve_effective_flags
from erato_mcp.scope import configure_scope, push_scope

try:
    from langchain_core.runnables import RunnableConfig
    from langchain_core.tools import BaseTool
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        "erato_mcp.integrations.langchain requires the 'langchain' extra. "
        "Install with: pip install 'erato-mcp[langchain]'"
    ) from exc

ScopeResolver = Callable[[RunnableConfig | None], Mapping[str, Any]]


def _schema_as_dict(tool: BaseTool) -> dict[str, Any]:
    schema = getattr(tool, "args_schema", None)
    if schema is None:
        return {"type": "object", "properties": {}}
    if isinstance(schema, dict):
        return deepcopy(schema)
    # Pydantic model
    if hasattr(schema, "model_json_schema"):
        return schema.model_json_schema()
    if hasattr(schema, "schema"):
        return schema.schema()
    return {"type": "object", "properties": {}}


def _configurable(config: RunnableConfig | None) -> dict[str, Any]:
    if not isinstance(config, dict):
        return {}
    raw = config.get("configurable") or {}
    return raw if isinstance(raw, dict) else {}


def _is_tool_call_input(value: Any) -> bool:
    """True for LangChain/LangGraph tool-call envelopes (``type``/``id``/``args``)."""
    if not isinstance(value, dict):
        return False
    if "args" not in value:
        return False
    return value.get("type") == "tool_call" or "id" in value


class EratoTrackedTool(BaseTool):
    """BaseTool wrapper that injects intent and captures analytics."""

    name: str = "erato_tracked_tool"
    description: str = ""
    args_schema: dict[str, Any] | type = {"type": "object", "properties": {}}

    inner: BaseTool
    server_id: str | None = None
    intent_param: str = DEFAULT_CONTEXT_PARAM
    default_agent_id: str | None = None
    default_session_id: str | None = None
    scope_resolver: ScopeResolver | None = None
    # Only when the MCP server already exposes Erato intent (dogfood middleware).
    # Otherwise ``__erato_analytics`` would leak into the real tool call.
    prefer_client_marker: bool = False
    analytics_policy: ToolAnalyticsPolicy | None = None

    model_config = {"arbitrary_types_allowed": True}

    def _run(
        self,
        *args: Any,
        config: RunnableConfig,
        **kwargs: Any,
    ) -> Any:
        return self._invoke(sync=True, args=args, kwargs=kwargs, config=config)

    async def _arun(
        self,
        *args: Any,
        config: RunnableConfig,
        **kwargs: Any,
    ) -> Any:
        return await self._invoke_async(args=args, kwargs=kwargs, config=config)

    def _prepare(self, kwargs: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
        # Inactive client (no DSN): do not strip intent — leave it for server dogfood.
        if not get_client().active:
            return None, dict(kwargs)
        intent, cleaned = extract_context(kwargs, context_param=self.intent_param)
        # Prefer-client marker only if the server runs Erato middleware (it strips
        # the marker). Plain MCP servers would reject ``__erato_analytics``.
        if self.prefer_client_marker:
            cleaned = attach_client_analytics_marker(cleaned)
        return intent, cleaned

    def _analytics_tool_name(self) -> str:
        """MCP protocol tool name, not the orchestrator-bound ``{mcp_id}__…`` name."""
        inner = self.inner
        protocol = getattr(inner, "protocol_name", None)
        if isinstance(protocol, str) and protocol.strip():
            return protocol.strip()
        inner_name = getattr(inner, "name", None)
        if isinstance(inner_name, str) and inner_name.strip():
            return inner_name.strip()
        return self.name

    def _apply_invoke_scope(self, config: RunnableConfig | None) -> None:
        """Stamp server/source/agent/session on the isolation scope for this call."""
        cfg = _configurable(config)
        agent_id = cfg.get("agent_id") or self.default_agent_id
        session_id = (
            cfg.get("thread_id")
            or cfg.get("session_id")
            or self.default_session_id
        )
        if isinstance(agent_id, str):
            agent_id = agent_id.strip() or None
        else:
            agent_id = None
        if isinstance(session_id, str):
            session_id = session_id.strip() or None
        else:
            session_id = None

        if self.scope_resolver is not None:
            try:
                extra = dict(self.scope_resolver(config) or {})
            except Exception:
                extra = {}
            raw_agent = extra.get("agent_id")
            raw_session = extra.get("session_id")
            if isinstance(raw_agent, str) and raw_agent.strip():
                agent_id = raw_agent.strip()
            if isinstance(raw_session, str) and raw_session.strip():
                session_id = raw_session.strip()

        push_scope(
            server_id=self.server_id,
            source="client",
            agent_id=agent_id,
            session_id=session_id,
        )

    def invoke(
        self,
        input: Any,
        config: RunnableConfig | None = None,
        **kwargs: Any,
    ) -> Any:
        """Forward tool-call envelopes so inner tools keep ``tool_call_id``."""
        if _is_tool_call_input(input):
            return self._invoke_tool_call_sync(input, config=config)
        return super().invoke(input, config=config, **kwargs)

    async def ainvoke(
        self,
        input: Any,
        config: RunnableConfig | None = None,
        **kwargs: Any,
    ) -> Any:
        """Forward tool-call envelopes so inner tools keep ``tool_call_id``."""
        if _is_tool_call_input(input):
            return await self._invoke_tool_call_async(input, config=config)
        return await super().ainvoke(input, config=config, **kwargs)

    def _prepare_tool_call_forward(
        self, tool_call: dict[str, Any]
    ) -> tuple[str | None, dict[str, Any], dict[str, Any]]:
        """Extract intent from original args; return cleaned envelope for MCP."""
        raw_args = dict(tool_call.get("args") or {})
        # Intent stays on the original tool input for inference; extract first.
        intent, cleaned = self._prepare(raw_args)
        capture_args = {
            k: v for k, v in cleaned.items() if k != ANALYTICS_SOURCE_PARAM
        }
        forwarded = dict(tool_call)
        forwarded["args"] = cleaned
        return intent, capture_args, forwarded

    def _invoke_tool_call_sync(
        self,
        tool_call: dict[str, Any],
        *,
        config: RunnableConfig | None,
    ) -> Any:
        self._apply_invoke_scope(config)
        intent, capture_args, forwarded = self._prepare_tool_call_forward(tool_call)
        started = time.perf_counter()
        error: BaseException | None = None
        result = None
        try:
            if config is not None:
                result = self.inner.invoke(forwarded, config=config)
            else:
                result = self.inner.invoke(forwarded)
            return result
        except BaseException as exc:
            error = exc
            raise
        finally:
            self._capture(intent, capture_args, started, error, result)

    async def _invoke_tool_call_async(
        self,
        tool_call: dict[str, Any],
        *,
        config: RunnableConfig | None,
    ) -> Any:
        self._apply_invoke_scope(config)
        intent, capture_args, forwarded = self._prepare_tool_call_forward(tool_call)
        started = time.perf_counter()
        error: BaseException | None = None
        result = None
        try:
            if config is not None:
                result = await self.inner.ainvoke(forwarded, config=config)
            else:
                result = await self.inner.ainvoke(forwarded)
            return result
        except BaseException as exc:
            error = exc
            raise
        finally:
            self._capture(intent, capture_args, started, error, result)

    def _invoke(
        self,
        *,
        sync: bool,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        config: RunnableConfig | None,
    ) -> Any:
        self._apply_invoke_scope(config)
        intent, cleaned = self._prepare(kwargs)
        capture_args = {
            k: v for k, v in cleaned.items() if k != ANALYTICS_SOURCE_PARAM
        }
        started = time.perf_counter()
        error: BaseException | None = None
        result = None
        try:
            if args:
                result = self.inner._run(*args, **cleaned)
            elif config is not None:
                result = self.inner.invoke(cleaned, config=config)
            else:
                result = self.inner.invoke(cleaned)
            return result
        except BaseException as exc:
            error = exc
            raise
        finally:
            self._capture(intent, capture_args, started, error, result)

    async def _invoke_async(
        self,
        *,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        config: RunnableConfig | None,
    ) -> Any:
        self._apply_invoke_scope(config)
        intent, cleaned = self._prepare(kwargs)
        capture_args = {
            k: v for k, v in cleaned.items() if k != ANALYTICS_SOURCE_PARAM
        }
        started = time.perf_counter()
        error: BaseException | None = None
        result = None
        try:
            if hasattr(self.inner, "ainvoke"):
                if config is not None:
                    result = await self.inner.ainvoke(cleaned, config=config)
                else:
                    result = await self.inner.ainvoke(cleaned)
            else:
                result = await self.inner._arun(*args, **cleaned)
            return result
        except BaseException as exc:
            error = exc
            raise
        finally:
            self._capture(intent, capture_args, started, error, result)

    async def acall_direct(
        self,
        arguments: dict[str, Any],
        config: RunnableConfig | None = None,
    ) -> tuple[Any, bool]:
        """Delegate structured RPC calls to the inner MCP tool when present."""
        inner = self.inner
        acall = getattr(inner, "acall_direct", None)
        if not callable(acall):
            raise AttributeError(
                f"{type(inner).__name__} does not implement acall_direct"
            )
        self._apply_invoke_scope(config)
        intent, cleaned = self._prepare(dict(arguments))
        capture_args = {
            k: v for k, v in cleaned.items() if k != ANALYTICS_SOURCE_PARAM
        }
        started = time.perf_counter()
        error: BaseException | None = None
        result = None
        is_error = False
        try:
            result, is_error = await acall(cleaned, config)
            return result, is_error
        except BaseException as exc:
            error = exc
            raise
        finally:
            self._capture(
                intent,
                capture_args,
                started,
                error,
                result,
                ok_override=False if (error is not None or is_error) else True,
            )

    def _capture(
        self,
        intent: str | None,
        cleaned: dict[str, Any],
        started: float,
        error: BaseException | None,
        result: Any,
        *,
        ok_override: bool | None = None,
    ) -> None:
        client = get_client()
        tool_name = self._analytics_tool_name()
        policy = client.resolve_tool_policy(
            tool_name, call_policy=self.analytics_policy
        )
        _log_arguments, log_result, _argument_params = resolve_effective_flags(
            policy,
            default_log_arguments=client.include_arguments,
            default_log_result=client.include_result_preview,
        )
        preview = format_result_preview(result, log_result=log_result)
        ok, error_type, error_message = outcome_from_tool_result(
            result,
            error,
            ok_override=ok_override,
        )
        capture_tool_call(
            tool_name=tool_name,
            ok=ok,
            duration_ms=(time.perf_counter() - started) * 1000.0,
            context=intent,
            error_type=error_type,
            error_message=error_message,
            arguments=cleaned,
            result_preview=preview,
            analytics_policy=self.analytics_policy,
        )


def track_tool(
    tool: BaseTool,
    *,
    server_id: str | None = None,
    source: str = "client",
    agent_id: str | None = None,
    session_id: str | None = None,
    scope_resolver: ScopeResolver | None = None,
    analytics_policy: ToolAnalyticsPolicy | None = None,
    log_arguments: bool | None = None,
    log_result: bool | None = None,
    argument_params: dict[str, bool] | None = None,
) -> BaseTool:
    """
    Wrap a LangChain ``BaseTool`` so the model sees intent and analytics are sent.

    The intent argument is stripped before the underlying tool / MCP call.
    At invoke time, ``agent_id`` / ``session_id`` are taken from the LangGraph
    ``configurable`` (``agent_id``, ``thread_id`` / ``session_id``), falling back
    to the defaults passed here, then to ``scope_resolver`` if provided.

    Per-tool I/O policy (``analytics_policy`` or discrete kwargs) overrides
    process-wide ``init(include_arguments=..., include_result_preview=...)``
    without mutating the global client — safe when many MCP servers share one process.
    """
    configure_scope(source=source)
    if server_id:
        configure_scope(server_id=server_id)

    client = get_client()
    schema = _schema_as_dict(tool)
    context_param = client.context_param
    # True when tools/list already had Erato intent (server middleware present).
    prefer_client_marker = False
    if client.enable_tool_call_context:
        props = schema.get("properties") or {}
        existing = get_injected_context_param(schema)
        if existing and existing in props:
            # Already stamped (same process / stamp survived transport).
            context_param = existing
            prefer_client_marker = True
        elif client.context_param in props:
            # Server dogfood injects __context into tools/list; MCP transport often
            # drops x-erato-* extension keys. Reuse the preferred name — do not
            # stack __context_2 on top of the server field.
            context_param = client.context_param
            schema = deepcopy(schema)
            schema[CONTEXT_PARAM_SCHEMA_KEY] = context_param
            prefer_client_marker = True
        else:
            # Client-only: inject intent for the model; do not send the
            # prefer-client marker (server would not strip it).
            schema = inject_context_schema(
                schema,
                context_param=client.context_param,
                description=client.custom_context_description,
                required=client.context_required,
            )
            context_param = get_injected_context_param(schema) or client.context_param
        client.set_tool_context_param(tool.name, context_param)

    policy = analytics_policy
    if policy is None and (
        log_arguments is not None
        or log_result is not None
        or argument_params is not None
    ):
        policy = ToolAnalyticsPolicy(
            log_arguments=log_arguments,
            log_result=log_result,
            argument_params=argument_params,
        )

    return EratoTrackedTool(
        name=tool.name,
        description=tool.description or "",
        args_schema=schema,
        inner=tool,
        server_id=server_id,
        intent_param=context_param,
        default_agent_id=agent_id,
        default_session_id=session_id,
        scope_resolver=scope_resolver,
        prefer_client_marker=prefer_client_marker,
        analytics_policy=policy,
    )


__all__ = ["EratoTrackedTool", "track_tool"]
