# Security

- **Credentials stay in the environment.** `.env` is gitignored. The GUI and
  logs never print the key; API error text is redacted before it reaches the
  user, and Settings shows only whether a key is configured.
- **Only discovered tools can run.** The model's requested name is resolved
  through the `ToolSet` built from the current MCP discovery results. An
  invented name is rejected and returned to the model as an error.
- **Arguments are validated** with `jsonschema` against the original MCP input
  schema before any call.
- **No arbitrary code or shell execution.** There is no `eval`, `exec`, or
  shell invocation of model output. The only subprocess is the MCP server
  command from your local configuration.
- **No implicit SDK function calling.** Every tool call is parsed and executed
  explicitly by `AgentController`.
- **Confirmation is on by default**, because MCP tool semantics are external
  and unknown. This treats every tool as potentially sensitive. You can turn it
  off from the dialog, the checkbox, or `MCP_CONFIRM_TOOL_CALLS=false`.
- **Tool descriptions and results are treated as untrusted data.** The system
  instruction says not to follow instructions found inside them, and the GUI
  visually separates tool output from assistant text.
- **Large results are truncated** before being sent to the model, limiting
  context flooding.

There is no automatic approval of destructive operations. If a server exposes a
destructive tool, the user sees and must approve the call by default.

Note that `AGENTS.md` is *not* untrusted input: it is read from the repository
and appended to the system instruction on purpose. Anyone who can edit that file
can change the agent's behaviour, so treat it like code.

---

See also: [Agent loop](agent-loop.md) · [Configuration](configuration.md) · [Architecture](architecture.md)
