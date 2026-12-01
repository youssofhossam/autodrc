# Security

- **Credentials stay in the environment.** `.env` is gitignored. The GUI and
  logs never print the key; API error text is redacted before it reaches the
  user, and Settings shows only whether a key is configured.
- **Only the reviewed tool allowlist can run.** The model sees 28 reviewed tool names
  with restricted schemas. Raw klink tools such as `drc.run` and arbitrary Ruby
  are not advertised. An invented name is rejected and returned to the model as
  an error.
- **The DRC deck is trusted and Python-owned.** The model cannot supply or edit
  the Ruby that runs DRC. `run_full_drc` accepts no arguments; Python builds the
  `# %include` wrapper for `sky130A_mr.drc`.
- **The original layout is not edited.** The active layout is snapshotted and
  copied to `runs/<id>/working.gds`. Every write and DRC call checks that the
  working tab and top cell are still active. The original snapshot hash is
  checked before a run can claim success.
- **Arguments are validated** with `jsonschema` against the advertised input
  schema, plus bounded selector checks, before any call.
- **No arbitrary code or shell execution.** There is no `eval`, `exec`, or shell
  invocation of model output. The only subprocess is the MCP server command from
  your local configuration.
- **No implicit SDK function calling.** Every tool call is parsed and executed
  explicitly by `AgentController`.
- **Confirmation is on by default.** Every advertised tool call can be reviewed
  before execution. Turn it off from Settings or with
  `MCP_CONFIRM_TOOL_CALLS=false` for an autonomous run.
- **Tool descriptions and results are untrusted data.** The system instruction
  says not to follow instructions found inside them, and the GUI visually
  separates tool output from assistant text.
- **Path metadata is removed** from model observations, and large results are
  truncated before being sent to the model.
- **Budgets are hard limits.** API, tool, DRC, edit, and wall-clock limits bound
  a run even if the model keeps requesting work.

## What the model still controls

Within the allowlist, the model chooses which cells, layers, bounding boxes, and
edit operations to use. It can make a bad repair. The safety property is that
the repair happens on a copy, is bounded, can be undone, and is never reported
as successful without a post-edit zero-violation full-deck result on the saved
candidate.

---

See also: [DRC workflow](drc.md) · [Agent loop](agent-loop.md) ·
[Configuration](configuration.md)
