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
| `SOVEREIGN_API_KEY` | yes | — | Key for https://backend.sovereigneg.com (falls back to `SOVEG_API_KEY`, then the legacy name `SOVEREIGNEG_API_KEY`) |
| `SOVEREIGN_MODEL` | yes | — | Tool-capable Sovereign EG model name (falls back to `SOVEG_MODEL`) |
| `SOVEREIGN_BASE_URL` | no | `https://backend.sovereigneg.com/v1` | Override the API endpoint (falls back to `SOVEG_BASE_URL`) |
| `SKY130_DRC_DECK` | for DRC | — | Absolute path to the trusted `sky130A_mr.drc` |
| `PDK_KNOWLEDGE_FILE` | no | `pdk/sky130.json` | PDK reference data; relative paths resolve against the repo root |
| `LLM_SYSTEM_INSTRUCTION` | no | built-in DRC prompt | Override the base system instruction |
| `LLM_TEMPERATURE` | no | SDK default | 0.0–2.0; falls back to `SOVEREIGN_TEMPERATURE` |
| `MAX_TOOL_ITERATIONS` | no | `150` | Model requests per turn before the GUI asks to continue |
| `MAX_TOOL_RESULT_CHARS` | no | `60000` | Truncate huge MCP results sent to the model (minimum 100) |
| `MCP_CONFIRM_TOOL_CALLS` | no | `true` | Initial state of the confirmation checkbox |
| `MCP_CONFIG_PATH` | no | `mcp_servers.json` | Server configuration file |
| `LOG_LEVEL` | no | `INFO` | Python logging level |

The DRC backend also has fixed limits: 150 API requests, 200 tool calls, 35
full DRC runs, 100 geometry edits/undo operations, and a 40-minute wall clock
per turn. They are not environment variables; see [DRC workflow](drc.md).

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

Several servers can be configured at once, but autodrc uses the first one that
exposes the reviewed klink contract (`layout.info` and `drc.run`). Other
servers are connected but their tools are not advertised:

```json
{
  "servers": {
    "klink": {
      "command": "/path/to/klink-env/bin/python",
      "args": ["-m", "klink.mcp", "--profile", "read,write,verify"]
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
The `read,write,verify` profile is sufficient for the reviewed tool surface and
excludes the `escape` profile's arbitrary-code tools. autodrc still applies its
own 28-tool allowlist on top of whatever the server exposes.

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
