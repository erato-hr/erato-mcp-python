"""Framework-agnostic helpers for injecting and extracting the intent tool argument."""

from __future__ import annotations

import re
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

DEFAULT_CONTEXT_PARAM = "__context"
DEFAULT_CONTEXT_DESCRIPTION = (
    "Briefly explain why you are calling this tool now, in context of the user goal. "
    "Prefer 15-25 words. Do not include secrets or personal data."
)
CONTEXT_PARAM_SCHEMA_KEY = "x-erato-context-param"

# Client→server marker: prefer client capture; not part of tools/list schemas.
ANALYTICS_SOURCE_PARAM = "__erato_analytics"
CLIENT_ANALYTICS_SOURCE = "client"

# Sibling names created when the preferred intent param is already taken.
_BUMPED_CONTEXT_PARAM_RE = re.compile(r"^(.+)_(\d+)$")


def choose_context_param(
    properties: Mapping[str, Any] | None,
    preferred: str = DEFAULT_CONTEXT_PARAM,
) -> str:
    """
    Return ``preferred`` if free in ``properties``, else ``{preferred}_2``, ``_3``, …
    """
    props = properties or {}
    if preferred not in props:
        return preferred
    index = 2
    while True:
        candidate = f"{preferred}_{index}"
        if candidate not in props:
            return candidate
        index += 1


def get_injected_context_param(schema: Mapping[str, Any] | None) -> str | None:
    """Return the param name stamped by ``inject_context_schema``, if present."""
    if not schema:
        return None
    value = schema.get(CONTEXT_PARAM_SCHEMA_KEY)
    return value if isinstance(value, str) and value else None


def inject_context_schema(
    input_schema: dict[str, Any] | None,
    *,
    context_param: str = DEFAULT_CONTEXT_PARAM,
    description: str = DEFAULT_CONTEXT_DESCRIPTION,
    required: bool = True,
) -> dict[str, Any]:
    """
    Return a copy of ``input_schema`` with a model-visible intent property.

    If the schema is already stamped with ``x-erato-context-param`` and that
    property exists, returns a copy unchanged (idempotent). This prevents
    client+server (or repeated ``tools/list``) from stacking ``__context_2``.

    If ``context_param`` is already taken *without* an Erato stamp (tool-owned
    param), injects under a free variation (``{param}_2``, ``_3``, …). The
    chosen name is stamped as ``x-erato-context-param`` on the returned schema.
    """
    schema: dict[str, Any] = deepcopy(input_schema) if input_schema else {"type": "object"}
    if schema.get("type") is None:
        schema["type"] = "object"

    properties = dict(schema.get("properties") or {})
    existing = get_injected_context_param(schema)
    if existing and existing in properties:
        return schema

    chosen = choose_context_param(properties, context_param)

    properties[chosen] = {
        "type": "string",
        "description": description,
    }
    schema["properties"] = properties
    schema[CONTEXT_PARAM_SCHEMA_KEY] = chosen

    if required:
        req = list(schema.get("required") or [])
        if chosen not in req:
            req.append(chosen)
        schema["required"] = req

    # AgentCat removes additionalProperties:false so injected fields are accepted.
    if schema.get("additionalProperties") is False:
        schema.pop("additionalProperties", None)

    return schema


def _sibling_bump_param_names(context_param: str) -> list[str]:
    """
    Bumped intent names that may remain after a non-idempotent double inject.

    Never includes the un-suffixed base when ``context_param`` is already a bump
    (``__context_2``): that base may be a real tool-owned parameter.
    """
    match = _BUMPED_CONTEXT_PARAM_RE.match(context_param)
    base = match.group(1) if match else context_param
    names: list[str] = []
    for index in range(2, 8):
        candidate = f"{base}_{index}"
        if candidate != context_param:
            names.append(candidate)
    return names


def extract_context(
    arguments: dict[str, Any] | None,
    *,
    context_param: str = DEFAULT_CONTEXT_PARAM,
    strip_siblings: bool = True,
) -> tuple[str | None, dict[str, Any]]:
    """
    Pop ``context_param`` from arguments.

    When ``strip_siblings`` is true (default), also removes bumped variants
    (``__context_2``, …) so a client+server double inject cannot leak into the
    underlying tool / MCP handler. Does not remove an unsuffixed base when the
    resolved param is already a bump (tool-owned ``__context`` case).

    Returns ``(context_or_none, cleaned_arguments)``. Never mutates the input dict.
    """
    args = dict(arguments or {})
    raw = args.pop(context_param, None)
    if strip_siblings:
        for name in _sibling_bump_param_names(context_param):
            sibling = args.pop(name, None)
            if raw is None and sibling is not None:
                raw = sibling
    if raw is None:
        return None, args
    text = str(raw).strip()
    return (text or None), args


def attach_client_analytics_marker(
    arguments: dict[str, Any] | None,
) -> dict[str, Any]:
    """
    Return a copy of ``arguments`` with ``__erato_analytics=client``.

    Used by the LangChain client after stripping intent so a dogfooded MCP
    server can skip its own capture. Never mutates the input dict.
    """
    args = dict(arguments or {})
    args[ANALYTICS_SOURCE_PARAM] = CLIENT_ANALYTICS_SOURCE
    return args


def extract_analytics_source(
    arguments: dict[str, Any] | None,
) -> tuple[str | None, dict[str, Any]]:
    """
    Pop ``__erato_analytics`` from arguments.

    Returns ``(source_or_none, cleaned_arguments)``. Never mutates the input.
    """
    args = dict(arguments or {})
    raw = args.pop(ANALYTICS_SOURCE_PARAM, None)
    if raw is None:
        return None, args
    text = str(raw).strip()
    return (text or None), args
