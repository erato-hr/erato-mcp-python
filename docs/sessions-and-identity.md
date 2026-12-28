# Sessions, users, and clients

Server-side analytics can stamp three separate axes on each tool-call event. They answer different questions and must not be conflated.

| Field(s) | Tracks | Question it answers |
|----------|--------|---------------------|
| `session_id` | One **task / interaction** | Which tool calls belong together? |
| `user_id`, `user_name` | **End user** (principal) | Who is behind the calls? |
| `client_name`, `client_version` | **MCP host app** | Which product called the server (Cursor, Claude, …)? |

`user_name` is an optional display label only. Grouping and filters should use `user_id`. Never put raw tokens or API keys in any of these fields.

## Defaults (FastMCP middleware)

With `EratoAnalyticsMiddleware` and no custom hooks:

1. **`__context`** — injected (required by default); model intent; stripped before your handler.
2. **`__session`** — injected as **optional**; omit or pass `"start"` on the first call of a task; on later calls pass the `session` value from the previous tool result. The SDK mints `ses_…` when missing/`start`, reuses when provided, and attaches `session` on the **tool response** for the agent. Echoing is best-effort (same reliability class as `__context`). Analytics `result_preview` does **not** include this attach — only the tool’s normal return.
3. **`client_*`** — from MCP `initialize` → `clientInfo`, cached by transport session id when available. Best-effort; often empty on fully stateless transports.
4. **`user_*`** — unset (anonymous) until you pass an `identify` hook.

Turn session handling off with `init(enable_session_tracking=False)`.

## Private conversation IDs

Starting with 0.4.0, opt in to pseudonymous conversation grouping. For a server
dedicated to a single tenant and connection, configure a fixed namespace.

```python
import os
from erato_mcp import init
from erato_mcp.integrations.fastmcp import EratoAnalyticsMiddleware

init(context_required=False)
mcp.add_middleware(EratoAnalyticsMiddleware(
    session_secret=os.environ["MY_SESSION_SECRET"],
    session_namespace="demo/connection-1",
))
```

Use the same random secret on all replicas. Rotating it starts a new set of
session IDs. On shared servers, supply a callable as `session_namespace`.
It receives `(headers, access_token)` and must return a stable, unambiguous
string derived from the verified tenant and connection. If the callback
fails, the tool still runs and session enrichment is skipped. Never use a
token itself as the namespace. A nonempty `resolve_session_id` result keeps
its existing behavior and takes precedence over this mechanism.

The SDK checks these optional signals in order. A client or intermediary can
omit them. The `session_source` field identifies the signal used for each call.

| Input | `session_source` |
|---|---|
| MCP `params._meta` key `openai/session`, `gen_ai.conversation.id`, `vscode.conversationId`, `ai.opencode/sessionID` or `hr.erato/conversationId` | The matching key |
| MCP `params._meta.threadId` | `codex/threadId` |
| `X-MCP-Session-Id` supplied by a configured client | `header` |
| Dedicated stdio server's `MUSE_SESSION_ID` or `CLAUDE_CODE_SESSION_ID` | `muse/stdio` or `claude/stdio` |
| Model echoes a `ses_` handle with 32 lowercase hexadecimal digits via `__session` | `model` |
| No usable signal, including missing, malformed or `start` handle | `generated` |

Set `use_session_header=True` only for a client configured to send a
conversation ID in that custom header. The transport's `Mcp-Session-Id`,
request IDs, traces and Poppy tokens do not qualify. For stdio, explicitly
pass `session_environ=os.environ` only if the process serves one conversation.
A process that spans chats can retain a previous ID.

Custom adapters can separate the two identifiers at the tool boundary.

```python
from erato_mcp import resolve_analytics_session
from erato_mcp.scope import Scope

session_id, source, handle = resolve_analytics_session(
    meta=params.get("_meta"),
    raw=params.get("arguments", {}).get("__session"),
    namespace=verified_connection_namespace,
    secret=session_secret,
)
event_scope = Scope(session_id=session_id, session_source=source)
```

Use `scope_override=event_scope` when capturing the event, including your usual
server and environment fields. Strip injected arguments before invoking the
tool. Return only the opaque `handle` as `session` for the model. A repeated
handle continues the same grouping if metadata is absent. Parallel calls
without metadata or a shared handle can create separate groups.

The SDK derives the handle for a native ID and the analytics ID for any
handle using separate HMAC-SHA256 inputs scoped by namespace. No raw client
ID or handle is needed in the event. These hints are untrusted and must
never influence authentication, authorization, retries or access to chat
history. Older ingestion services can drop the optional `session_source`
field and still group events by `session_id`.

## Optional hooks

```python
from erato_mcp import init, UserIdentity

def identify(headers: dict[str, str], access_token) -> UserIdentity | None:
    # Example: map Authorization / token → stable principal
    token = (headers.get("authorization") or "").removeprefix("Bearer ").strip()
    if not token:
        return None
    return UserIdentity(user_id=f"anon-{hash(token) & 0xFFFFFFFF:x}")  # prefer a real lookup or SHA-256

def resolve_session_id(headers: dict[str, str], access_token) -> str | None:
    # Example: deployer-owned task / conversation id
    return headers.get("x-task-id") or None

init(
    identify=identify,
    resolve_session_id=resolve_session_id,  # when set, __session is NOT injected
)
```

| Hook | Signature | Effect |
|------|-----------|--------|
| `identify` | `(headers, access_token) -> UserIdentity \| None` | Sets `user_id` / `user_name` on each event |
| `resolve_session_id` | `(headers, access_token) -> str \| None` | Sets `session_id`; **disables** `__session` schema inject |

Hooks run on the tool path; failures are swallowed (event goes out without that value).

## How `session_id` is chosen

When `enable_session_tracking` is on and private IDs are disabled, FastMCP resolves in this order:

1. Non-empty result from `resolve_session_id`
2. Else `__session` mint/mirror (when inject is enabled, or the arg was sent anyway)
3. Else sticky transport / `MCP-Session-Id` when FastMCP exposes one
4. Else leave unset

There is **no** “same caller within N minutes” session. Shared API keys and open servers make that unsafe. Correlate users across tasks with `user_id`, not by inventing sessions.

## LangChain (client-side)

`track_tool` already stamps `agent_id` / `session_id` from LangGraph `configurable` (`agent_id`, `thread_id` / `session_id`) at invoke time. That path does not use `__session` injection.

## Related

- High-level install and FastMCP quickstart: [README.md](../README.md)
- Coding-agent architecture notes: [AGENTS.md](../AGENTS.md)
