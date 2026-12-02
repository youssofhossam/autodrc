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
