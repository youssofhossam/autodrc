from __future__ import annotations

import json
from pathlib import Path

import pytest

from autodrc.app.config import ConfigError, Settings
from autodrc.app.mcp_client.client import (
    MCPClient,
    MCPConfigError,
    MCPConnectionError,
    MCPServerConfig,
    load_server_configs,
)


def _base_env(**overrides: str) -> dict[str, str]:
    env = {
        "SOVEREIGN_API_KEY": "test-key",
        "SOVEREIGN_MODEL": "sovereign-test",
        "MCP_CONFIG_PATH": "servers.json",
    }
    env.update(overrides)
    return env


def test_settings_defaults_and_required_values() -> None:
    settings = Settings.from_env(_base_env())

    assert settings.sovereign_api_key == "test-key"
    assert settings.sovereign_model == "sovereign-test"
    assert settings.sovereign_base_url == "https://backend.sovereigneg.com/v1"
    assert settings.max_tool_iterations == 150
    assert settings.max_tool_result_chars == 60_000
    assert settings.confirm_tool_calls is True
    assert settings.temperature is None
    assert settings.system_instruction
    assert settings.sky130_drc_deck is None
    assert settings.pdk_knowledge_path.name == "sky130.json"

    with pytest.raises(ConfigError, match="SOVEREIGN_API_KEY"):
        Settings.from_env({**_base_env(), "SOVEREIGN_API_KEY": ""})
    with pytest.raises(ConfigError, match="SOVEREIGN_MODEL"):
        Settings.from_env({**_base_env(), "SOVEREIGN_MODEL": ""})


def test_drc_paths_and_legacy_key_alias() -> None:
    settings = Settings.from_env(
        {
            "SOVEREIGNEG_API_KEY": "legacy-key",
            "SOVEREIGN_MODEL": "sovereign-test",
            "SKY130_DRC_DECK": "~/decks/sky130A_mr.drc",
            "PDK_KNOWLEDGE_FILE": "pdk/sky130.json",
        }
    )

    assert settings.sovereign_api_key == "legacy-key"
    assert settings.sky130_drc_deck == Path("~/decks/sky130A_mr.drc").expanduser()
    assert settings.pdk_knowledge_path.is_absolute()
    assert settings.pdk_knowledge_path.name == "sky130.json"


def test_mcp_config_loads(tmp_path: Path) -> None:
    config_file = tmp_path / "servers.json"
    config_file.write_text(
        json.dumps(
            {
                "servers": {
                    "local": {
                        "command": "/usr/bin/python3",
                        "args": ["-m", "some.server"],
                        "env": {"EXAMPLE": "value"},
                        "connect_timeout": 5,
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    servers = load_server_configs(config_file)

    assert len(servers) == 1
    assert servers[0].name == "local"
    assert servers[0].command == "/usr/bin/python3"
    assert servers[0].args == ("-m", "some.server")
    assert servers[0].env == {"EXAMPLE": "value"}
    assert servers[0].connect_timeout == 5.0

    with pytest.raises(MCPConfigError, match="not found"):
        load_server_configs(tmp_path / "missing.json")


@pytest.mark.asyncio
async def test_unavailable_mcp_server_fails_cleanly() -> None:
    client = MCPClient(
        [
            MCPServerConfig(
                name="missing",
                command="/definitely/not/a/real/mcp-server",
                connect_timeout=3.0,
            )
        ]
    )

    with pytest.raises(MCPConnectionError, match="missing"):
        await client.connect()

    assert client.connected is False
    with pytest.raises(MCPConnectionError):
        await client.list_tools()
