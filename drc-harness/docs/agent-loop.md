# Agent loop

There is no agent framework. The loop lives in
`app/agent/controller.py` (`AgentController.send_message()` →
`_run_turn()`), and history, tool-call parsing, and function-response
formatting are all in that file.

## One turn, end to end

```text
append the user message to history
discover MCP tools and build provider-neutral tool specs
read the project instructions (AGENTS.md) once for this turn

repeat up to MAX_TOOL_ITERATIONS times:
    ask the model with the full history + tool declarations
    append the model turn to history verbatim
    add the response's token usage to the turn totals

    if there are no function calls:
        return the final text (error if there is also no text)

    for each function call, in order:
        resolve the requested name back to a discovered MCP tool
        reject unknown tools
        parse and validate the arguments against the MCP JSON Schema
        ask the user for confirmation, if enabled
        call the tool through MCP
        capture the result or the error

    append one user-role turn containing all function responses

if the budget is exhausted:
    ask the GUI whether to continue with another MAX_TOOL_ITERATIONS steps
    if declined, raise IterationLimitError
```

Multiple calls in one model response are executed **sequentially**, in the order
the model returned them. That is intentional: tools may have side effects or
depend on each other, and the MCP server processes requests on a single
connection.

Every outcome the model could have got wrong — unknown tool, malformed
arguments, failed validation, denied confirmation, tool exception — becomes an
`{"error": ...}` function response rather than an exception. The model can then
correct itself or explain the failure. Nothing is silently swallowed.

## Step budget

`MAX_TOOL_ITERATIONS` (default `1000`) limits how many model requests one turn
may make. It is a safety net against a model that retries a failing tool
forever, not a per-task limit.

When the budget is exhausted, the GUI asks whether to continue; agreeing grants
another `MAX_TOOL_ITERATIONS` steps. Without a continue callback (tests, batch
use) the limit is hard and the turn raises `IterationLimitError`.

## Token usage

OpenAI-compatible completions report usage per request. The client stores it on
the model `Content`, and the controller sums it across every request in a turn.
When the turn ends — normally, by error, or by interruption — the controller
logs the per-request counts and the turn totals, then emits a `UsageEvent` so
the GUI can show `input in · output out` beside the assistant reply.

## Conversation history

History is a `list[Content]` of provider-neutral dataclasses from
`app/llm/messages.py`. A `Content` has a role and a list of `Part`s, where each
part carries text, a `FunctionCall`, or a `FunctionResponse`. The model turn is
stored **verbatim** so tool-call IDs survive and can be echoed back with their
results.

History spans turns: earlier messages and earlier tool results stay in context
until the conversation is cleared.

- **Snapshots.** The GUI keeps one `snapshot_history()` per conversation and
  calls `restore_history()` when switching. Snapshots are deep copies and
  opaque to the GUI.
- **Interruptions.** If a turn is cancelled mid-round, `_settle_interrupted_turn()`
  closes every unanswered call with an error response so the next request is
  still valid. A turn cancelled before the model replied at all leaves no
  trace.

## Tool specs and validation

MCP servers describe arguments with JSON Schema, and the endpoint accepts that
schema unchanged. `app/llm/schema.py` therefore does **no schema conversion**.
It only:

- sanitizes function names to what the function-calling API accepts;
- makes colliding names unique deterministically
  (`server__tool`, then `_2`, `_3`, …);
- prefixes each description with the MCP server name;
- keeps a map from the API-facing name back to the original MCP tool.

Example MCP schema:

```json
{
  "type": "object",
  "properties": {
    "layer": {"type": "string"},
    "count": {"type": "integer", "minimum": 1, "maximum": 10}
  },
  "required": ["layer"],
  "additionalProperties": false
}
```

is sent to the endpoint as-is under the tool's `parameters`. Names such as
`klink.find_tools` become `klink_find_tools`, and the bidirectional map lets the
agent execute the original MCP tool. Validation still runs against the **raw**
schema from the server, so sanitization never weakens argument checks.

## Project instructions (`AGENTS.md`)

This harness treats `AGENTS.md` as binding instructions for the repository. It
appends the file to the built-in system instruction and re-reads it **once per
turn**, before the first model request. So:

- every conversation (new, restored, or switched to) sees the current rules;
- edits apply on the next message, without restarting the app;
- a whole turn uses one consistent snapshot, even when it makes several model
  requests.

A missing or unreadable file never fails a turn: the assistant falls back to the
built-in instruction and logs a warning. Set `AGENTS_MD_PATH` to point at a
different file, or to `none` to disable loading.

Because the file is injected as trusted instruction text, treat editing it as
equivalent to changing code.

## Adding another transport

Only STDIO is implemented. To add Streamable HTTP or SSE:

1. Add a transport discriminator plus URL/headers to `MCPServerConfig`.
2. In `_ServerConnection._run()`, choose the matching MCP SDK context manager
   (`streamablehttp_client` or `sse_client`) instead of `stdio_client`.
3. Keep the owner-task pattern so the transport is entered and exited by the
   same task.

Nothing else in the app needs to change.

---

See also: [MCP](mcp.md) · [Architecture](architecture.md) · [Security](security.md)
