# Development

## Running the tests

```bash
uv sync --all-groups
uv run pytest -q
```

The suite uses fakes for MCP and the model endpoint. GUI tests use offscreen Qt,
so no display and no running KLayout are required.

| Area | Tests |
| --- | --- |
| Controller turn, tool calls, cancellation, budgets | `tests/test_agent.py` |
| OpenAI-compatible translation, history, redaction, tool declarations | `tests/test_sovereign_client.py` |
| Configuration and MCP connection failure | `tests/test_config.py` |
| GUI turn with tool activity | `tests/test_gui.py` |
| Markdown escaping and link schemes | `tests/test_markdown.py` |
| V1 tool allowlist and validation | `tests/test_drc_tools.py` |
| PDK loading and rule selection | `tests/test_drc_knowledge.py` |
| Trusted deck wrapper and `.lyrdb` parsing | `tests/test_drc_deck.py` |
| Working copy, budgets, DRC gating, finalization | `tests/test_drc_policy.py` |
| Allowlist catalog and GUI-to-DRC wiring | `tests/test_drc_agent.py` |

Run one file or one test:

```bash
uv run pytest tests/test_drc_policy.py -q
uv run pytest tests/test_drc_agent.py::test_drc_agent_runs_through_one_controller_loop -q
```

## Import and build checks

```bash
uv run python -c "from autodrc.app.main import main"
uv run python -m compileall -q src/autodrc
uv build
```

## Live MCP discovery

This optional check starts the configured MCP server and lists its tools. It
does not modify a layout.

```bash
uv run python - <<'PY'
import asyncio
from autodrc.app.mcp_client.client import MCPClient, load_server_configs

async def main():
    client = MCPClient(load_server_configs("mcp_servers.json"))
    await client.connect()
    try:
        tools = await client.list_tools()
        print(f"{len(tools)} live tools discovered")
        for tool in tools[:10]:
            print("-", tool.name)
    finally:
        await client.close()

asyncio.run(main())
PY
```

## Live DRC smoke procedure

Live DRC is **not** covered by the automated suite and must not be reported as
passing unless it is actually run.

1. Start KLayout with the klink plugin and open a known layout.
2. Select the design's top cell.
3. Configure `SKY130_DRC_DECK` to an existing `sky130A_mr.drc`.
4. Start `autodrc`, ask it to run DRC, and confirm the tool cards show the
   working copy and the trusted deck.
5. Verify that `runs/<id>/input_snapshot.*` is unchanged and that the final
   status is only `DRC_REPAIR_SUCCESS` after a saved-candidate re-run.

Record the KLayout/klink versions, the deck path, the layout, and the observed
status. If KLayout is not connected, mark the check `NOT RUN`, not `PASS`.

---

See also: [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)
