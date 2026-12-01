"""Environment-based application configuration.

No credentials are ever written to logs or displayed by the GUI.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from autodrc import PROJECT_ROOT
from autodrc.app.drc.prompt import DRC_SYSTEM_PROMPT

DEFAULT_SYSTEM_INSTRUCTION = DRC_SYSTEM_PROMPT

PROVIDER = "sovereign"
DEFAULT_SOVEREIGN_BASE_URL = "https://backend.sovereigneg.com/v1"

_DEFAULT_CONFIG_PATH = PROJECT_ROOT / "mcp_servers.json"
_DEFAULT_PDK_PATH = PROJECT_ROOT / "pdk" / "sky130.json"


class ConfigError(RuntimeError):
    """An environment variable is missing or invalid."""


@dataclass(frozen=True)
class Settings:
    sovereign_api_key: str
    sovereign_model: str
    sovereign_base_url: str
    system_instruction: str
    temperature: float | None
    max_tool_iterations: int
    max_tool_result_chars: int
    confirm_tool_calls: bool
    mcp_config_path: Path
    sky130_drc_deck: Path | None
    pdk_knowledge_path: Path
    log_level: str

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env

        sovereign_key = (
            source.get("SOVEREIGN_API_KEY", "").strip()
            or source.get("SOVEG_API_KEY", "").strip()
            or source.get("SOVEREIGNEG_API_KEY", "").strip()
        )
        sovereign_model = (
            source.get("SOVEREIGN_MODEL", "").strip()
            or source.get("SOVEG_MODEL", "").strip()
        )

        if not sovereign_key:
            raise ConfigError(
                "SOVEREIGN_API_KEY is not set. Copy .env.example to .env and add "
                "the key provided for https://backend.sovereigneg.com."
            )
        if not sovereign_model:
            raise ConfigError(
                "SOVEREIGN_MODEL is not set. Set it to a model served by the "
                "Sovereign EG endpoint that supports tool calling."
            )

        system_instruction = (
            source.get("LLM_SYSTEM_INSTRUCTION", "").strip()
            or DEFAULT_SYSTEM_INSTRUCTION
        )

        temperature = _optional_float(
            _temperature_setting(source), "LLM_TEMPERATURE"
        )
        if temperature is not None and not 0.0 <= temperature <= 2.0:
            raise ConfigError("LLM_TEMPERATURE must be between 0.0 and 2.0.")

        max_iterations = _positive_int(
            source.get("MAX_TOOL_ITERATIONS", "150"), "MAX_TOOL_ITERATIONS"
        )
        max_result_chars = _positive_int(
            source.get("MAX_TOOL_RESULT_CHARS", "60000"), "MAX_TOOL_RESULT_CHARS"
        )
        if max_result_chars < 100:
            raise ConfigError("MAX_TOOL_RESULT_CHARS must be at least 100.")

        confirm = _parse_bool(
            source.get("MCP_CONFIRM_TOOL_CALLS", "true"), "MCP_CONFIRM_TOOL_CALLS"
        )

        raw_path = source.get("MCP_CONFIG_PATH", "").strip()
        config_path = Path(raw_path).expanduser() if raw_path else _DEFAULT_CONFIG_PATH

        raw_deck = source.get("SKY130_DRC_DECK", "").strip()
        deck_path = Path(raw_deck).expanduser() if raw_deck else None

        raw_pdk = source.get("PDK_KNOWLEDGE_FILE", "").strip()
        pdk_path = Path(raw_pdk).expanduser() if raw_pdk else _DEFAULT_PDK_PATH
        if not pdk_path.is_absolute():
            pdk_path = PROJECT_ROOT / pdk_path

        log_level = source.get("LOG_LEVEL", "INFO").strip().upper() or "INFO"

        base_url = (
            source.get("SOVEREIGN_BASE_URL", "").strip()
            or source.get("SOVEG_BASE_URL", "").strip()
            or DEFAULT_SOVEREIGN_BASE_URL
        ).rstrip("/")

        return cls(
            sovereign_api_key=sovereign_key,
            sovereign_model=sovereign_model,
            sovereign_base_url=base_url,
            system_instruction=system_instruction,
            temperature=temperature,
            max_tool_iterations=max_iterations,
            max_tool_result_chars=max_result_chars,
            confirm_tool_calls=confirm,
            mcp_config_path=config_path,
            sky130_drc_deck=deck_path,
            pdk_knowledge_path=pdk_path,
            log_level=log_level,
        )

    @property
    def api_key_configured(self) -> bool:
        """Whether an API key is set (never the key itself)."""

        return bool(self.sovereign_api_key)


def _temperature_setting(source: Mapping[str, str]) -> str | None:
    generic = source.get("LLM_TEMPERATURE")
    if generic is not None and generic.strip():
        return generic
    return source.get("SOVEREIGN_TEMPERATURE")


def _optional_float(raw: str | None, name: str) -> float | None:
    if raw is None or not raw.strip():
        return None
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number.") from exc


def _positive_int(raw: str, name: str) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer.") from exc
    if value < 1:
        raise ConfigError(f"{name} must be at least 1.")
    return value


def _parse_bool(raw: str, name: str) -> bool:
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{name} must be true or false.")
