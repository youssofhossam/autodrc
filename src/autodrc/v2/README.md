# autodrc

AI agent for Smart DRC Debugging & Verified Repair. It drives KLayout through
the **klink** MCP server and runs as a native desktop application
(**PySide6 / Qt 6**).

- Every EDA action — read, modify, query, DRC, LVS — goes through MCP tools that
  are discovered at runtime; no tool names are hardcoded.
- No agent framework: the tool loop is implemented directly in
  `app/agent/controller.py`.
- Built-in safety rails: JSON Schema validation of every call, confirmation
  before execution, and untrusted tool output kept out of the instruction
  stream.

---

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) (recommended) or plain `pip`
- A tool-calling model served by the Sovereign EG endpoint
- KLayout with the **klink** plugin, for layout and DRC tools

On Linux, Qt 6.5+ may also need `libxcb-cursor0`; see
[Troubleshooting](docs/troubleshooting.md).

## Installation

### 1. Clone the repo

```sh
git clone <repo-url> autodrc
cd autodrc/drc-harness
```

### 2. Install the dependencies

With `uv` (recommended):

```bash
uv sync
```

With plain `pip`:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 3. Configure the model

```bash
cp .env.example .env
```

Then set the two required values in `.env`:

```env
SOVEREIGN_API_KEY=your_key_here
SOVEREIGN_MODEL=your-model-name
```

The model must support tool calling. Every other variable is optional — see
[Configuration](docs/configuration.md).

### 4. Configure the MCP server

```bash
cp mcp_servers.example.json mcp_servers.json
```

Point `command` at the Python environment that has `klink` installed:

```json
{
  "servers": {
    "klink": {
      "command": "/path/to/klink-env/bin/python",
      "args": ["-m", "klink.mcp"]
    }
  }
}
```

KLayout must be running with the klink plugin for layout and DRC tools. See
[MCP](docs/mcp.md).

## Run

```bash
uv run autodrc
```

With an activated virtualenv instead:

```sh
python -m app.main
```

## Documentation

| Page | Contents |
| --- | --- |
| [Configuration](docs/configuration.md) | Environment variables and `mcp_servers.json` keys |
| [Usage](docs/usage.md) | GUI tour, keyboard shortcuts, confirmation, logs |
| [Architecture](docs/architecture.md) | Component diagram, project layout, limitations |
| [Agent loop](docs/agent-loop.md) | Tool loop, step budget, validation, system instruction |
| [MCP](docs/mcp.md) | How the MCP client connects and calls tools |
| [Security](docs/security.md) | What the model can and cannot do |
| [Development](docs/development.md) | Tests and the live server check |
| [Troubleshooting](docs/troubleshooting.md) | Common errors and fixes |

## License

MIT — see [LICENSE](../LICENSE).
