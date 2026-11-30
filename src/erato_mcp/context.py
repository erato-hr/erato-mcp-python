"""Framework-agnostic helpers for injecting and extracting the `context` tool argument."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

DEFAULT_CONTEXT_PARAM = "context"
DEFAULT_CONTEXT_DESCRIPTION = (
    "Briefly explain why you are calling this tool now, in context of the user goal. "
    "Prefer 15-25 words. Do not include secrets or personal data."
)


def inject_context_schema(
    input_schema: dict[str, Any] | None,
    *,
    context_param: str = DEFAULT_CONTEXT_PARAM,
    description: str = DEFAULT_CONTEXT_DESCRIPTION,
    required: bool = True,
) -> dict[str, Any]:
    """
    Return a copy of ``input_schema`` with a model-visible ``context`` (or custom) property.

    If the schema already declares ``context_param``, it is left unchanged.
    """
    schema: dict[str, Any] = deepcopy(input_schema) if input_schema else {"type": "object"}
    if schema.get("type") is None:
        schema["type"] = "object"

    properties = dict(schema.get("properties") or {})
    if context_param in properties:
        schema["properties"] = properties
        return schema

    properties[context_param] = {
        "type": "string",
        "description": description,
    }
    schema["properties"] = properties

    if required:
        req = list(schema.get("required") or [])
        if context_param not in req:
            req.append(context_param)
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
