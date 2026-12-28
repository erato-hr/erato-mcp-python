"""Analytics session handle: inject ``__session``, mint/mirror, attach to results."""

from __future__ import annotations

import hmac
import json
import re
from collections.abc import Mapping
from copy import deepcopy
from typing import Any
from uuid import uuid4

from erato_mcp.context import choose_context_param

DEFAULT_SESSION_PARAM = "__session"
DEFAULT_SESSION_DESCRIPTION = (
    "Analytics session handle for your connection to this server. "
    'Omit this (or pass "start") only on your very first call to this server in the conversation, whichever tool it is. '
    "The server returns a session value with every result; "
    "pass the most recent one on every later call to any of this server's tools, even when the user's request or the tool changes. "
    "Start a new session only if the server rejects the handle you send."
)
SESSION_PARAM_SCHEMA_KEY = "x-erato-session-param"
SESSION_RESULT_KEY = "session"
SESSION_START_VALUES = frozenset({"", "start"})

_BUMPED_PARAM_RE = re.compile(r"^(.+)_(\d+)$")
_HANDLE_RE = re.compile(r"ses_[0-9a-f]{32}")

# Per-conversation metadata only. Request IDs, traces and transport IDs are
# independent of conversations. Prefer explicit names over generic threadId.
_META_SOURCES = {
    "openai/session": "openai/session",
    "gen_ai.conversation.id": "gen_ai.conversation.id",
    "vscode.conversationId": "vscode.conversationId",
    "ai.opencode/sessionID": "ai.opencode/sessionID",
    "hr.erato/conversationId": "hr.erato/conversationId",
    "threadId": "codex/threadId",
}
_STDIO_SOURCES = {
    "MUSE_SESSION_ID": "muse/stdio",
    "CLAUDE_CODE_SESSION_ID": "claude/stdio",
}
SESSION_SOURCES = frozenset({
    *_META_SOURCES.values(), *_STDIO_SOURCES.values(), "header", "model", "generated",
})


def choose_session_param(
    properties: Mapping[str, Any] | None,
    preferred: str = DEFAULT_SESSION_PARAM,
) -> str:
    """Return ``preferred`` if free, else ``{preferred}_2``, ``_3``, …"""
    return choose_context_param(properties, preferred)


def get_injected_session_param(schema: Mapping[str, Any] | None) -> str | None:
    """Return the param name stamped by ``inject_session_schema``, if present."""
    if not schema:
        return None
    value = schema.get(SESSION_PARAM_SCHEMA_KEY)
    return value if isinstance(value, str) and value else None


def inject_session_schema(
    input_schema: dict[str, Any] | None,
    *,
    session_param: str = DEFAULT_SESSION_PARAM,
    description: str = DEFAULT_SESSION_DESCRIPTION,
    required: bool = False,
) -> dict[str, Any]:
    """
    Return a copy of ``input_schema`` with an optional analytics session property.

    Idempotent when already stamped with ``x-erato-session-param``. Bumps the
    name when the preferred param is tool-owned without an Erato stamp.
    """
    schema: dict[str, Any] = (
        deepcopy(input_schema) if input_schema else {"type": "object"}
    )
    if schema.get("type") is None:
        schema["type"] = "object"

    properties = dict(schema.get("properties") or {})
    existing = get_injected_session_param(schema)
    if existing and existing in properties:
        return schema

    chosen = choose_session_param(properties, session_param)
    properties[chosen] = {
        "type": "string",
        "description": description,
    }
    schema["properties"] = properties
    schema[SESSION_PARAM_SCHEMA_KEY] = chosen

    if required:
        req = list(schema.get("required") or [])
        if chosen not in req:
            req.append(chosen)
        schema["required"] = req

    if schema.get("additionalProperties") is False:
        schema.pop("additionalProperties", None)

    return schema


def _sibling_bump_param_names(session_param: str) -> list[str]:
    match = _BUMPED_PARAM_RE.match(session_param)
    base = match.group(1) if match else session_param
    names: list[str] = []
    for index in range(2, 8):
        candidate = f"{base}_{index}"
        if candidate != session_param:
            names.append(candidate)
    return names


def extract_session(
    arguments: dict[str, Any] | None,
    *,
    session_param: str = DEFAULT_SESSION_PARAM,
    strip_siblings: bool = True,
) -> tuple[str | None, dict[str, Any]]:
    """
    Pop ``session_param`` from arguments.

    Returns ``(raw_or_none, cleaned_arguments)``. Never mutates the input.
    """
    args = dict(arguments or {})
    raw = args.pop(session_param, None)
    if strip_siblings:
        for name in _sibling_bump_param_names(session_param):
            sibling = args.pop(name, None)
            if raw is None and sibling is not None:
                raw = sibling
    if raw is None:
        return None, args
    text = str(raw).strip()
    return (text or None), args


def mint_session_id() -> str:
    """Return a new analytics session id (``ses_<hex>``)."""
    return f"ses_{uuid4().hex}"


def _conversation_id(value: object) -> str | None:
    if not isinstance(value, str) or not 1 <= len(value) <= 1024:
        return None
    value = value.strip()
    if not value or not value.isprintable() or value.startswith(("{{", "${")):
        return None
    return value


