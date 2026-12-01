"""Build the LLM client for the configured endpoint."""

from __future__ import annotations

from autodrc.app.config import Settings
from autodrc.app.llm.sovereign import SovereignClient

LLMClient = SovereignClient


def create_llm(settings: Settings, *, model: str | None = None) -> SovereignClient:
    """Return a client for the Sovereign EG endpoint."""

    chosen_model = (model or "").strip() or settings.sovereign_model
    return SovereignClient(
        api_key=settings.sovereign_api_key,
        model=chosen_model,
        base_url=settings.sovereign_base_url,
        system_instruction=settings.system_instruction,
        temperature=settings.temperature,
    )
