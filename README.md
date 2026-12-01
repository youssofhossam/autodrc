# AutoDRC — Autonomous DRC Debugging & Verified Repair

AutoDRC is an AI-powered system designed to assist with debugging and repairing Design Rule Check (DRC) violations in analog IC layouts.

The project aims to identify violation patterns, analyze their root causes, suggest appropriate repairs, and verify proposed changes through design verification tools.

---
## How to Install
### Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) (recommended)
- A tool-calling model served by the Sovereign EG endpoint
- KLayout with the **klink** plugin, for layout and DRC tools
- The trusted `sky130A_mr.drc` deck, for example from an Efabless sky130
  installation

On Linux, Qt 6 may also need `libxcb-cursor0`; see
[Troubleshooting](docs/troubleshooting.md).

### Installation

```bash
git clone <repo-url> autodrc
cd autodrc
uv sync --all-groups
```

### Configuration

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

The suite covers the controller, LLM translation, MCP client, GUI, the reviewed
tool surface, PDK loading, the trusted deck wrapper, marker parsing, the DRC
policy, and the GUI-to-DRC-agent wiring. Live KLayout/DRC execution is a
separate manual smoke test; see [Development](docs/development.md).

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
  claimed for now.
- The configured deck is authoritative. PDK rule text is engineering reference,
  not a replacement DRC engine.
- The application does not claim a repair is clean unless the saved candidate
  passes the full deck in Python-owned verification.

## License

MIT — see [LICENSE](LICENSE).
