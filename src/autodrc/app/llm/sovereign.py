"""Sovereign EG adapter built on the OpenAI-compatible chat completions API.

Sovereign EG exposes an OpenAI-compatible endpoint at
``https://backend.sovereigneg.com/v1``. The chat-completions translation lives
in :mod:`app.llm.openai_compat`; this module supplies the endpoint and
Sovereign-specific environment-variable names.
"""

from __future__ import annotations

from autodrc.app.config import DEFAULT_SOVEREIGN_BASE_URL
from autodrc.app.llm.openai_compat import OpenAICompatClient, OpenAICompatError


class SovereignError(OpenAICompatError):
    """A Sovereign EG request failed. Messages never contain the API key."""


class SovereignClient(OpenAICompatClient):
    provider_name = "Sovereign EG"
    api_key_env = "SOVEREIGN_API_KEY"
    model_env = "SOVEREIGN_MODEL"
    error_class = SovereignError

    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        base_url: str = DEFAULT_SOVEREIGN_BASE_URL,
        system_instruction: str | None = None,
        temperature: float | None = None,
    ) -> None:
        super().__init__(
            api_key,
            model,
            base_url=base_url,
            system_instruction=system_instruction,
            temperature=temperature,
        )
