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
from erato_mcp.identity import ClientInfoCache, Identify
from erato_mcp.policy import (
    PolicyRegistry,
    ToolAnalyticsPolicy,
    filter_arguments_for_preview,
    resolve_effective_flags,
)
from erato_mcp.scope import Scope, configure_scope, get_scope
from erato_mcp.session import (
    DEFAULT_SESSION_DESCRIPTION,
    DEFAULT_SESSION_PARAM,
)
from erato_mcp.transport import NoOpTransport, Transport, parse_dsn

logger = logging.getLogger("erato_mcp.client")


class EratoDSNError(ValueError):
    """Raised when an explicitly provided DSN is invalid."""


BeforeSend = Callable[[ToolCallEvent], ToolCallEvent | None]
ResolveSessionId = Callable[[dict[str, str], Any | None], str | None]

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
        enable_session_tracking: bool = True,
        session_param: str = DEFAULT_SESSION_PARAM,
        custom_session_description: str = DEFAULT_SESSION_DESCRIPTION,
        identify: Identify | None = None,
        resolve_session_id: ResolveSessionId | None = None,
        include_arguments: bool = False,
        include_result_preview: bool = False,
        active: bool = True,
        tool_policies: dict[str, ToolAnalyticsPolicy] | None = None,
    ) -> None:
        self.transport = transport
        self.sample_rate = sample_rate
        self.before_send = before_send
        self.enable_tool_call_context = enable_tool_call_context
        self.context_param = context_param
        self.custom_context_description = custom_context_description
        self.context_required = context_required
        self.enable_session_tracking = enable_session_tracking
        self.session_param = session_param
        self.custom_session_description = custom_session_description
        self.identify = identify
        self.resolve_session_id = resolve_session_id
        self.include_arguments = include_arguments
        self.include_result_preview = include_result_preview
        self.active = active
        self._tool_context_params: dict[str, str] = {}
        self._tool_session_params: dict[str, str] = {}
        self.client_info_cache = ClientInfoCache()
        self.tool_policies = PolicyRegistry()
        if tool_policies:
            for name, policy in tool_policies.items():
                self.tool_policies.set(name, policy)

    def set_tool_context_param(self, tool_name: str, context_param: str) -> None:
        """Remember the intent arg name chosen for ``tool_name`` at schema inject time."""
        self._tool_context_params[tool_name] = context_param

    def get_tool_context_param(self, tool_name: str) -> str:
        """Return the cached intent arg name for ``tool_name``, else ``self.context_param``."""
        return self._tool_context_params.get(tool_name, self.context_param)

    def set_tool_session_param(self, tool_name: str, session_param: str) -> None:
        """Remember the session arg name chosen for ``tool_name`` at schema inject time."""
        self._tool_session_params[tool_name] = session_param

    def get_tool_session_param(self, tool_name: str) -> str:
        """Return the cached session arg name for ``tool_name``, else ``self.session_param``."""
        return self._tool_session_params.get(tool_name, self.session_param)

    @property
    def inject_session_param(self) -> bool:
        """True when ``__session`` should be injected (tracking on, no resolve hook)."""
        return self.enable_session_tracking and self.resolve_session_id is None

    def set_tool_analytics_policy(
        self,
        tool_name: str,
        *,
        log_arguments: bool | None = None,
        log_result: bool | None = None,
        argument_params: dict[str, bool] | None = None,
        policy: ToolAnalyticsPolicy | None = None,
    ) -> None:
        """Register or merge I/O capture policy for ``tool_name``."""
        resolved = policy or ToolAnalyticsPolicy(
            log_arguments=log_arguments,
            log_result=log_result,
            argument_params=argument_params,
        )
        self.tool_policies.set(tool_name, resolved)

    def get_tool_analytics_policy(self, tool_name: str) -> ToolAnalyticsPolicy | None:
        return self.tool_policies.get(tool_name)

    def resolve_tool_policy(
        self,
        tool_name: str,
        *,
        call_policy: ToolAnalyticsPolicy | None = None,
    ) -> ToolAnalyticsPolicy | None:
        """Merge call-site override over the registered tool policy."""
        registered = self.tool_policies.get(tool_name)
        if call_policy is None:
            return registered
        return call_policy.merge_over(registered)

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
        analytics_policy: ToolAnalyticsPolicy | None = None,
    ) -> ToolCallEvent:
        scope = scope_override or get_scope()
        fields = scope.to_event_fields()
        context_missing = not bool(context and str(context).strip())

        policy = self.resolve_tool_policy(tool_name, call_policy=analytics_policy)
        log_arguments, log_result, argument_params = resolve_effective_flags(
            policy,
            default_log_arguments=self.include_arguments,
            default_log_result=self.include_result_preview,
        )

        args_preview = filter_arguments_for_preview(
            arguments,
            log_arguments=log_arguments,
            argument_params=argument_params,
        )
        args_digest = None
        if args_preview is not None:
            try:
                payload = json.dumps(args_preview, sort_keys=True, default=str)
                args_digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
            except Exception:
                args_digest = None

        preview = result_preview if log_result else None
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
    enable_session_tracking: bool = True,
    session_param: str = DEFAULT_SESSION_PARAM,
    custom_session_description: str = DEFAULT_SESSION_DESCRIPTION,
    identify: Identify | None = None,
    resolve_session_id: ResolveSessionId | None = None,
    include_arguments: bool = False,
    include_result_preview: bool = False,
    tool_policies: dict[str, ToolAnalyticsPolicy] | None = None,
    transport_queue_size: int = 100,
    flush_interval_ms: int = 1000,
    debug: bool = False,
    **_ignored: Any,
) -> Client:
    """
    Configure the global analytics client.

    Args:
        dsn: Ingest URL with embedded public key (overrides ``ERATO_MCP_DSN``).
            Format: ``https://<public_key>@<tenant>.expert.erato.hr/api/mcp-analytics``
            where ``<tenant>`` is your Erato account username. Legacy DSNs with a
            trailing project slug are accepted; the slug is ignored.
        api_key: Public key (alternative to DSN; requires ``endpoint``).
        endpoint: Ingest endpoint URL (alternative to DSN; requires ``api_key``).
        server_name: MCP server identifier (overrides ``ERATO_MCP_SERVER_NAME``).
        server_id: Legacy alias for ``server_name``.
        environment: Deployment environment (overrides ``ERATO_MCP_ENVIRONMENT``;
            default ``"production"``).
        sample_rate: Fraction of events to send (0.0 to 1.0).
        before_send: Callback to redact or drop events before sending.
        enable_tool_call_context: Whether to inject ``__context`` into tool schemas.
        context_param: Intent argument name (default ``"__context"``).
        custom_context_description: Description for the injected parameter.
        context_required: Whether the intent argument is required.
        enable_session_tracking: Inject optional ``__session`` and mint/mirror on
            tool results (best-effort; skipped when ``resolve_session_id`` is set).
        session_param: Session argument name (default ``"__session"``).
        custom_session_description: Description for the injected session parameter.
        identify: Optional hook ``(headers, access_token) -> UserIdentity | None``.
        resolve_session_id: Optional hook that supplies a deployer-owned session /
            task id from headers/token; when set, ``__session`` is not injected.
        include_arguments: Include tool arguments in events (privacy: off by default).
            Process-wide default; override per tool via ``tool_policies`` /
            ``set_tool_analytics_policy`` / ``@analytics_policy``.
        include_result_preview: Include tool result preview in events (off by default).
        tool_policies: Optional map of protocol tool name → ``ToolAnalyticsPolicy``.
        transport_queue_size: Max queued events before dropping.
        flush_interval_ms: Batch flush interval in milliseconds.
        debug: Enable verbose init and ingest logging (overrides ``ERATO_MCP_DEBUG``).

    Returns:
        The configured global Client instance.

    Raises:
        EratoDSNError: If an explicitly provided DSN is invalid.
    """
    global _client

    resolved_dsn = dsn or os.environ.get("ERATO_MCP_DSN")
    resolved_server_name = server_name or os.environ.get("ERATO_MCP_SERVER_NAME")
    resolved_environment = environment or os.environ.get(
        "ERATO_MCP_ENVIRONMENT", "production"
    )
    debug_enabled = debug or os.environ.get("ERATO_MCP_DEBUG", "").lower() in (
        "1",
        "true",
        "yes",
    )

    if debug_enabled:
        logger.setLevel(logging.DEBUG)
        if not any(isinstance(h, logging.StreamHandler) for h in logger.handlers):
            logger.addHandler(logging.StreamHandler())

    resolved_key = api_key
    resolved_endpoint = endpoint
    dsn_explicit = dsn is not None
    if resolved_dsn:
        try:
            resolved_key, resolved_endpoint = parse_dsn(resolved_dsn)
            if debug_enabled:
                logger.info(
                    "erato_mcp init: DSN parsed successfully (source=%s)",
                    "argument" if dsn_explicit else "environment",
                )
        except Exception as exc:
            if dsn_explicit:
                raise EratoDSNError(f"Invalid DSN: {exc}") from exc
            logger.warning(
                "erato_mcp init: invalid DSN from environment; SDK disabled"
            )
            resolved_key = None

    active = bool(resolved_key and resolved_endpoint)
    if not active and (debug_enabled or (resolved_dsn is None and dsn is None)):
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
        enable_session_tracking=enable_session_tracking,
        session_param=session_param,
        custom_session_description=custom_session_description,
        identify=identify,
        resolve_session_id=resolve_session_id,
        include_arguments=include_arguments,
        include_result_preview=include_result_preview,
        active=active,
        tool_policies=tool_policies,
    )
    transport.start()
    _client = client
    return client


def flush(timeout: float = 2.0) -> None:
    get_client().transport.flush(timeout=timeout)


def shutdown() -> None:
    get_client().transport.shutdown()
