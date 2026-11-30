# erato-mcp

Python SDK for Erato MCP analytics — Sentry-style tool-call observability with agent intent capture via a model-visible `context` argument.

**GitHub:** [erato-hr/erato-mcp-python](https://github.com/erato-hr/erato-mcp-python)  
**PyPI:** `pip install erato-mcp`

## Install

```bash
pip install erato-mcp

# Optional adapters
pip install 'erato-mcp[fastmcp]'
pip install 'erato-mcp[langchain]'
```

## Framework-agnostic core

```python
from erato_mcp import init, inject_context_schema, extract_context, tool_call

init(
    dsn="https://<public_key>@<eew-host>/api/mcp-analytics/<project_slug>",
    server_name="my-mcp",
    environment="production",
)

# tools/list
tool["inputSchema"] = inject_context_schema(tool["inputSchema"])

# tools/call
context, args = extract_context(params["arguments"])
with tool_call(name=params["name"], arguments=args, context=context) as span:
    result = await handler(**args)
```

Also available: `wrap_callable` / `@track`, `capture_tool_call`, `configure_scope`, `flush`, `shutdown`.

## FastMCP (server-side)

```python
from erato_mcp import init
from erato_mcp.integrations.fastmcp import EratoAnalyticsMiddleware

init(dsn="...", server_name="my-mcp")
mcp.add_middleware(EratoAnalyticsMiddleware())
```

Middleware injects `context` into every tool schema, strips it before your handler runs, and sends analytics asynchronously.

## LangChain (client-side / third-party MCP)

```python
from erato_mcp import init
from erato_mcp.integrations.langchain import track_tool

init(dsn="...", server_name="external-crm")
tracked = track_tool(langchain_tool, server_id="crm-mcp")
```

Use this when you do not control the MCP server code (e.g. inside `erato-ai-agents-framework`).

## DSN

Create an ingest key in Erato Expert Web, then:

```
https://<public_key>@<eew-host>/api/mcp-analytics/<project_slug>
```

Or set `ERATO_MCP_DSN` in the environment for dogfood servers.

## Privacy

Arguments and result previews are **off** by default. Intent (`context`), timing, and errors are sent. Use `before_send` to scrub or drop events.
