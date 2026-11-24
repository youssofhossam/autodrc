from __future__ import annotations

from pathlib import Path

import pytest

from app.config import ConfigError, Settings
from app.instructions import DEFAULT_INSTRUCTIONS_PATH


def _base_env(**overrides: str) -> dict[str, str]:
    env = {
        "SOVEREIGN_API_KEY": "test-key",
        "SOVEREIGN_MODEL": "sovereign-test",
        "MCP_CONFIG_PATH": "servers.json",
    }
    env.update(overrides)
    return env


def test_defaults() -> None:
    settings = Settings.from_env(_base_env())

    assert settings.sovereign_api_key == "test-key"
    assert settings.sovereign_model == "sovereign-test"
    assert settings.sovereign_base_url == "https://backend.sovereigneg.com/v1"
    assert settings.max_tool_iterations == 1000
    assert settings.max_tool_result_chars == 20_000
    assert settings.confirm_tool_calls is True
    assert settings.temperature is None
    assert settings.system_instruction
    assert settings.api_key_configured is True


def test_missing_api_key_is_clear() -> None:
    with pytest.raises(ConfigError, match="SOVEREIGN_API_KEY"):
        Settings.from_env({**_base_env(), "SOVEREIGN_API_KEY": ""})


def test_missing_model_is_clear() -> None:
    with pytest.raises(ConfigError, match="SOVEREIGN_MODEL"):
        Settings.from_env({**_base_env(), "SOVEREIGN_MODEL": ""})


def test_invalid_temperature() -> None:
    with pytest.raises(ConfigError, match="between 0.0 and 2.0"):
        Settings.from_env(_base_env(SOVEREIGN_TEMPERATURE="9"))


def test_invalid_boolean() -> None:
    with pytest.raises(ConfigError, match="true or false"):
        Settings.from_env(_base_env(MCP_CONFIRM_TOOL_CALLS="maybe"))


def test_generic_system_instruction_wins() -> None:
    assert (
        Settings.from_env(_base_env(LLM_SYSTEM_INSTRUCTION="custom")).system_instruction
        == "custom"
    )
    assert Settings.from_env(_base_env()).system_instruction  # built-in default


def test_project_instructions_default_to_the_repository_agents_file() -> None:
    settings = Settings.from_env(_base_env())

    assert settings.instructions_path == DEFAULT_INSTRUCTIONS_PATH
    assert settings.instructions_path.name == "AGENTS.md"


def test_project_instructions_path_can_be_overridden() -> None:
    settings = Settings.from_env(_base_env(AGENTS_MD_PATH="docs/AGENTS.md"))

    assert settings.instructions_path == (
        DEFAULT_INSTRUCTIONS_PATH.parent / "docs/AGENTS.md"
    )

    absolute = Settings.from_env(_base_env(AGENTS_MD_PATH="/tmp/other-AGENTS.md"))
    assert absolute.instructions_path == Path("/tmp/other-AGENTS.md")


def test_project_instructions_can_be_disabled() -> None:
    assert Settings.from_env(_base_env(AGENTS_MD_PATH="none")).instructions_path is None


def test_confirmation_can_be_disabled() -> None:
    settings = Settings.from_env(_base_env(MCP_CONFIRM_TOOL_CALLS="false"))

    assert settings.confirm_tool_calls is False


def test_sovereign_falls_back_to_soveg_variables() -> None:
    settings = Settings.from_env(
        {
            "SOVEG_API_KEY": "legacy-key",
            "SOVEG_MODEL": "legacy-model",
            "SOVEG_BASE_URL": "https://example.com/v1",
            "MCP_CONFIG_PATH": "servers.json",
        }
    )

    assert settings.sovereign_api_key == "legacy-key"
    assert settings.sovereign_model == "legacy-model"
    assert settings.sovereign_base_url == "https://example.com/v1"


def test_base_url_is_stripped() -> None:
    settings = Settings.from_env(
        _base_env(SOVEREIGN_BASE_URL="https://example.com/api/")
    )

    assert settings.sovereign_base_url == "https://example.com/api"


def test_llm_temperature_overrides_the_provider_specific_value() -> None:
    settings = Settings.from_env(
        _base_env(LLM_TEMPERATURE="0.4", SOVEREIGN_TEMPERATURE="0.9")
    )

    assert settings.temperature == 0.4


def test_provider_specific_temperature_is_a_fallback() -> None:
    assert Settings.from_env(_base_env(SOVEREIGN_TEMPERATURE="0.6")).temperature == 0.6


def test_factory_builds_the_sovereign_client() -> None:
    from app.llm import SovereignClient, create_llm

    settings = Settings.from_env(_base_env())

    client = create_llm(settings)
    assert isinstance(client, SovereignClient)
    assert client.model == "sovereign-test"

    other = create_llm(settings, model="another-model")
    assert other.model == "another-model"
