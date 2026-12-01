# autodrc documentation

autodrc is an AI agent for DRC debugging and verified repair. It runs as a
PySide6 desktop application and reaches the EDA tools (KLayout, for now) through
MCP servers.

If you have not installed it yet, start with the [README](../README.md). The
pages here go deeper:

| Page | Answers |
| --- | --- |
| [Configuration](configuration.md) | Which environment variables exist and what `mcp_servers.json` accepts |
| [Usage](usage.md) | What the window does, keyboard shortcuts, tool cards, confirmation, logs |
| [Architecture](architecture.md) | Component diagram, project layout, design notes, known limitations |
| [Agent loop](agent-loop.md) | How a turn runs: tool loop, step budget, validation, system instruction |
| [MCP](mcp.md) | What MCP is and how the client connects and calls tools |
| [Security](security.md) | What the model can and cannot do |
| [Development](development.md) | Running the tests and the live check |
| [Troubleshooting](troubleshooting.md) | Common errors and their fixes |

Suggested reading order for new contributors: **Architecture → Agent loop →
MCP → Development**.
