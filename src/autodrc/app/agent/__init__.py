"""Agent layer: conversation state and the manual tool-calling loop."""

from autodrc.app.agent.controller import (
    AgentController,
    AgentError,
    ConfirmationCallback,
    EventSink,
    IterationLimitError,
    LLMClient,
    ToolProvider,
    validate_tool_arguments,
)
from autodrc.app.agent.events import (
    AgentEvent,
    AssistantEvent,
    StatusEvent,
    ToolCallEvent,
    ToolResultEvent,
)

__all__ = [
    "AgentController",
    "AgentError",
    "AgentEvent",
    "AssistantEvent",
    "ConfirmationCallback",
    "EventSink",
    "IterationLimitError",
    "LLMClient",
    "StatusEvent",
    "ToolCallEvent",
    "ToolProvider",
    "ToolResultEvent",
    "validate_tool_arguments",
]
