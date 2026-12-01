# AutoDRC — Autonomous DRC Debugging & Verified Repair

AutoDRC is a PySide6 desktop agent that investigates SKY130 DRC violations in
KLayout, applies bounded geometry repairs to an isolated working copy, and
verifies the saved result with the same trusted DRC deck.

The project combines two earlier implementations into one application:

- the **V1 DRC agent** for the trusted deck, PDK knowledge, the reviewed
  tool allowlist, working-copy isolation, and final saved-file verification;
- the **V2 desktop app** for the Qt GUI, MCP client, OpenAI-compatible LLM
  client, conversation handling, tests, and documentation.

There is exactly one agent loop: `src/autodrc/app/agent/controller.py`.
DRC-specific rules live in `src/autodrc/app/drc/` and are called by that loop.
The GUI never runs a second loop and never talks to KLayout directly.

## What it preserves

- **Trusted DRC deck.** The model never sees or supplies Ruby. Python builds the
  `sky130A_mr.drc` include wrapper and calls `drc.run`.
- **Isolated working copy.** The active layout is snapshotted, copied to
  `runs/<id>/working.gds`, and opened in a new tab. The original snapshot hash is
  checked before a run can claim success.
- **Reviewed tool surface.** Only the 28 V1 tool names are advertised, with
  restricted JSON schemas. `drc.run` and arbitrary Ruby are hidden.
- **PDK knowledge.** `pdk/sky130.json` supplies layer mappings and rule
  definitions; selected rules are attached to DRC observations.
- **Verification.** A clean post-edit DRC is followed by a save, reload, and
  second full-deck run before `DRC_REPAIR_SUCCESS` is reported.
- **Budgets and recovery.** API, tool, DRC, edit, and wall-clock limits match
  V1, including the shared edit/undo budget.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) (recommended)
- A tool-calling model served by the Sovereign EG endpoint
- KLayout with the **klink** plugin, for layout and DRC tools
- The trusted `sky130A_mr.drc` deck, for example from an Efabless sky130
  installation

On Linux, Qt 6 may also need `libxcb-cursor0`; see
[Troubleshooting](docs/troubleshooting.md).

## Installation

```bash
git clone <repo-url> autodrc
cd autodrc
uv sync --all-groups
```

## Configuration

```bash
cp .env.example .env
cp mcp_servers.example.json mcp_servers.json
```

Set the required values in `.env`:

```env
SOVEREIGN_API_KEY=your_key_here
SOVEREIGN_MODEL=your-tool-calling-model
SKY130_DRC_DECK=/absolute/path/to/sky130A_mr.drc
```

Point `mcp_servers.json` at the Python environment that has `klink` installed.
The example uses the `read,write,verify` profile; the `escape` profile is not
needed by the reviewed tool surface.

KLayout must be running with the klink plugin. See
[Configuration](docs/configuration.md) and [MCP](docs/mcp.md).

## Run

```bash
uv run autodrc
```

## Tests

```bash
uv run pytest -q
```

The suite covers the controller, LLM translation, MCP client, GUI, the V1 tool
surface, PDK loading, the trusted deck wrapper, marker parsing, the DRC policy,
and the GUI-to-DRC-agent wiring. Live KLayout/DRC execution is a separate manual
smoke test; see [Development](docs/development.md).

## Documentation

| Page | Contents |
| --- | --- |
| [Configuration](docs/configuration.md) | Environment variables and `mcp_servers.json` keys |
| [Usage](docs/usage.md) | GUI tour, keyboard shortcuts, confirmation, logs |
| [Architecture](docs/architecture.md) | Component diagram, project layout, data flow |
| [DRC workflow](docs/drc.md) | Working copy, tool allowlist, PDK, final verification |
| [Agent loop](docs/agent-loop.md) | The one tool loop and how DRC policy plugs into it |
| [MCP](docs/mcp.md) | How the MCP client connects and calls tools |
| [Security](docs/security.md) | What the model can and cannot do |
| [Development](docs/development.md) | Tests and the live smoke procedure |
| [Troubleshooting](docs/troubleshooting.md) | Common errors and fixes |

## Scope

- SKY130 only. The DRC runner is intentionally not technology-generic.
- DRC only. The agent is instructed not to request LVS, and no LVS result is
  claimed.
- The configured deck is authoritative. PDK rule text is engineering reference,
  not a replacement DRC engine.
- The application does not claim a repair is clean unless the saved candidate
  passes the full deck in Python-owned verification.

## License

MIT — see [LICENSE](LICENSE).
