# Troubleshooting

**`SOVEREIGN_API_KEY is not set` / `SOVEREIGN_MODEL is not set`**
Copy `.env.example` to `.env` and fill in both values. Variables set in the
shell take precedence over `.env`.

**The endpoint returns 400/401/403**
Check the key and the model name. The model must support function calling.
Error text is redacted, but the endpoint's message is preserved. A 404 means the
configured model is not served by the endpoint; 429 means a rate limit.

**`MCP configuration file not found: …`**
The message includes the path that was tried. Either set `MCP_CONFIG_PATH` or
create `mcp_servers.json` next to `pyproject.toml` (the default is resolved
against the project directory, not the shell's working directory).

**`Could not connect to MCP server 'klink'`**
Run the exact `command` and `args` from `mcp_servers.json` in a terminal to see
the startup error. Check that the interpreter path exists and that the server
package (`klink`) is installed in that environment.

**KLayout connection refused on `127.0.0.1:8765`**
The MCP server is running but KLayout/klink is not. Start KLayout with the klink
plugin. Until then, only tools that do not need the live session work.

**`Could not start the Qt GUI: no display was detected`**
Run the application in a desktop session, or set `QT_QPA_PLATFORM`. Check that
`DISPLAY` or `WAYLAND_DISPLAY` is set.

**Qt cannot load the `xcb` platform plugin**
Install the missing X11 client libraries. On Ubuntu/Debian, Qt 6.5+ specifically
needs:

```bash
sudo apt install libxcb-cursor0
```

Alternatively, run under Wayland with `QT_QPA_PLATFORM=wayland`.

**A tool keeps being called until the step budget runs out**
Inspect the tool result in the transcript. The model is probably retrying
because the server returned an error. When the budget is exhausted the GUI asks
whether to continue; stop there instead of raising `MAX_TOOL_ITERATIONS`,
because the limit is a safety net, not a per-task cap.

**The tool result is cut off**
Three different limits are involved:

| Limit | Value | Applies to |
| --- | --- | --- |
| `MAX_TOOL_RESULT_CHARS` | 20,000 | What is sent to the model |
| Result card | 8,000 | What is displayed |
| Argument card | 4,000 | What is displayed |

**Changes to `AGENTS.md` are ignored**
The file is re-read at the start of every turn, so no restart is needed — but a
turn that is already running keeps its snapshot. Check that `AGENTS_MD_PATH`
does not point elsewhere, and that it is not set to `none`.

**Edits inside a turn are not picked up by a running conversation**
That is expected: switching conversations, changing the model, and clearing
history are rejected while a request is running. Send the message after the
turn finishes, or press **Stop**.

---

See also: [Configuration](configuration.md) · [Usage](usage.md) · [MCP](mcp.md)
