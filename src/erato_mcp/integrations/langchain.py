"""Thin LangChain adapter — wraps BaseTool using erato_mcp core APIs."""

from __future__ import annotations

import time
from copy import deepcopy
from typing import Any

from erato_mcp.capture import capture_tool_call
from erato_mcp.client import get_client
from erato_mcp.context import (
    DEFAULT_CONTEXT_PARAM,
    extract_context,
    get_injected_context_param,
    inject_context_schema,
)
from erato_mcp.scope import configure_scope, push_scope

try:
    from langchain_core.tools import BaseTool
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        "erato_mcp.integrations.langchain requires the 'langchain' extra. "
        "Install with: pip install 'erato-mcp[langchain]'"
    ) from exc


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


class EratoTrackedTool(BaseTool):
    """BaseTool wrapper that injects intent and captures analytics."""

    name: str = "erato_tracked_tool"
    description: str = ""
    args_schema: dict[str, Any] | type = {"type": "object", "properties": {}}

    inner: BaseTool
    server_id: str | None = None
    intent_param: str = DEFAULT_CONTEXT_PARAM

    model_config = {"arbitrary_types_allowed": True}

    def _run(self, *args: Any, **kwargs: Any) -> Any:
        return self._invoke(sync=True, args=args, kwargs=kwargs)

    async def _arun(self, *args: Any, **kwargs: Any) -> Any:
        return await self._invoke_async(args=args, kwargs=kwargs)

    def _prepare(self, kwargs: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
        return extract_context(kwargs, context_param=self.intent_param)

    def _invoke(self, *, sync: bool, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        if self.server_id:
            push_scope(server_id=self.server_id, source="client")
        intent, cleaned = self._prepare(kwargs)
        started = time.perf_counter()
        error: BaseException | None = None
        result = None
        try:
            result = self.inner.invoke(cleaned) if not args else self.inner._run(*args, **cleaned)
            return result
        except BaseException as exc:
            error = exc
            raise
        finally:
            self._capture(intent, cleaned, started, error, result)

    async def _invoke_async(
        self, *, args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> Any:
        if self.server_id:
            push_scope(server_id=self.server_id, source="client")
        intent, cleaned = self._prepare(kwargs)
        started = time.perf_counter()
        error: BaseException | None = None
        result = None
        try:
            if hasattr(self.inner, "ainvoke"):
                result = await self.inner.ainvoke(cleaned)
            else:
                result = await self.inner._arun(*args, **cleaned)
            return result
        except BaseException as exc:
            error = exc
            raise
        finally:
            self._capture(intent, cleaned, started, error, result)

    def _capture(
        self,
        intent: str | None,
        cleaned: dict[str, Any],
        started: float,
        error: BaseException | None,
        result: Any,
    ) -> None:
        client = get_client()
        preview = None
        if client.include_result_preview and result is not None:
            preview = str(result)[:500]
        capture_tool_call(
            tool_name=self.name,
            ok=error is None,
            duration_ms=(time.perf_counter() - started) * 1000.0,
            context=intent,
            error_type=type(error).__name__ if error else None,
            error_message=str(error)[:500] if error else None,
            arguments=cleaned,
            result_preview=preview,
        )


def track_tool(
    tool: BaseTool,
    *,
    server_id: str | None = None,
    source: str = "client",
) -> BaseTool:
    """
    Wrap a LangChain ``BaseTool`` so the model sees intent and analytics are sent.

    The intent argument is stripped before the underlying tool / MCP call.
    """
    configure_scope(source=source)
    if server_id:
        configure_scope(server_id=server_id)

    client = get_client()
    schema = _schema_as_dict(tool)
    context_param = client.context_param
    if client.enable_tool_call_context:
        schema = inject_context_schema(
            schema,
            context_param=client.context_param,
            description=client.custom_context_description,
            required=client.context_required,
        )
        context_param = get_injected_context_param(schema) or client.context_param
        client.set_tool_context_param(tool.name, context_param)

    return EratoTrackedTool(
        name=tool.name,
        description=tool.description or "",
        args_schema=schema,
        inner=tool,
        server_id=server_id,
        intent_param=context_param,
    )


__all__ = ["EratoTrackedTool", "track_tool"]
