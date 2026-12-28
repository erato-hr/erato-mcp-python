# AGENTS.md — erato-mcp

Guidance for coding agents working on this repository.

Human-facing docs live in `README.md`, `PUBLISH.md`, and `docs/` (e.g. sessions/identity). Prefer those for install/usage examples; keep this file focused on how to change the code safely.

## Project overview

- **PyPI name:** `erato-mcp` (`pip install erato-mcp`)
- **Import:** `erato_mcp`
- **GitHub (intended):** `erato-hr/erato-mcp-python`
- **Purpose:** MCP tool-call analytics with a model-visible `__context` argument (agent intent). Events batch to Erato Expert Web (`POST /api/mcp-analytics/envelope`).

## Architecture (do not break)

```
integrations/fastmcp.py, integrations/langchain.py   # thin adapters only
        │ call public core APIs
        ▼
core: init, context/session/identity helpers, capture/tool_call, wrap, client, transport, scope, events
```

1. **Core is framework-agnostic.** `src/erato_mcp/` (except `integrations/`) must not import FastMCP or LangChain.
2. **Adapters are thin.** No transport, sampling, or envelope logic in adapters — only map framework hooks onto core APIs.
3. **Public surface** is re-exported from `erato_mcp/__init__.py` / `api.py`. Prefer extending those over inventing parallel APIs.
4. **Default intent param name is `__context`.** If that name is already in the tool schema, inject bumps to `__context_2`, `_3`, … and stamps `x-erato-context-param`. Configurable via `context_param` / `enable_tool_call_context`. Stored on events as `context` (+ `context_missing`). Adapters must extract using the resolved/cached name, not only the client default.
5. **Server session handle is optional `__session`.** FastMCP injects it when `enable_session_tracking` and no `resolve_session_id` hook. Keep the default mint/mirror behavior. For [private sessions](docs/sessions-and-identity.md#private-conversation-ids), use `resolve_analytics_session`. Keep the returned handle separate from the event's `session_id`. Never log native identifiers or infer sessions from users and time windows. Match `SESSION_SOURCES` with EEW ingest and Web History before adding a source.
6. **Prefer client over server dogfood.** Active LangChain `track_tool` attaches `__erato_analytics=client` (not in tools/list). FastMCP middleware strips it and skips `capture_tool_call` when present so one call → one event.
7. **Stamp agent/session at invoke.** `EratoTrackedTool` reads LangGraph `configurable.agent_id` and `thread_id` (or `session_id`) when the tool runs; optional `scope_resolver` / defaults fill gaps. Do not rely on wrap-time `push_scope` alone.
8. **Never fail the tool path.** Capture/transport/identity/session errors must be swallowed (debug-logged). Missing DSN → no-op client. `init()` also reads `ERATO_MCP_DSN` / `ERATO_MCP_SERVER_NAME` / `ERATO_MCP_ENVIRONMENT` / `ERATO_MCP_DEBUG`; explicit args override env. Explicit invalid DSN raises `EratoDSNError`; env/missing DSN stays no-op.

## Layout

| Path | Role |
|------|------|
| `src/erato_mcp/context.py` | `choose_context_param` / `inject_context_schema` / `extract_context` |
| `src/erato_mcp/session.py` | `__session` inject/extract, mint/mirror, `attach_session_to_result` |
| `src/erato_mcp/identity.py` | `UserIdentity`, `identify` helpers, `ClientInfoCache` |
| `src/erato_mcp/capture.py` | `tool_call` context manager, `capture_tool_call` |
| `src/erato_mcp/wrap.py` | `wrap_callable` / `@track` |
| `src/erato_mcp/policy.py` | `ToolAnalyticsPolicy`, preview filtering, registry |
| `src/erato_mcp/client.py` | `init`, sampling, `before_send`, tool policies, session/identify options |
| `src/erato_mcp/transport.py` | Background queue + batched HTTP |
| `src/erato_mcp/integrations/fastmcp.py` | Server middleware + `@analytics_policy` / `erato_tool` |
| `src/erato_mcp/integrations/langchain.py` | Client `BaseTool` wrapper |
| `tests/test_core_api.py` | Core only — no FastMCP/LangChain imports |
| `tests/test_policy.py` | I/O policy + digest filtering |
| `tests/test_fastmcp.py` | Optional FastMCP extra |

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[test]"
# adapters when needed:
pip install -e ".[test,fastmcp,langchain]"
```

Requires Python `>=3.11`.

## Tests

```bash
# Core always
pytest tests/test_core_api.py tests/test_policy.py tests/test_sessions.py

# All installed extras
pytest

# Build check
python -m build
```

- Add/update tests for behavior you change.
- Do not import FastMCP/LangChain in `tests/test_core_api.py`.
- Prefer `Tool.input_schema` over deprecated `inputSchema` when touching FastMCP.

## Code conventions

- Type hints on public APIs; keep dataclasses/`ToolCallEvent` JSON-serializable via `to_dict()`.
- Absolute imports: `from erato_mcp...` (not relative for public modules).
- Privacy defaults: args/results **off**; `context`, timing, errors on.
- DSN format: `https://<public_key>@<host>/api/mcp-analytics` → posts to `/api/mcp-analytics/envelope`. Keys are tenant-scoped; partition analytics with `server_name` / `server_id`.

## Security / PII

- Never log secrets, raw credentials, or full tool args/results by default.
- Server-side ingest is designed to strip `arguments_preview` / `result_preview` fields; do not rely on the SDK alone for PII protection.
- `before_send` may drop or redact events — preserve that hook.

## Publishing

See `PUBLISH.md` for release steps. Tag `v*` triggers GitHub Actions publish when the remote is configured.

**Version bump (required — both files):**

1. `pyproject.toml` → `project.version`
2. `src/erato_mcp/version.py` → `__version__`

`erato_mcp.__init__` re-exports `__version__`; events stamp it on envelopes. Do not bump only one place — `test_version_matches_pyproject` fails if they drift.

## Out of scope here

This repository is the Python MCP analytics SDK only. Do not add ingest/UI code, other-language SDKs, or consumer-app wiring here.
