# Usage

## GUI overview

- **Sidebar** — conversation history, sorted newest first. Create, select,
  rename, and delete conversations from the list or its context menu.
- **Chat area** — distinct user bubbles, assistant Markdown (headings, lists,
  tables, links, syntax-highlighted code), and inline error cards. Each
  assistant reply shows the turn's input and output token counts next to the
  model name (hover for the total).
- **Composer** — multiline, auto-growing input. **Enter** sends;
  **Shift+Enter** inserts a newline. Send is disabled while a turn is running;
  its place is taken by a **Stop** button that interrupts the assistant
  (`Esc` as well).
- **Tool activity** — every MCP call appears as a collapsible card showing the
  server, tool, arguments, status (pending/running/completed/failed), and the
  result. Cards can auto-expand from Settings. Only the reviewed 28 DRC tools
  are advertised, even when klink exposes more.
- **Settings** (`Ctrl+,`) — provider, current model, API-key status, MCP server
  list and connection state, tool count, confirmation behavior, auto-expand,
  and the log-file path.
- **Tool confirmation** — enabled by default; denying a call returns an error
  response to the model instead of executing it.

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| `Enter` | Send the message |
| `Shift+Enter` | Insert a newline |
| `Esc` | Stop the running turn |
| `Ctrl+N` | New conversation |
| `Ctrl+B` | Show/hide the sidebar |
| `Ctrl+L` | Focus the composer |
| `Ctrl+,` | Open Settings |

## A DRC run

1. Open the design in KLayout and select its top cell.
2. In autodrc, ask for a DRC task, for example
   “Run DRC and repair the violations.”
3. The first tool call snapshots the active layout and opens
   `runs/<id>/working.gds` in a new tab. All edits and DRC runs use that tab.
4. Review the tool cards. `run_full_drc` uses the trusted deck configured by
   `SKY130_DRC_DECK`; the model cannot supply Ruby.
5. When the model stops, Python verifies the result. A clean post-edit DRC is
   followed by a save, reload, and second full-deck run. The final message shows
   `DRC_REPAIR_SUCCESS`, `ALREADY_DRC_CLEAN`, `STOPPED_NO_REPAIR`, or
   `RUN_FAILED`.

If the model stops without a tool call, autodrc sends one reminder. It does not
loop forever: the API, tool, DRC, edit, and wall-clock budgets are enforced by
the backend.

## Changing the model

Open **Settings → Assistant** and type a model name. The name is passed to the
endpoint as-is and must support tool calling. A change applies to the next
message, not to a turn that is already running.

The provider is fixed to Sovereign EG. `.env` is the source of truth on the
next launch, so a session-level change does not persist.

## Tool confirmation

Confirmation is on by default because MCP tool semantics are external and
unknown. The dialog shows the tool, its server, and the arguments, and offers
to stop asking for the rest of the session.

- Denying a call does not abort the turn: the model receives
  `{"error": "The user denied this tool call."}` and can try something else.
- The dialog waits for your answer; there is no timeout.
- The setting is stored with the application's Qt settings, so turning
  confirmation off survives a restart. `MCP_CONFIRM_TOOL_CALLS` sets the
  initial value.

## Interrupting a turn

**Stop** cancels the running turn. If the interruption lands in the middle of a
tool round, every unanswered call is closed with
`The user interrupted this tool call.` so the conversation history stays valid
and the next message can be sent immediately.

## Step budget

`MAX_TOOL_ITERATIONS` (default `150`) caps model requests per turn. When the
budget is exhausted the app asks whether to continue with another full budget;
declining ends the turn. In a DRC task the backend reports
`STOPPED_NO_REPAIR`; it also enforces a hard 150-request run budget, so
continuing cannot exceed it. See [Agent loop](agent-loop.md#budgets).

## Tool card display limits

Long values are truncated for display only; the model still receives up to
`MAX_TOOL_RESULT_CHARS` characters:

- 8,000 characters per tool result,
- 4,000 characters per tool argument.

## Logging

Technical details are written to:

```text
${XDG_STATE_HOME:-~/.local/state}/autodrc/app.log
```

The file rotates at 2 MB with three backups, and the level is controlled by
`LOG_LEVEL`. Credentials are never written there. At `INFO`, the log records
the token usage of every model request and the input/output totals for each
completed turn.

---

See also: [Configuration](configuration.md) · [Troubleshooting](troubleshooting.md)
