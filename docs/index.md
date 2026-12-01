# autodrc documentation

autodrc is an AI agent for SKY130 DRC debugging and verified repair. It runs as
a PySide6 desktop application and reaches KLayout through the klink MCP server.
The same backend enforces the trusted DRC deck, the reviewed tool allowlist, the
isolated working copy, and the final saved-file verification.

If you have not installed it yet, start with the [README](../README.md).

| Page | Answers |
| --- | --- |
| [Configuration](configuration.md) | Which environment variables exist and what `mcp_servers.json` accepts |
| [Usage](usage.md) | What the window does, keyboard shortcuts, tool cards, confirmation, logs |
| [Architecture](architecture.md) | Component diagram, project layout, and the single agent loop |
| [DRC workflow](drc.md) | Working copy, tool allowlist, PDK rules, DRC gating, final verification |
| [Agent loop](agent-loop.md) | How a turn runs: model request, tool execution, budgets |
| [MCP](mcp.md) | How the client connects to klink and calls tools |
| [Security](security.md) | What the model can and cannot do |
| [Development](development.md) | Running the tests and the live smoke procedure |
| [Troubleshooting](troubleshooting.md) | Common errors and their fixes |

Suggested reading order for new contributors: **Architecture → DRC workflow →
Agent loop → MCP → Development**.
