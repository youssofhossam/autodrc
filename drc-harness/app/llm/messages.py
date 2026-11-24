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


@dataclass
class Content:
    """One conversation turn. ``role`` is ``"user"`` or ``"model"``."""

    role: str
    parts: list[Part] = field(default_factory=list)
