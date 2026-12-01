"""Provider-neutral conversation history and model output shapes.

The agent loop never talks to a provider SDK type. Clients translate between
these dataclasses and whatever wire format their endpoint expects.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class FunctionCall:
    """One tool call requested by the model."""

    name: str
    arguments: Any = field(default_factory=dict)
    id: str | None = None


@dataclass
class FunctionResponse:
    """The result (or error) sent back for one :class:`FunctionCall`."""

    name: str
    response: dict[str, Any] = field(default_factory=dict)
    id: str | None = None


@dataclass
class Part:
    """One piece of a conversation turn."""

    text: str | None = None
    function_call: FunctionCall | None = None
    function_response: FunctionResponse | None = None
    thought: bool = False


@dataclass(frozen=True)
class TokenUsage:
    """Token counts reported by one model request."""

    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def __add__(self, other: object) -> TokenUsage:
        if not isinstance(other, TokenUsage):
            return NotImplemented
        return TokenUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
        )

    def __bool__(self) -> bool:
        return bool(self.input_tokens or self.output_tokens)


@dataclass
class Content:
    """One conversation turn. ``role`` is ``"user"`` or ``"model"``."""

    role: str
    parts: list[Part] = field(default_factory=list)
    # Usage reported by the provider for this model turn, when available.
    usage: TokenUsage | None = None
