# Development

## Running the tests

```bash
uv run pytest -q
```

The suite covers:

| Requirement | Test |
| --- | --- |
| Normal conversation, no tools | `test_normal_conversation_without_tools` |
| Single tool invocation | `test_single_tool_invocation` |
| Sequential tool invocations | `test_multiple_sequential_tool_invocations` |
| Multiple calls in one response | `test_multiple_function_calls_in_one_response` |
| Tool execution failure | `test_tool_execution_failure_is_returned_to_the_model` |
| Unavailable MCP server | `test_unavailable_server_raises_connection_error`, `test_unavailable_mcp_server_fails_cleanly` |
| Iteration limit | `test_iteration_limit_is_enforced` |
| Context across messages | `test_conversation_context_preserved_across_messages` |
| History snapshot / restore | `test_history_snapshot_can_be_restored` |
| Model switching | `test_model_can_be_changed_between_requests` |
| GUI turn + tool activity | `test_window_connects_and_runs_a_turn_with_tool_activity` |
| GUI conversation switching | `test_new_chat_and_restore_preserve_transcript` |
| GUI error handling | `test_turn_failure_is_shown_inline_without_crashing` |
| Tool specs and name sanitization | `tests/test_tool_specs.py` |
| `AGENTS.md` re-read every turn | `tests/test_instructions.py`, `test_project_instructions_are_reread_for_every_turn` |
| Sovereign EG translation and errors | `tests/test_sovereign_client.py` |
| Configuration | `tests/test_config.py` |
| Markdown rendering and escaping | `tests/test_markdown.py` |
| Unknown/invalid/malformed calls | agent tests |
| Confirmation denial | `test_user_can_deny_a_tool_call` |

MCP and the model client are mocked in the agent and client tests. GUI tests use
a fake agent with offscreen Qt, so they run without a display and no dummy MCP
server is needed.

To run one file or one test:

```bash
uv run pytest tests/test_agent.py -q
uv run pytest tests/test_agent.py::test_iteration_limit_is_enforced -q
```

## Live check against the real server

The optional check below starts the configured MCP server, lists its tools, and
shuts it down. Run it from the project directory so the default
`mcp_servers.json` path resolves:

```bash
uv run python - <<'PY'
import asyncio
from app.mcp_client.client import MCPClient, load_server_configs

async def main():
    client = MCPClient(load_server_configs("mcp_servers.json"))
    await client.connect()
    try:
        tools = await client.list_tools()
        print(f"{len(tools)} tools discovered")
        for tool in tools[:10]:
            print("-", tool.name)
    finally:
        await client.close()

asyncio.run(main())
PY
```

This was verified locally. Tool counts depend on server state: 68 tools were
discovered while KLayout was unavailable, and 196 tools once a klink-enabled
KLayout session was running. A read-only discovery tool executed successfully.

The same check exercises the model client end to end when `SOVEREIGN_API_KEY`
and `SOVEREIGN_MODEL` are set: the endpoint receives the discovered
declarations, chooses a tool, the agent validates and executes it through MCP,
and the endpoint produces a final answer.

---

See also: [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)
