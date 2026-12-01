# Development

## Running the tests

```bash
uv run pytest -q
```

The suite keeps one test per real boundary and every safety rail:

| Requirement | Test |
| --- | --- |
| Normal turn, tool invocation, discovery | `test_single_tool_invocation` |
| Multiple calls in one response | `test_multiple_function_calls_in_one_response` |
| Tool execution failure | `test_tool_execution_failure_is_returned_to_the_model` |
| Unknown tool, invalid arguments, denied confirmation | `test_calls_are_blocked_when_invalid_or_denied` |
| Iteration limit | `test_iteration_limit_is_enforced` |
| Interrupting a tool call | `test_interrupting_a_tool_call_leaves_a_valid_history` |
| Provider text / tool-call / usage translation | `test_completion_is_translated` |
| History translation | `test_history_is_translated_to_openai_messages` |
| API-key redaction | `test_errors_are_redacted` |
| Tool declarations and name sanitization | `test_tool_declarations_are_valid` |
| Configuration defaults and required values | `test_settings_defaults_and_required_values` |
| MCP server configuration | `test_mcp_config_loads` |
| Unavailable MCP server | `test_unavailable_mcp_server_fails_cleanly` |
| GUI turn with tool activity | `test_window_connects_and_runs_a_turn_with_tool_activity` |
| Markdown escaping and link schemes | `test_untrusted_html_is_escaped` |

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
