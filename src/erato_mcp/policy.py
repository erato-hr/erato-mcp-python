"""Per-tool analytics I/O policy (arguments / result / parameter allowlist)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

POLICY_ATTR = "__erato_analytics_policy__"
META_KEY = "erato_analytics"

# Bounds for arguments_preview payloads (privacy + queue safety).
MAX_ARGUMENT_KEYS = 50
MAX_ARGUMENT_STRING_LEN = 2000
MAX_ARGUMENTS_JSON_BYTES = 16_384
RESULT_PREVIEW_MAX_LEN = 500


@dataclass(frozen=True)
class ToolAnalyticsPolicy:
    """
    I/O capture policy for one tool.

    ``None`` on ``log_arguments`` / ``log_result`` means inherit the client
    (process) defaults from ``init(include_arguments=..., include_result_preview=...)``.

    ``argument_params``:
      - ``None`` — when arguments logging is on, include all top-level keys
      - ``dict`` — include only keys whose value is ``True`` (missing → omit)
    """

    log_arguments: bool | None = None
    log_result: bool | None = None
    argument_params: dict[str, bool] | None = None

    def merge_over(self, base: ToolAnalyticsPolicy | None) -> ToolAnalyticsPolicy:
        """Return self with ``None`` fields filled from ``base``."""
        if base is None:
            return self
        return ToolAnalyticsPolicy(
            log_arguments=(
                self.log_arguments
                if self.log_arguments is not None
                else base.log_arguments
            ),
            log_result=(
                self.log_result if self.log_result is not None else base.log_result
            ),
            argument_params=(
                self.argument_params
                if self.argument_params is not None
                else base.argument_params
            ),
        )


def policy_from_mapping(raw: Any) -> ToolAnalyticsPolicy | None:
    """Parse a dict (e.g. FastMCP tool meta) into a policy, or ``None``."""
    if not isinstance(raw, dict):
        return None
    nested = raw.get(META_KEY) if META_KEY in raw else raw
    if not isinstance(nested, dict):
        return None
    log_arguments = nested.get("log_arguments")
    log_result = nested.get("log_result")
    argument_params = nested.get("argument_params")
    if log_arguments is not None and not isinstance(log_arguments, bool):
        log_arguments = None
    if log_result is not None and not isinstance(log_result, bool):
        log_result = None
    if argument_params is not None and not isinstance(argument_params, dict):
        argument_params = None
    elif isinstance(argument_params, dict):
        argument_params = {
            str(k): bool(v) for k, v in argument_params.items() if isinstance(k, str)
        }
    if log_arguments is None and log_result is None and argument_params is None:
        return None
    return ToolAnalyticsPolicy(
        log_arguments=log_arguments,
        log_result=log_result,
        argument_params=argument_params,
    )


def erato_analytics_meta(
    *,
    log_arguments: bool | None = None,
    log_result: bool | None = None,
    argument_params: dict[str, bool] | None = None,
) -> dict[str, Any]:
    """Build a FastMCP ``meta=`` dict for ``@mcp.tool(meta=...)``."""
    payload: dict[str, Any] = {}
    if log_arguments is not None:
        payload["log_arguments"] = log_arguments
    if log_result is not None:
        payload["log_result"] = log_result
    if argument_params is not None:
        payload["argument_params"] = dict(argument_params)
    return {META_KEY: payload}


def get_callable_policy(obj: Any) -> ToolAnalyticsPolicy | None:
    """Read ``__erato_analytics_policy__`` from a callable or tool object."""
    if obj is None:
        return None
    raw = getattr(obj, POLICY_ATTR, None)
    if isinstance(raw, ToolAnalyticsPolicy):
        return raw
    # Unwrap common wrappers
    inner = getattr(obj, "__wrapped__", None) or getattr(obj, "fn", None)
    if inner is not None and inner is not obj:
        return get_callable_policy(inner)
    return None


def resolve_effective_flags(
    policy: ToolAnalyticsPolicy | None,
    *,
    default_log_arguments: bool,
    default_log_result: bool,
) -> tuple[bool, bool, dict[str, bool] | None]:
    """
    Resolve ``(log_arguments, log_result, argument_params)``.

    Tool-level bools override process defaults; ``None`` inherits.
    """
    if policy is None:
        return default_log_arguments, default_log_result, None
    log_arguments = (
        default_log_arguments if policy.log_arguments is None else policy.log_arguments
    )
    log_result = (
        default_log_result if policy.log_result is None else policy.log_result
    )
    return log_arguments, log_result, policy.argument_params


def filter_arguments_for_preview(
    arguments: dict[str, Any] | None,
    *,
    log_arguments: bool,
    argument_params: dict[str, bool] | None,
) -> dict[str, Any] | None:
    """
    Return a bounded copy of arguments to store as ``arguments_preview``.

    When ``log_arguments`` is false, returns ``None``.
    When ``argument_params`` is ``None``, all top-level keys are eligible.
    When ``argument_params`` is a dict, only keys with ``True`` are kept.
    """
    if not log_arguments or arguments is None:
        return None

    if argument_params is None:
        selected = dict(arguments)
    else:
        selected = {
            k: v
            for k, v in arguments.items()
            if argument_params.get(k) is True
        }

    if not selected:
        return None

    bounded: dict[str, Any] = {}
    for i, (key, value) in enumerate(selected.items()):
        if i >= MAX_ARGUMENT_KEYS:
            break
        bounded[key] = _bound_value(value)

    try:
        encoded = json.dumps(bounded, default=str).encode("utf-8")
    except Exception:
        return {k: str(v)[:MAX_ARGUMENT_STRING_LEN] for k, v in bounded.items()}

    if len(encoded) <= MAX_ARGUMENTS_JSON_BYTES:
        return bounded

    # Truncate string values until under budget
    trimmed = dict(bounded)
    for key, value in list(trimmed.items()):
        if isinstance(value, str) and len(value) > 64:
            trimmed[key] = value[:64] + "…"
        try:
            if len(json.dumps(trimmed, default=str).encode("utf-8")) <= MAX_ARGUMENTS_JSON_BYTES:
                return trimmed
        except Exception:
            return {k: str(v)[:64] for k, v in trimmed.items()}
    return {k: str(v)[:32] for k, v in list(trimmed.items())[:10]}


def _bound_value(value: Any) -> Any:
    if isinstance(value, str):
        if len(value) <= MAX_ARGUMENT_STRING_LEN:
            return value
        return value[:MAX_ARGUMENT_STRING_LEN] + "…"
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, list):
        return [_bound_value(v) for v in value[:20]]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for i, (k, v) in enumerate(value.items()):
            if i >= 20:
                break
            out[str(k)] = _bound_value(v)
        return out
    text = str(value)
    if len(text) <= MAX_ARGUMENT_STRING_LEN:
        return text
    return text[:MAX_ARGUMENT_STRING_LEN] + "…"


def format_result_preview(result: Any, *, log_result: bool) -> str | None:
    if not log_result or result is None:
        return None
    text = result if isinstance(result, str) else str(result)
    return text[:RESULT_PREVIEW_MAX_LEN]


@dataclass
class PolicyRegistry:
    """Process-wide tool → policy map (FastMCP / imperative registration)."""

    _by_tool: dict[str, ToolAnalyticsPolicy] = field(default_factory=dict)

    def set(
        self,
        tool_name: str,
        policy: ToolAnalyticsPolicy,
    ) -> None:
        name = (tool_name or "").strip()
        if not name:
            return
        existing = self._by_tool.get(name)
        self._by_tool[name] = policy.merge_over(existing) if existing else policy

    def get(self, tool_name: str) -> ToolAnalyticsPolicy | None:
        return self._by_tool.get((tool_name or "").strip())

    def clear(self) -> None:
        self._by_tool.clear()
