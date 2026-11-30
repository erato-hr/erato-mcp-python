"""Framework-agnostic helpers for injecting and extracting the intent tool argument."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

DEFAULT_CONTEXT_PARAM = "__context"
DEFAULT_CONTEXT_DESCRIPTION = (
    "Briefly explain why you are calling this tool now, in context of the user goal. "
    "Prefer 15-25 words. Do not include secrets or personal data."
)
CONTEXT_PARAM_SCHEMA_KEY = "x-erato-context-param"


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

    If ``context_param`` is already taken, injects under a free variation
    (``{param}_2``, ``_3``, …). The chosen name is stamped as
    ``x-erato-context-param`` on the returned schema.
    """
    schema: dict[str, Any] = deepcopy(input_schema) if input_schema else {"type": "object"}
    if schema.get("type") is None:
        schema["type"] = "object"

    properties = dict(schema.get("properties") or {})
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


def extract_context(
    arguments: dict[str, Any] | None,
    *,
    context_param: str = DEFAULT_CONTEXT_PARAM,
) -> tuple[str | None, dict[str, Any]]:
    """
    Pop ``context_param`` from arguments.

    Returns ``(context_or_none, cleaned_arguments)``. Never mutates the input dict.
    """
    args = dict(arguments or {})
    raw = args.pop(context_param, None)
    if raw is None:
        return None, args
    text = str(raw).strip()
    return (text or None), args
