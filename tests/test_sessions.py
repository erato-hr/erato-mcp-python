"""Provider hints are optional grouping inputs. No network or framework required."""

import re
from functools import partial

import pytest

from erato_mcp import SESSION_SOURCES, resolve_analytics_session
from erato_mcp.events import ToolCallEvent
from erato_mcp.scope import Scope, clear_isolation_scope, configure_scope, push_scope

resolve = partial(resolve_analytics_session, namespace="test/conn", secret=b"fixture")


@pytest.mark.parametrize(
    "hint, expected",
    [
        ({"meta": {"openai/session": "raw"}}, "openai/session"),
        ({"meta": {"gen_ai.conversation.id": "raw"}}, "gen_ai.conversation.id"),
        ({"meta": {"vscode.conversationId": "vscode://raw/chat"}}, "vscode.conversationId"),
        ({"meta": {"ai.opencode/sessionID": "raw"}}, "ai.opencode/sessionID"),
        ({"meta": {"hr.erato/conversationId": "raw"}}, "hr.erato/conversationId"),
        ({"meta": {"threadId": "raw"}}, "codex/threadId"),
        ({"headers": {"X-MCP-Session-Id": "raw"}}, "header"),
        ({"environ": {"MUSE_SESSION_ID": "raw"}}, "muse/stdio"),
        ({"environ": {"CLAUDE_CODE_SESSION_ID": "raw"}}, "claude/stdio"),
    ],
)
def test_native_session_and_model_echo(hint, expected):
    session_id, source, handle = resolve(**hint)
    assert source == expected and source in SESSION_SOURCES
    assert session_id != handle
    for value in (session_id, handle):
        assert re.fullmatch(r"ses_[0-9a-f]{32}", value)
    assert resolve(**hint, raw="ses_" + "f" * 32) == (session_id, source, handle)
    assert resolve(raw=handle) == (session_id, "model", handle)
    assert resolve(raw=handle, namespace="test/other")[0] != session_id


def test_source_scope_key_and_conversation_are_separate():
    a = {"openai/session": "conversation", "threadId": "different", "callId": "1"}
    first = resolve(meta=a)
    assert resolve(
        meta={"openai/session": "conversation", "callId": "2"},
        headers={"x-mcp-session-id": "header"},
        environ={"MUSE_SESSION_ID": "stdio"},
        raw="start",
        secret="fixture",
    ) == first
    changes = [
        resolve(meta=a, namespace="other/conn"),
        resolve(meta=a, namespace="test/other"),
        resolve(meta=a, secret=b"other"),
        resolve(meta={"openai/session": "another"}),
        resolve(meta={"vscode.conversationId": "conversation"}),
    ]
    assert len({row[0] for row in [first, *changes]}) == 6
    assert len({row[2] for row in [first, *changes]}) == 6
    assert resolve(meta=a) == first


@pytest.mark.parametrize("raw", [None, "", "start", "ses_fake", "secret", {}, 5])
def test_missing_or_unrecognized_session_generates_fresh_handle(raw, monkeypatch):
    monkeypatch.setenv("MUSE_SESSION_ID", "ambient")
    options = dict(
        meta={"callId": "1", "gen_ai.tool.call.id": "2", "sessionId": "3",
              "progressToken": "4", "vscode.requestId": "5", "traceparent": "6"},
        headers={"Mcp-Session-Id": "transport", "Poppy-Session": "jwt",
                 "Authorization": "Bearer token", "x-mcp-session-id": "{{session_id}}"},
        raw=raw,
    )
    sid, source, handle = resolve(**options)
    assert source == "generated"
    assert sid != handle and sid != resolve(**options)[0]
    assert resolve(raw=handle) == (sid, "model", handle)


@pytest.mark.parametrize("value", [None, "", True, {}, [], "  ", "x" * 1025, "a\0b", "\ud800"])
def test_bad_native_value_does_not_block_a_valid_hint(value):
    assert resolve(meta={"openai/session": value, "threadId": "a"}) == resolve(meta={"threadId": "a"})


@pytest.mark.parametrize("value", [None, "", "{{session_id}}", "${session_id}"])
def test_missing_or_unexpanded_header_does_not_shadow_echo(value):
    sid, _, handle = resolve(meta={"threadId": "a"})
    assert resolve(headers={"x-mcp-session-id": value}, raw=handle) == (sid, "model", handle)


def test_reject_accidental_empty_credentials():
    with pytest.raises(ValueError):
        resolve(namespace="")
    with pytest.raises(ValueError):
        resolve(secret=b"")


def test_event_includes_origin_only_when_supplied():
    assert "session_source" not in ToolCallEvent("echo", True, 1).to_dict()
    sid, source, handle = resolve(meta={"openai/session": "native-secret"})
    scope = Scope().merge(Scope(session_id=sid, session_source=source))
    data = ToolCallEvent("echo", True, 1, **scope.to_event_fields()).to_dict()
    assert data["session_source"] == source
    assert data["session_id"] == sid
    assert handle not in str(data) and "native-secret" not in str(data)
    assert scope.merge(Scope(session_id="unrelated")).session_source is None


def test_replacing_a_session_clears_its_source(monkeypatch):
    monkeypatch.setattr("erato_mcp.scope._global_scope", Scope())
    clear_isolation_scope()
    try:
        for update in (configure_scope, push_scope):
            update(session_id="first", session_source="model")
            assert update(agent_id="a").session_source == "model"
            assert update(session_id="second").session_source is None
    finally:
        clear_isolation_scope()
