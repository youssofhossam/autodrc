# Installtion 

- Clone the repo
```sh
git clone <repo-rul>
cd autodrc
```

- Install dependencies
```
uv sync
```
- set env varibales
```sh
cp .env.example .env
# set the required values
```

- Run

```sh
# interactive TUI (recommended)
uv run autodrc

# or, with the .venv activated
autodrc

# pass the task directly
uv run autodrc --prompt "Repair the DRC violations in the open layout"

# original headless terminal output
uv run python src/autodrc/agent.py

# or force headless mode through the console script
uv run autodrc --no-tui
```

In the TUI, tool calls are shown as one-line entries. Click a tool call (or use
`ctrl+e` to expand/collapse all of them) to read its arguments and output.
`ctrl+q` quits after the run finishes.

## Remote logging (optional)

AutoDRC always writes its human-readable log to `logs.txt`. To also send each
run's log events to Langfuse, set the following in `.env`:

```sh
LANGFUSE_PUBLIC_KEY=...
LANGFUSE_SECRET_KEY=...
LANGFUSE_HOST=https://cloud.langfuse.com
DEVELOPER_NAME=your-name
```

`DEVELOPER_NAME` is required when the Langfuse keys are set;
