# Agent loop

There is no agent framework. The loop lives in
`src/autodrc/app/agent/controller.py`
(`AgentController.send_message()` → `_run_turn()`). History, tool-call parsing,
function-response formatting, cancellation, and confirmation are all in that
file.

The DRC layer does **not** add a second loop. `DrcAgent` delegates the turn to
the controller and then runs Python-owned finalization.

## One turn, end to end

```text
append the user message to history
discover MCP tools and build provider-neutral tool specs
the DRC provider replaces the live catalog with the reviewed 28-tool allowlist

repeat up to MAX_TOOL_ITERATIONS times:
    ask the model with the full history + tool declarations
    append the model turn to history verbatim
    add the response's token usage to the turn totals

    if there are no function calls:
        return the final text (error if there is also no text)

    for each function call, in order:
        resolve the requested name back to an advertised tool
        reject unknown tools
        parse and validate the arguments against the advertised JSON Schema
        ask the user for confirmation, if enabled
        call the tool through the provider
        capture the result or the error

    append one user-role turn containing all function responses

if the budget is exhausted:
    ask the GUI whether to continue with another MAX_TOOL_ITERATIONS steps
    if declined, raise IterationLimitError
```

In a DRC turn, `DrcAgent` catches `IterationLimitError` and the DRC
`DrcBudgetError` and reports `STOPPED_NO_REPAIR` instead of surfacing a raw
error: the run is over, and no repair is claimed.

Multiple calls in one model response are executed **sequentially**, in the order
the model returned them. Tools may have side effects or depend on each other,
and the MCP server processes requests on a single connection.

Every outcome the model could have got wrong — unknown tool, malformed
arguments, failed validation, denied confirmation, tool exception — becomes an
error function response rather than an exception. The DRC provider also returns
V1-style JSON errors with the remaining budget so the model can recover.

## Where DRC fits

The controller calls `DrcToolProvider.list_tools()`, which:

1. discovers the live klink catalog;
2. verifies that every reviewed method exists and its required arguments are
   compatible;
3. returns synthetic `MCPTool` objects named and shaped like the V1 tools.

When the model calls one of those names, `DrcToolProvider.call_tool()` routes it
to `DrcPolicy.execute()`. The policy validates the arguments, prepares the
working copy on the first tool call, enforces budgets and the tab guard, and
maps the name to the real MCP method.

`run_full_drc` is virtual: the model sends `{}`; Python builds the trusted deck
include wrapper and calls `drc.run`. The model never sees or supplies Ruby.

## Finalization

After the controller returns, `DrcAgent` calls `DrcPolicy.finalize()`:

- if the last full DRC was clean and no edits happened since, report
  `ALREADY_DRC_CLEAN`;
- if the last full DRC was clean after edits, save the candidate, reopen it, run
  the full deck again, and report `DRC_REPAIR_SUCCESS` only on zero violations;
- otherwise, send at most one reminder asking the model to call a tool or reply
  with `FINAL:` and a blocker;
- verify that the original snapshot hash is unchanged;
- report `STOPPED_NO_REPAIR` or `RUN_FAILED` honestly instead of claiming
  success.

## Budgets

| Limit | Default | Owner |
| --- | ---: | --- |
| Model requests per turn | 150 (`MAX_TOOL_ITERATIONS`) | controller, with DRC policy cap |
| Total model requests in a DRC run | 150 | `BudgetedLLM` |
| Tool calls | 200 | `DrcToolProvider` / `DrcPolicy` |
| Full DRC runs | 35 | `autodrc.drc.run_full_drc` |
| Geometry edits + undo | 100 | `DrcPolicy` |
| Wall clock | 40 minutes | `BudgetedLLM` |

The GUI can extend the controller's step budget, but the DRC API budget remains
a hard limit. The edit and undo operations share one budget; undo does not
refund spent edits.

## System instruction

The DRC system instruction is the V1 prompt, followed by the initial budget and
the compact PDK layer map. It is built in `src/autodrc/app/drc/prompt.py`.
`LLM_SYSTEM_INSTRUCTION` can override it, but the DRC workflow is designed
around the built-in instruction.

---

See also: [DRC workflow](drc.md) · [Architecture](architecture.md) ·
[Security](security.md)