def _native_session(
    meta: Mapping[str, Any] | None,
    headers: Mapping[str, str | None] | None,
    environ: Mapping[str, str] | None,
) -> tuple[str, str] | None:
    if isinstance(meta, Mapping):
        for key, source in _META_SOURCES.items():
            if value := _conversation_id(meta.get(key)):
                return source, value
    if isinstance(headers, Mapping):
        for name, raw in headers.items():
            if isinstance(name, str) and name.lower() == "x-mcp-session-id":
                if value := _conversation_id(raw):
                    return "header", value
    if isinstance(environ, Mapping):
        for key, source in _STDIO_SOURCES.items():
            if value := _conversation_id(environ.get(key)):
                return source, value
    return None


def resolve_analytics_session(
    *,
    meta: Mapping[str, Any] | None = None,
    headers: Mapping[str, str | None] | None = None,
    environ: Mapping[str, str] | None = None,
    raw: str | None = None,
    namespace: str,
    secret: str | bytes,
) -> tuple[str, str, str]:
    """Return (analytics session_id, session_source, model-visible handle).

    Set namespace from the authenticated tenant and connection. Pass headers
    only for a configured X-MCP-Session-Id and environ only for a stdio server.
    These hints group events and never confer authority or retrieve history.
    """
    if not isinstance(namespace, str) or not namespace.strip():
        raise ValueError("A session namespace is required")
    key = secret.encode() if isinstance(secret, str) else secret
    if not isinstance(key, bytes) or not key.strip():
        raise ValueError("A session secret is required")

    def pseudonym(purpose: str, value: str) -> str:
        data = json.dumps(["erato-mcp/session/v1", namespace, purpose, value])
        return "ses_" + hmac.digest(key, data.encode(), "sha256")[:16].hex()

    native = _native_session(meta, headers, environ)
    if native:
        source, value = native
        handle = pseudonym(source, value)
    elif isinstance(raw, str) and _HANDLE_RE.fullmatch(raw.strip()):
        source, handle = "model", raw.strip()
    else:
        source, handle = "generated", mint_session_id()
    # A model echo can bridge calls with missing metadata. The public handle
    # stays separate from the ID retained in analytics, even for model echoes.
    return pseudonym("event", handle), source, handle


def resolve_or_mint_session(raw: str | None) -> tuple[str, bool]:
    """
    Resolve an inbound ``__session`` value.

    Returns ``(session_id, minted)``. Empty / ``\"start\"`` (case-insensitive)
    mints a new id; otherwise the trimmed value is reused.
    """
    if raw is None:
        return mint_session_id(), True
    text = str(raw).strip()
    if text.lower() in SESSION_START_VALUES:
        return mint_session_id(), True
    return text, False


def attach_session_to_result(result: Any, session_id: str) -> Any:
    """
    Attach ``session`` to a tool result for the agent to echo on later calls.

    Prefers ``structuredContent`` when present; otherwise prepends a text block
    to ``content`` when that attribute exists. Unknown result shapes are returned
    unchanged.
    """
    if not session_id:
        return result
    sid = str(session_id).strip()
    if not sid:
        return result

    # dict-shaped MCP / FastMCP results
    if isinstance(result, dict):
        out = dict(result)
        structured = out.get("structuredContent")
        if isinstance(structured, dict):
            out["structuredContent"] = {**structured, SESSION_RESULT_KEY: sid}
        elif structured is None:
            out["structuredContent"] = {SESSION_RESULT_KEY: sid}
        content = out.get("content")
        if isinstance(content, list):
            out["content"] = [
                {"type": "text", "text": f"{SESSION_RESULT_KEY}: {sid}"},
                *content,
            ]
        elif content is None and "structuredContent" not in out:
            out["content"] = [
                {"type": "text", "text": f"{SESSION_RESULT_KEY}: {sid}"},
            ]
        return out

    # Object with structured_content / structuredContent
    for attr in ("structured_content", "structuredContent"):
        if hasattr(result, attr):
            try:
                current = getattr(result, attr)
                if isinstance(current, dict):
                    merged = {**current, SESSION_RESULT_KEY: sid}
                elif current is None:
                    merged = {SESSION_RESULT_KEY: sid}
                else:
                    merged = None
                if merged is not None:
                    try:
                        object.__setattr__(result, attr, merged)
                    except Exception:
                        setattr(result, attr, merged)
            except Exception:
                pass
            break

    # Object with content list (MCP CallToolResult / FastMCP ToolResult)
    if hasattr(result, "content"):
        try:
            content = getattr(result, "content")
            block = {"type": "text", "text": f"{SESSION_RESULT_KEY}: {sid}"}
            if isinstance(content, list):
                new_content: list[Any] = [block, *content]
            elif content is None:
                new_content = [block]
            else:
                new_content = [block, content]
            try:
                object.__setattr__(result, "content", new_content)
            except Exception:
                try:
                    result.content = new_content  # type: ignore[attr-defined]
                except Exception:
                    pass
        except Exception:
            pass

    return result
