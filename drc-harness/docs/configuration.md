# Configuration

Two files configure the application:

- `.env` — model endpoint and application behaviour.
- `mcp_servers.json` — the MCP servers to launch.

Both live next to `pyproject.toml` and are gitignored. Templates are committed:
`.env.example` and `mcp_servers.example.json`.

---

## Environment variables

Start from the template:

```bash
cp .env.example .env
```

| Variable | Required | Default | Meaning |
| --- | --- | --- | --- |
| `SOVEREIGN_API_KEY` | yes | — | Key for https://backend.sovereigneg.com (falls back to `SOVEG_API_KEY`) |
| `SOVEREIGN_MODEL` | yes | — | Tool-capable Sovereign EG model name (falls back to `SOVEG_MODEL`) |
| `SOVEREIGN_BASE_URL` | no | `https://backend.sovereigneg.com/v1` | Override the API endpoint (falls back to `SOVEG_BASE_URL`) |
| `LLM_SYSTEM_INSTRUCTION` | no | built-in | Override the system instruction |
| `AGENTS_MD_PATH` | no | `AGENTS.md` | Project instructions appended to the system instruction and re-read on every turn; relative paths resolve against the repo root. `none` disables it |
| `LLM_TEMPERATURE` | no | SDK default | 0.0–2.0; falls back to `SOVEREIGN_TEMPERATURE` |
| `MAX_TOOL_ITERATIONS` | no | `1000` | Model requests per turn before the GUI asks to continue |
| `MAX_TOOL_RESULT_CHARS` | no | `20000` | Truncate huge MCP results sent to the model (minimum 100) |
| `MCP_CONFIRM_TOOL_CALLS` | no | `true` | Initial state of the confirmation checkbox |
| `MCP_CONFIG_PATH` | no | `mcp_servers.json` | Server configuration file |
| `LOG_LEVEL` | no | `INFO` | Python logging level |

Sovereign EG is served through an OpenAI-compatible endpoint. The model must
support tool calling.

**Precedence:** variables already set in the shell win over `.env`, and `.env`
wins over built-in defaults. The `SOVEG_*` names are only consulted when their
`SOVEREIGN_*` counterpart is unset.

The model can also be changed for the current session from
**Settings → Assistant**. The provider is fixed to Sovereign EG; `.env` is the
source of truth again on the next launch.

---

## `mcp_servers.json`

Copy the template and edit the command:

```bash
cp mcp_servers.example.json mcp_servers.json
```

Several servers can be configured at once:

```json
{
  "servers": {
    "klink": {
      "command": "/path/to/klink-env/bin/python",
      "args": ["-m", "klink.mcp"]
    },
    "notes": {
      "command": "/usr/bin/python3",
      "args": ["/home/ig/tools/notes_server.py"],
      "env": {"NOTES_DIR": "/home/ig/notes"},
      "cwd": "/home/ig/tools"
    }
  }
}
```

Entry keys:

| Key | Required | Default | Meaning |
| --- | --- | --- | --- |
| `command` | yes | — | Executable, ideally absolute |
| `args` | no | `[]` | List of command arguments |
| `env` | no | SDK default env | Environment for the server process. When set, it **replaces** the SDK default environment; `$VAR` references are expanded |
| `cwd` | no | inherited | Working directory for the server process |
| `transport` | no | `stdio` | Only `stdio` is implemented |
| `connect_timeout` | no | `20` | Seconds to wait for initialization |

`command` must point at the Python environment where the server package is
installed — for klink, the environment that answers `python -m klink.mcp`.

A missing or unreadable file is reported at startup with the path it tried.

---

## Logs

No configuration is needed, but `LOG_LEVEL` changes how much is written:

```text
${XDG_STATE_HOME:-~/.local/state}/autodrc/app.log
```

The file rotates at 2 MB with three backups. **Settings → Open log folder**
opens the folder.

---

See also: [Usage](usage.md) · [MCP](mcp.md) · [Troubleshooting](troubleshooting.md)
