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
# activate the .venv first
python src/autodrc/agent.py

# or with uv direct
uv run python src/autodrc/agent.py
```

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
