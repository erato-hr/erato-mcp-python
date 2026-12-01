"""Analytics client: sampling, before_send, and transport handoff."""

from __future__ import annotations

import hashlib
import json
import logging
import os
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


class EratoDSNError(ValueError):
    """Raised when an explicitly provided DSN is invalid."""

    pass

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
    environment: str | None = None,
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
    debug: bool = False,
    **_ignored: Any,
) -> Client:
    """
    Configure the global analytics client.

    Args:
        dsn: Ingest URL with embedded public key (overrides ERATO_MCP_DSN env var).
            Format: ``https://<public_key>@<tenant>.expert.erato.hr/api/mcp-analytics/<project_slug>``
            where <tenant> is your Erato account username.
        api_key: Public key (alternative to DSN; requires ``endpoint``).
        endpoint: Ingest endpoint URL (alternative to DSN; requires ``api_key``).
        server_name: MCP server identifier (overrides ERATO_MCP_SERVER_NAME).
        server_id: Legacy alias for ``server_name``.
        environment: Deployment environment (overrides ERATO_MCP_ENVIRONMENT; default "production").
        sample_rate: Fraction of events to send (0.0 to 1.0).
        before_send: Callback to redact or drop events before sending.
        enable_tool_call_context: Whether to inject ``__context`` into tool schemas.
        context_param: Intent argument name (default "__context").
        custom_context_description: Description for the injected parameter.
        context_required: Whether the intent argument is required.
        include_arguments: Include tool arguments in events (privacy: off by default).
        include_result_preview: Include tool result preview in events (off by default).
        transport_queue_size: Max queued events before dropping.
        flush_interval_ms: Batch flush interval in milliseconds.
        debug: Enable verbose init and ingest logging (overrides ERATO_MCP_DEBUG).

    Returns:
        The configured global Client instance.

    Raises:
        EratoDSNError: If an explicitly provided DSN is invalid.
    """
    global _client

    # Read from environment if not explicitly passed
    resolved_dsn = dsn or os.environ.get("ERATO_MCP_DSN")
    resolved_server_name = server_name or os.environ.get("ERATO_MCP_SERVER_NAME")
    resolved_environment = environment or os.environ.get("ERATO_MCP_ENVIRONMENT", "production")
    debug_enabled = debug or os.environ.get("ERATO_MCP_DEBUG", "").lower() in ("1", "true", "yes")

    if debug_enabled:
        logger.setLevel(logging.DEBUG)
        logger.addHandler(logging.StreamHandler())

    resolved_key = api_key
    resolved_endpoint = endpoint
    project_slug = None

    # Explicit DSN argument was passed - raise on error
    dsn_explicit = dsn is not None
    if resolved_dsn:
        try:
            resolved_key, resolved_endpoint, project_slug = parse_dsn(resolved_dsn)
            if debug_enabled:
                logger.info(
                    "erato_mcp init: DSN parsed successfully (source=%s, project=%s)",
                    "argument" if dsn_explicit else "environment",
                    project_slug,
                )
        except Exception as exc:
            if dsn_explicit:
                raise EratoDSNError(f"Invalid DSN: {exc}") from exc
            else:
                logger.warning("erato_mcp init: invalid DSN from environment; SDK disabled")
                resolved_key = None

    active = bool(resolved_key and resolved_endpoint)
    if not active:
        if debug_enabled or (resolved_dsn is None and dsn is None):
            logger.info("erato_mcp init: no DSN configured; SDK is a no-op")

    if active:
        assert resolved_key is not None and resolved_endpoint is not None
        transport: Transport = Transport(
            endpoint=resolved_endpoint,
            api_key=resolved_key,
            queue_size=transport_queue_size,
            flush_interval_ms=flush_interval_ms,
            server_info={
                "id": server_id or resolved_server_name,
                "name": resolved_server_name or server_id,
                "project_slug": project_slug,
            },
            debug=debug_enabled,
        )
        if debug_enabled:
            logger.info(
                "erato_mcp init: transport started (endpoint=%s, server=%s, env=%s)",
                resolved_endpoint,
                resolved_server_name or server_id,
                resolved_environment,
            )
    else:
        transport = NoOpTransport()

    configure_scope(
        server_id=server_id or resolved_server_name,
        server_name=resolved_server_name or server_id,
        environment=resolved_environment,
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
