# Architecture

The unified application has one model/tool loop and one DRC policy layer. The
GUI talks only to `DrcAgent`, which implements the `ChatAgent` protocol and
delegates the loop to `AgentController`.

```mermaid
flowchart LR
    subgraph GUI["Main thread — Qt / PySide6"]
        Chat["Chat view + tool cards"]
        Sidebar["Conversation sidebar"]
        Input["Composer + Send"]
        Dialogs["Settings / confirmation"]
    end

    subgraph Worker["Background thread — asyncio event loop"]
        Bridge["AgentBridge<br/>Qt signals"]
        Drc["DrcAgent<br/>ChatAgent + finalization"]
        Agent["AgentController<br/>the one agentic loop"]
        Policy["DrcPolicy<br/>budgets, working copy, DRC gating"]
        Provider["DrcToolProvider<br/>28-tool allowlist"]
        LLM["Sovereign EG client<br/>OpenAI-compatible"]
        MCP["MCPClient<br/>stdio registry"]
    end

    subgraph External["Outside the app"]
        API["Sovereign EG API"]
        Server["klink.mcp<br/>STDIO subprocess"]
        KLayout["KLayout / klink<br/>127.0.0.1:8765"]
        Deck["sky130A_mr.drc"]
        PDK["pdk/sky130.json"]
    end

    Input --> Bridge
    Bridge --> Drc
    Drc --> Agent
    Agent -->|history + declarations| LLM
    LLM -->|HTTPS| API
    Agent -->|call allowlisted tool| Provider
    Provider --> Policy
    Policy -->|validated call| MCP
    Policy --> Deck
    Policy --> PDK
    MCP --> Server
    Server -.-> KLayout
    Agent -->|AgentEvent| Bridge
    Bridge -->|Qt signals| Chat
```

## The one loop

`AgentController._run_turn()` is the only place that asks the model, executes
requested tools, appends function responses, and asks again. It also owns
history, cancellation, confirmation, continue-after-budget, and model
switching. It has no DRC-specific code.

## The DRC layer

`DrcAgent` is a thin `ChatAgent` wrapper:

- sets the current user prompt so `DrcPolicy` can gate full DRC;
- delegates `start`, `send_message`, `clear`, `shutdown`, snapshots, model
  switching, confirmation, and continue callbacks to the controller;
- after the controller returns, runs V1's Python-owned finalization;
- may issue **one** extra controller turn solely to deliver V1's “no tool call”
  reminder. It contains no model/tool loop.

`DrcToolProvider` implements the controller's `ToolProvider` protocol:

- discovers live klink tools and verifies the reviewed 28-tool contract;
- advertises only V1 names and restricted schemas;
- maps each advertised name back to the real MCP method;
- adds the controller-owned `layout.save_file`, `layout.file_info`, and
  `layout.show_file` methods without advertising them to the model;
- routes every call through `DrcPolicy` and returns JSON observations.

`DrcPolicy` owns the DRC semantics:

- API, tool, DRC, edit, and wall-clock budgets;
- snapshot, working-copy creation, and tab guard;
- trusted deck execution and `.lyrdb` parsing;
- PDK rule attachment;
- edit counting and error observations;
- final saved-file verification.

## Project layout

```text
app/
├── __init__.py                 # application package
├── main.py                     # wiring + GUI entry point
├── config.py                   # one Settings object
├── agent/                      # the one controller loop
├── drc/                        # DrcAgent, provider, policy, prompt, session
├── gui/                        # PySide6 widgets, bridge, protocol
├── llm/                        # OpenAI-compatible client and history
├── mcp_client/                 # stdio MCP connection and calls
└── autodrc/
    ├── __init__.py             # PROJECT_ROOT
    ├── drc.py                  # trusted deck + .lyrdb parser
    ├── pdk_knowledge.py        # PDK load/validate/select
    └── tools.py                # 28-tool map, schemas, validation, redaction
tests/                          # controller, GUI, MCP, DRC, PDK, deck
docs/                           # this documentation
pdk/sky130.json                 # authoritative PDK reference
```

## Boundaries

- The GUI imports only `app.agent.events`, the `ChatAgent` protocol, and
  presentation models. It never imports the controller or the DRC policy.
- `AgentController` imports the LLM and MCP protocols, not Qt.
- `DrcPolicy` imports `app.autodrc.drc`, `app.autodrc.pdk_knowledge`, and
  `app.autodrc.tools`; it has no model or MCP SDK dependency.
- `app.autodrc.drc` receives an invoker function; it does not import the MCP
  client.
- `app.autodrc.tools` has no MCP SDK dependency.

## Known limitations

- SKY130 only. The DRC runner is intentionally technology-specific.
- DRC only. The agent is instructed not to request LVS.
- The configured deck is authoritative; PDK rule text is reference material.
- Live DRC is not exercised by the automated test suite. It requires a running
  KLayout/klink session and a real layout; see [Development](development.md).
