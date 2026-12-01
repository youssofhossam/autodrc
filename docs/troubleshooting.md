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

**`SKY130_DRC_DECK is not configured` / `Expected an existing sky130A_mr.drc`**
Set `SKY130_DRC_DECK` to the absolute path of the trusted deck. The file must be
named `sky130A_mr.drc`. The model cannot supply a deck or Ruby code.

**`No klink MCP server found` / `KLink tool missing`**
The connected server does not expose the reviewed contract. Check that
`mcp_servers.json` points at a klink-enabled environment and that KLayout is
running. The catalog check fails closed rather than silently exposing fewer
tools.

**`Working GDS tab is no longer active`**
You switched KLayout to another tab during a run. Select the working copy tab
(`runs/<id>/working.gds`) and retry. This guard prevents edits or DRC from
hitting the original layout.

**`Input snapshot changed unexpectedly`**
The original snapshot was modified during the run. The result is reported as
`RUN_FAILED`; do not treat the repair as verified.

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
because the server returned an error. When the controller budget is exhausted
the GUI asks whether to continue; the DRC backend still enforces its hard
150-request, 200-tool, 35-DRC, and 100-edit limits. The limits are safety nets,
not per-task targets.

**`STOPPED_NO_REPAIR` after a clean-looking answer**
The model's text is not evidence. autodrc only reports success after a
post-edit zero-violation full-deck result on the saved candidate. Read the
status line and the tool cards; run the live smoke procedure in
[Development](development.md) if the deck or KLayout state is uncertain.

**The tool result is cut off**
Three different limits are involved:

| Limit | Value | Applies to |
| --- | --- | --- |
| `MAX_TOOL_RESULT_CHARS` | 60,000 | What is sent to the model |
| Result card | 8,000 | What is displayed |
| Argument card | 4,000 | What is displayed |

**Edits inside a turn are not picked up by a running conversation**
That is expected: switching conversations, changing the model, and clearing
history are rejected while a request is running. Send the message after the
turn finishes, or press **Stop**.

---

See also: [Configuration](configuration.md) · [Usage](usage.md) · [MCP](mcp.md)
