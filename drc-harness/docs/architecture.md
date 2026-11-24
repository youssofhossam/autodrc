# Architecture

```mermaid
flowchart LR
    subgraph GUI["Main thread — Qt / PySide6"]
        Chat["Chat view + tool cards"]
        Sidebar["Conversation sidebar"]
        Input["Composer + Send"]
        Status["Status pill / banner"]
        Dialogs["Settings / confirmation"]
    end

    subgraph Worker["Background thread — asyncio event loop"]
        Bridge["AgentBridge<br/>Qt signals"]
        Agent["AgentController<br/>manual agentic loop"]
        LLM["Sovereign EG client<br/>OpenAI-compatible"]
        MCP["MCPClient<br/>tool registry"]
        Conn["_ServerConnection<br/>owner task"]
    end

    subgraph External["Outside the app"]
        API["Sovereign EG API"]
        Server["klink.mcp<br/>STDIO subprocess"]
        KLayout["KLayout / klink<br/>127.0.0.1:8765"]
    end

    Input -->|submit coroutine| Bridge
    Bridge -->|submit coroutine| Agent
    Agent -->|history + declarations| LLM
    LLM -->|HTTPS| API
    API -->|text / function_call| LLM
    Agent -->|call discovered tool| MCP
    MCP --> Conn
    Conn -->|JSON-RPC over stdin/stdout| Server
    Server -.->|optional connection| KLayout
    Agent -->|AgentEvent| Bridge
    Bridge -->|Qt signals| Chat
    Status --- Worker
```

The GUI never calls a model endpoint or MCP directly. It only talks to the agent
through `start()`, `send_message()`, `clear()`, `shutdown()`, plus small helpers
to snapshot/restore history and change the model. Tool activity arrives as
`AgentEvent` objects. `AgentBridge` runs on the GUI thread, submits coroutines
to the worker loop, and re-emits worker results as Qt signals, so no Qt widget
is touched from a non-GUI thread. This keeps the GUI replaceable.

The boundaries are enforced by imports:

- the MCP layer has **no model imports**;
- the LLM layer has **no MCP SDK imports**;
- the agent is the only place that understands both sides.

## Project structure

```text
.
├── app/
│   ├── main.py                 # wiring + entry point
│   ├── config.py               # environment settings
│   ├── instructions.py         # AGENTS.md loading, re-read every turn
│   ├── agent/
│   │   ├── controller.py       # the manual agentic loop
│   │   └── events.py           # GUI-facing event dataclasses
│   ├── llm/
│   │   ├── factory.py          # builds the Sovereign EG client
│   │   ├── messages.py         # provider-neutral conversation types
│   │   ├── openai_compat.py    # shared OpenAI-compatible client + translation
│   │   ├── sovereign.py        # Sovereign EG endpoint adapter
│   │   └── schema.py           # provider-neutral tool specs
│   ├── mcp_client/
│   │   └── client.py           # STDIO connection, discovery, tool calls
│   └── gui/
│       ├── window.py           # main window and application state
│       ├── sidebar.py          # conversation list and status footer
│       ├── chat_view.py        # message widgets, Markdown view, tool cards
│       ├── markdown.py         # safe Markdown renderer and highlighting
│       ├── composer.py         # auto-growing input
│       ├── dialogs.py          # settings, confirmation, startup errors
│       ├── bridge.py           # Qt signals over the asyncio worker
│       ├── worker.py           # background asyncio thread
│       ├── theme.py            # dark palette, fonts, stylesheet
│       ├── icons.py            # painted icons and app logo
│       ├── models.py           # transcript models and AppInfo
│       └── protocol.py         # ChatAgent protocol
├── docs/
├── tests/
├── AGENTS.md                   # project instructions, injected every turn
├── .env.example
├── mcp_servers.example.json
├── mcp_servers.json            # local config, gitignored
├── requirements.txt
└── pyproject.toml
```

## Design notes

- **No agent framework.** The loop, history, function-call parsing, and
  function-response formatting are all visible in one file.
- **Direct schema use.** MCP JSON Schema is sent to the endpoint unchanged. The
  only transformation is function-name sanitization and de-duplication, which is
  deliberate and tested.
- **Provider-neutral history.** Conversation turns are plain dataclasses; only
  the client knows the wire format.
- **Model boundary.** The MCP client returns `MCPTool` and `ToolResult`
  dataclasses. The model client maps those to function definitions and API
  calls.
- **GUI boundary.** The GUI knows only the `ChatAgent` protocol and event
  dataclasses. It does not import `openai` or the MCP SDK.
- **Thread boundary.** Qt widgets live on the main thread. `AgentBridge`
  submits coroutines to the asyncio worker and re-emits results as Qt signals;
  widget updates never happen from the worker thread.
- **No hidden execution.** Explicit tool definitions and the explicit tool
  registry make the agentic loop auditable.

## Known limitations

- STDIO transport only.
- Non-streaming responses; the UI shows progress but not token-by-token text.
- Conversations are in memory and do not survive a restart (settings do).
- Tools only; MCP prompts and resources are not exposed.
- Very large tool sets consume context. The server exposes 196 tools when
  KLayout is connected, producing roughly 200 KB of declarations. This works
  with current models, but it is a real token and request-size cost.
- KLayout-dependent tools require a running KLayout/klink session.
- Tool confirmation blocks the turn until the user answers; there is no
  timeout.
- Tool cards truncate long results to 8,000 characters and arguments to 4,000
  for display only.

---

See also: [Agent loop](agent-loop.md) · [MCP](mcp.md) · [Development](development.md)
