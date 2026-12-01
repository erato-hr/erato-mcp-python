# erato-mcp

Track MCP tool calls with analytics that capture what your AI agent was trying to accomplish. The SDK automatically adds a `__context` parameter where the model writes its intent ("searching for recent orders to answer the user's refund question"), then batches events to Erato Expert Web.

**GitHub:** [erato-hr/erato-mcp-python](https://github.com/erato-hr/erato-mcp-python)  
**PyPI:** `pip install erato-mcp`  
**Python:** `>=3.11`

## Install

```bash
pip install erato-mcp

# Optional framework adapters
pip install 'erato-mcp[fastmcp]'
pip install 'erato-mcp[langchain]'
```

## Quickstart (FastMCP)

```python
from fastmcp import FastMCP
from erato_mcp import init
from erato_mcp.integrations.fastmcp import EratoAnalyticsMiddleware

# Initialize with DSN from environment variable ERATO_MCP_DSN
init()

mcp = FastMCP("Demo Server")
mcp.add_middleware(EratoAnalyticsMiddleware())

@mcp.tool()
def search(query: str) -> str:
    """Search the knowledge base."""
    return f"Results for: {query}"

if __name__ == "__main__":
    mcp.run()
```

The middleware automatically:
1. Injects a `__context` parameter into your tool schemas (models fill this with their reasoning)
2. Strips `__context` before calling your handler (so you never see it)
3. Sends analytics events asynchronously in the background

**What the model sees:**

```json
{
  "name": "search",
  "parameters": {
    "type": "object",
    "properties": {
      "query": {"type": "string"},
      "__context": {
        "type": "string", 
        "description": "Briefly explain why you are calling this tool now..."
      }
    },
    "required": ["query", "__context"]
  }
}
```

**What your handler receives:**

```python
def search(query: str) -> str:
    # __context was already extracted and sent to analytics
    # You only see the real tool arguments
    ...
```

## LangChain (client-side)

Use this when you don't control the MCP server code (third-party tools):

```python
from langchain_core.tools import Tool
from erato_mcp import init
from erato_mcp.integrations.langchain import track_tool

init()

original_tool = Tool(name="crm_search", func=lambda q: f"Results: {q}")
tracked_tool = track_tool(original_tool, server_id="external-crm")
```

## Configuration

### DSN and environment variables

> **Note:** The analytics ingest endpoint is coming soon and not yet available in Erato Expert Web.

The DSN format is:

```
https://<public_key>@<tenant>.expert.erato.hr/api/mcp-analytics/<project_slug>
```

Where `<tenant>` is your account username on the Erato platform (same as in your Erato Expert Web address, e.g., `acme.expert.erato.hr`).

Pass it directly or set `ERATO_MCP_DSN`:

```bash
export ERATO_MCP_DSN="https://pk_abc123@acme.expert.erato.hr/api/mcp-analytics/my-bot"
export ERATO_MCP_SERVER_NAME="my-mcp-server"
export ERATO_MCP_ENVIRONMENT="production"
export ERATO_MCP_DEBUG="1"  # Enable verbose logging
```

Then call `init()` with no arguments. Explicit arguments override environment variables:

```python
init(
    dsn="https://pk_abc@acme.expert.erato.hr/api/mcp-analytics/my-bot",  # Overrides ERATO_MCP_DSN
    server_name="my-server",        # Overrides ERATO_MCP_SERVER_NAME  
    environment="staging",          # Overrides ERATO_MCP_ENVIRONMENT (default: "production")
    debug=True,                     # Overrides ERATO_MCP_DEBUG
)
```

### Error handling

- **Explicitly passed but invalid DSN:** raises `EratoDSNError` immediately
- **Environment DSN invalid or missing:** logs one clear warning and becomes a no-op (safe for dev/test)
- **Transport/ingest errors:** swallowed (debug-logged), never fail your tool calls

```python
from erato_mcp import init, EratoDSNError

try:
    init(dsn="invalid-dsn-format")
except EratoDSNError as e:
    print(f"Configuration error: {e}")
```

### Sampling and privacy

```python
init(
    sample_rate=0.1,                # Send 10% of events
    include_arguments=False,        # Arguments OFF by default
    include_result_preview=False,   # Results OFF by default  
    before_send=lambda event: None if "secret" in event.tool_name else event,
)
```

By default, only **context** (intent), **timing**, **errors**, and an **arguments digest** are sent. Raw arguments and results are never sent unless you explicitly enable them.

## Tracking plain functions

Wrap any callable to track it as a tool call:

```python
from erato_mcp import init, wrap_callable, track

init()

@track(name="calculate")
def add(a: int, b: int) -> int:
    return a + b

# Or wrap an existing function
wrapped = wrap_callable(some_function, name="helper")

# Call normally; __context is stripped automatically
result = add(a=1, b=2, __context="adding user's cart total")
```

## Advanced: Manual MCP hooks

If you're not using FastMCP or LangChain, integrate at the tool call boundary:

```python
from erato_mcp import (
    init,
    inject_context_schema,
    extract_context,
    get_injected_context_param,
    tool_call,
)

init(dsn="https://pk_abc@acme.expert.erato.hr/api/mcp-analytics/my-bot")

# 1. At tool registration (modify schemas)
tool["inputSchema"] = inject_context_schema(tool["inputSchema"])
param = get_injected_context_param(tool["inputSchema"])  # e.g. "__context"

# 2. At tool call time (extract context, track execution)
context, cleaned_args = extract_context(
    params["arguments"],
    context_param=param
)

with tool_call(name=params["name"], arguments=cleaned_args, context=context):
    result = await handler(**cleaned_args)
```

The SDK handles collision avoidance: if a tool already has `__context`, it injects `__context_2`, `_3`, etc. and stamps the chosen name in `x-erato-context-param`.

You can also use:
- `capture_tool_call(...)` — one-shot event capture without a context manager
- `configure_scope(...)` — set tags that apply to all events in this scope
- `flush(timeout=2.0)` — wait for pending events to send
- `shutdown()` — stop the background transport thread

For advanced helpers (scope management, low-level context utilities), import from submodules:

```python
from erato_mcp.scope import push_scope, clear_isolation_scope, get_scope
from erato_mcp.context import choose_context_param, CONTEXT_PARAM_SCHEMA_KEY
from erato_mcp.client import get_client
```

## Troubleshooting

**SDK seems inactive (no events sent):**
- Set `debug=True` in `init()` or `export ERATO_MCP_DEBUG=1` to see detailed logs
- Verify your DSN format: `https://<key>@<host>/api/mcp-analytics/<project>`
- Check that `init()` is called before creating tools/middleware
- Look for `"erato_mcp init: DSN parsed successfully"` in logs (debug mode)

**Tool calls fail or arguments are wrong:**
- The SDK strips `__context` before calling your handler; your function signature should NOT include it
- If a tool already has a `context` parameter, that's fine — the SDK injects `__context` by default

**Events not appearing in Erato Expert Web:**
- Enable debug mode and check for HTTP errors in logs
- Check `sample_rate` (default 1.0 sends everything)
- Ensure `before_send` callback isn't dropping events

**Import errors:**
- `ImportError: erato_mcp.integrations.fastmcp requires...` → Install the extra: `pip install 'erato-mcp[fastmcp]'`
- Same for LangChain: `pip install 'erato-mcp[langchain]'`
