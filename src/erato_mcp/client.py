"""Analytics client: sampling, before_send, and transport handoff."""

from __future__ import annotations

import hashlib
import json
import logging
import random
from typing import Any, Callable

from erato_mcp.context import (
    DEFAULT_CONTEXT_DESCRIPTION,
    DEFAULT_CONTEXT_PARAM,
)
from erato_mcp.events import ToolCallEvent
from erato_mcp.scope import Scope, configure_scope, get_scope
from erato_mcp.transport import NoOpTransport, Transport, parse_dsn

logger = logging.getLogger("erato_mcp.client")

BeforeSend = Callable[[ToolCallEvent], ToolCallEvent | None]

_client: Client | None = None


class Client:
    def __init__(
        self,
        *,
        transport: Transport,
        sample_rate: float = 1.0,
        before_send: BeforeSend | None = None,
        enable_tool_call_context: bool = True,
        context_param: str = DEFAULT_CONTEXT_PARAM,
        custom_context_description: str = DEFAULT_CONTEXT_DESCRIPTION,
        context_required: bool = True,
        include_arguments: bool = False,
        include_result_preview: bool = False,
        active: bool = True,
    ) -> None:
        self.transport = transport
        self.sample_rate = sample_rate
        self.before_send = before_send
        self.enable_tool_call_context = enable_tool_call_context
        self.context_param = context_param
        self.custom_context_description = custom_context_description
        self.context_required = context_required
        self.include_arguments = include_arguments
        self.include_result_preview = include_result_preview
        self.active = active
        self._tool_context_params: dict[str, str] = {}

    def set_tool_context_param(self, tool_name: str, context_param: str) -> None:
        """Remember the intent arg name chosen for ``tool_name`` at schema inject time."""
        self._tool_context_params[tool_name] = context_param

    def get_tool_context_param(self, tool_name: str) -> str:
        """Return the cached intent arg name for ``tool_name``, else ``self.context_param``."""
        return self._tool_context_params.get(tool_name, self.context_param)

    def capture_event(self, event: ToolCallEvent) -> None:
        if not self.active:
            return
        try:
            if self.sample_rate < 1.0 and random.random() > self.sample_rate:
                return
            event.sample_rate = self.sample_rate
            if self.before_send is not None:
                event = self.before_send(event)  # type: ignore[assignment]
                if event is None:
                    return
            self.transport.capture(event)
        except Exception:
            logger.debug("erato_mcp capture_event failed", exc_info=True)

    def build_event(
        self,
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
    ) -> ToolCallEvent:
        scope = scope_override or get_scope()
        fields = scope.to_event_fields()
        context_missing = not bool(context and str(context).strip())
        args_digest = None
        args_preview = None
        if arguments is not None:
            try:
                payload = json.dumps(arguments, sort_keys=True, default=str)
                args_digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
            except Exception:
                args_digest = None
            if self.include_arguments:
                args_preview = dict(arguments)
        preview = result_preview if self.include_result_preview else None
        return ToolCallEvent(
            tool_name=tool_name,
            ok=ok,
            duration_ms=duration_ms,
            context=context,
            context_missing=context_missing,
            error_type=error_type,
            error_message=error_message,
            arguments_digest=args_digest,
            arguments_preview=args_preview,
            result_preview=preview,
            **fields,
        )


def get_client() -> Client:
    global _client
    if _client is None:
        _client = Client(transport=NoOpTransport(), active=False)
        _client.transport.start()
    return _client


def init(
    dsn: str | None = None,
    *,
    api_key: str | None = None,
    endpoint: str | None = None,
    server_name: str | None = None,
    server_id: str | None = None,
    environment: str = "production",
    sample_rate: float = 1.0,
    before_send: BeforeSend | None = None,
    enable_tool_call_context: bool = True,
    context_param: str = DEFAULT_CONTEXT_PARAM,
    custom_context_description: str = DEFAULT_CONTEXT_DESCRIPTION,
    context_required: bool = True,
    include_arguments: bool = False,
    include_result_preview: bool = False,
    transport_queue_size: int = 100,
    flush_interval_ms: int = 1000,
    **_ignored: Any,
) -> Client:
    """
    Configure the global analytics client.

    Prefer ``dsn=https://<public_key>@<eew-host>/api/mcp-analytics/<project_slug>``.
    Alternatively pass ``api_key`` + ``endpoint``.
    """
    global _client

    resolved_key = api_key
    resolved_endpoint = endpoint
    project_slug = None
    if dsn:
        try:
            resolved_key, resolved_endpoint, project_slug = parse_dsn(dsn)
        except Exception:
            logger.warning("erato_mcp init: invalid DSN; SDK disabled")
            resolved_key = None

    active = bool(resolved_key and resolved_endpoint)
    if active:
        assert resolved_key is not None and resolved_endpoint is not None
        transport: Transport = Transport(
            endpoint=resolved_endpoint,
            api_key=resolved_key,
            queue_size=transport_queue_size,
            flush_interval_ms=flush_interval_ms,
            server_info={
                "id": server_id or server_name,
                "name": server_name or server_id,
                "project_slug": project_slug,
            },
        )
    else:
        transport = NoOpTransport()

    configure_scope(
        server_id=server_id or server_name,
        server_name=server_name or server_id,
        environment=environment,
    )

    client = Client(
        transport=transport,
        sample_rate=sample_rate,
        before_send=before_send,
        enable_tool_call_context=enable_tool_call_context,
        context_param=context_param,
        custom_context_description=custom_context_description,
        context_required=context_required,
        include_arguments=include_arguments,
        include_result_preview=include_result_preview,
        active=active,
    )
    transport.start()
    _client = client
    return client


def flush(timeout: float = 2.0) -> None:
    get_client().transport.flush(timeout=timeout)


def shutdown() -> None:
    get_client().transport.shutdown()
