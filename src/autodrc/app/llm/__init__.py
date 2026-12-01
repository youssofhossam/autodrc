"""LLM layer: the provider client and provider-neutral tool/history types."""

from autodrc.app.llm.factory import create_llm
from autodrc.app.llm.messages import Content, FunctionCall, FunctionResponse, Part
from autodrc.app.llm.openai_compat import OpenAICompatClient, OpenAICompatError
from autodrc.app.llm.schema import (
    ToolSet,
    ToolSpec,
    build_specs,
    build_tool_set,
    sanitize_function_name,
)
from autodrc.app.llm.sovereign import SovereignClient, SovereignError

__all__ = [
    "Content",
    "FunctionCall",
    "FunctionResponse",
    "OpenAICompatClient",
    "OpenAICompatError",
    "Part",
    "SovereignClient",
    "SovereignError",
    "ToolSet",
    "ToolSpec",
    "build_specs",
    "build_tool_set",
    "create_llm",
    "sanitize_function_name",
]
