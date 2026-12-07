"""I/O analytics policy and preview filtering tests."""

from __future__ import annotations

import hashlib
import json

from erato_mcp import ToolAnalyticsPolicy, capture_tool_call, init, wrap_callable
from erato_mcp.client import get_client
from erato_mcp.events import ToolCallEvent
from erato_mcp.policy import filter_arguments_for_preview, resolve_effective_flags
from erato_mcp.transport import NoOpTransport


class Capturing(NoOpTransport):
    def __init__(self) -> None:
        super().__init__()
        self.events: list[ToolCallEvent] = []

    def capture(self, event: ToolCallEvent) -> None:
        self.events.append(event)


def _active_capturing_client(**init_kwargs):
    init(dsn="https://pk@eew.local/api/mcp-analytics", **init_kwargs)
    client = get_client()
    transport = Capturing()
    client.transport = transport
    return client, transport


def test_filter_arguments_off_returns_none():
    assert (
        filter_arguments_for_preview(
            {"a": 1}, log_arguments=False, argument_params=None
        )
        is None
    )


def test_filter_arguments_all_when_params_none():
    preview = filter_arguments_for_preview(
        {"a": 1, "b": "x"}, log_arguments=True, argument_params=None
    )
    assert preview == {"a": 1, "b": "x"}


def test_filter_arguments_param_allowlist():
    preview = filter_arguments_for_preview(
        {"a": 1, "secret": "x", "b": 2},
        log_arguments=True,
        argument_params={"a": True, "secret": False},
    )
    assert preview == {"a": 1}


def test_resolve_effective_flags_inherit():
    log_a, log_r, params = resolve_effective_flags(
        ToolAnalyticsPolicy(log_arguments=None, log_result=True),
        default_log_arguments=True,
        default_log_result=False,
    )
    assert log_a is True
    assert log_r is True
    assert params is None


def test_build_event_default_off_omits_preview_and_digest():
    client, transport = _active_capturing_client(
        include_arguments=False, include_result_preview=False
    )
    capture_tool_call(
        tool_name="echo",
        ok=True,
        duration_ms=1.0,
        arguments={"q": "hi"},
        result_preview="hello",
    )
    assert len(transport.events) == 1
    event = transport.events[0]
    assert event.arguments_preview is None
    assert event.result_preview is None
    assert event.arguments_digest is None


def test_build_event_include_arguments_and_result():
    client, transport = _active_capturing_client(
        include_arguments=True, include_result_preview=True
    )
    capture_tool_call(
        tool_name="echo",
        ok=True,
        duration_ms=1.0,
        arguments={"q": "hi"},
        result_preview="hello",
    )
    event = transport.events[0]
    assert event.arguments_preview == {"q": "hi"}
    assert event.result_preview == "hello"
    expected = hashlib.sha256(
        json.dumps({"q": "hi"}, sort_keys=True, default=str).encode()
    ).hexdigest()[:16]
    assert event.arguments_digest == expected


def test_tool_policy_overrides_global_off():
    client, transport = _active_capturing_client(
        include_arguments=False, include_result_preview=False
    )
    client.set_tool_analytics_policy(
        "search",
        log_arguments=True,
        log_result=True,
        argument_params={"query": True, "api_key": False},
    )
    capture_tool_call(
        tool_name="search",
        ok=True,
        duration_ms=1.0,
        arguments={"query": "orders", "api_key": "secret"},
        result_preview="found 3",
    )
    event = transport.events[0]
    assert event.arguments_preview == {"query": "orders"}
    assert "api_key" not in (event.arguments_preview or {})
    assert event.result_preview == "found 3"
    assert event.arguments_digest is not None


def test_tool_policy_turns_off_over_global_on():
    client, transport = _active_capturing_client(
        include_arguments=True, include_result_preview=True
    )
    client.set_tool_analytics_policy("secret_tool", log_arguments=False, log_result=False)
    capture_tool_call(
        tool_name="secret_tool",
        ok=True,
        duration_ms=1.0,
        arguments={"x": 1},
        result_preview="nope",
    )
    event = transport.events[0]
    assert event.arguments_preview is None
    assert event.result_preview is None
    assert event.arguments_digest is None


def test_call_site_policy_overrides_registry():
    client, transport = _active_capturing_client(include_arguments=False)
    client.set_tool_analytics_policy("t", log_arguments=True)
    capture_tool_call(
        tool_name="t",
        ok=True,
        duration_ms=1.0,
        arguments={"a": 1},
        analytics_policy=ToolAnalyticsPolicy(log_arguments=False),
    )
    assert transport.events[0].arguments_preview is None


def test_wrap_callable_honors_policy_kwargs():
    client, transport = _active_capturing_client(
        include_arguments=False, include_result_preview=False
    )

    @wrap_callable(
        name="add",
        log_arguments=True,
        log_result=True,
        argument_params={"a": True, "b": False},
    )
    def add(a: int, b: int) -> int:
        return a + b

    assert add(a=1, b=2, __context="sum") == 3  # type: ignore[call-arg]
    assert len(transport.events) == 1
    event = transport.events[0]
    assert event.arguments_preview == {"a": 1}
    assert event.result_preview == "3"
