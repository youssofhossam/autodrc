# MCP

The **Model Context Protocol** is a JSON-RPC protocol that lets an AI
application discover and use capabilities exposed by another program. A server
can expose tools, resources, and prompts. This project uses **tools** only.

A typical exchange:

1. The client starts the server and performs `initialize`.
2. The client calls `tools/list` and receives names, descriptions, and JSON
   input schemas.
3. The model chooses a tool.
4. The client calls `tools/call` with validated arguments.
5. The server returns text, structured content, images, or an error flag.

The MCP SDK handles the wire protocol. The application calls its async client
API (`list_tools`, `call_tool`) and converts the results into plain Python
objects (`MCPTool`, `ToolResult`).

For the `mcp_servers.json` format and every accepted key, see
[Configuration](configuration.md#mcp_serversjson).

## The klink server

`klink.mcp` is the server used for KLayout. Its command must point at the Python
environment where klink is installed:

```json
{
  "servers": {
    "klink": {
      "transport": "stdio",
      "command": "/path/to/klink-env/bin/python",
      "args": ["-m", "klink.mcp"],
      "env": {},
      "cwd": null,
      "connect_timeout": 20
    }
  }
}
```

It also needs a running KLayout instance with the klink plugin for most
geometry and DRC tools. Without it the server still starts and lists tools, but
those calls return a connection error. That is a server-side condition: the
chatbot reports it and passes the error back to the model.

## Why the connection lives in an owner task

The MCP SDK's `stdio_client()` is an AnyIO context manager. AnyIO cancel scopes
must be exited by the same task that entered them. A GUI application naturally
wants to connect in one task, call tools from another, and close from a third.

To avoid "cancel scope in a different task" errors, `_ServerConnection` creates
one long-lived asyncio task. That task opens the transport, initializes the
session, and processes list/call requests from an `asyncio.Queue`. The public
`MCPClient` API is just an async façade over that queue. Shutdown sends a
sentinel, so the same task closes both context managers cleanly.

Two consequences:

- **Tool discovery is refreshed at the start of every user turn**, so a server
  that adds tools at runtime is picked up.
- **Connection is all-or-nothing.** If one of several configured servers cannot
  start, the servers that did start are closed and the error is reported.

## How function calling works

The controller keeps history as provider-neutral dataclasses (see
[Agent loop](agent-loop.md)). `OpenAICompatClient` translates that history on
every request:

1. MCP tools become function definitions with their original JSON Schema.
2. User text becomes an OpenAI `user` message.
3. A model turn becomes an `assistant` message with `tool_calls`.
4. Function responses become `tool` messages keyed by `tool_call_id`.
5. The endpoint returns text and/or function calls; the client converts them
   back into a `Content` turn for the controller.
6. The controller appends the model turn unchanged, executes the calls through
   MCP, and appends one user-role turn with every function response.

Details that matter:

- The model turn is stored verbatim, which preserves the tool-call IDs the
  endpoint expects to see echoed back with the results.
- Tool-call IDs are preserved when the endpoint supplies them. If an endpoint
  omits one, the client generates a stable synthetic ID so results still pair
  with their calls.
- Every request, tool choice, and result is explicit in the code; nothing runs
  implicitly inside an SDK.

Function responses use:

```python
FunctionResponse(
    name="klink_find_tools",      # the name the model used
    response={"result": "..."},    # or {"error": "..."}
)
```

Unknown tools, invalid arguments, denied confirmations, and execution failures
all become `{"error": ...}` function responses. The model can then correct the
call or explain the failure.

## Adding another transport

Only STDIO is implemented. The three steps are listed in
[Agent loop § Adding another transport](agent-loop.md#adding-another-transport).

---

See also: [Configuration](configuration.md) · [Agent loop](agent-loop.md) · [Troubleshooting](troubleshooting.md)
