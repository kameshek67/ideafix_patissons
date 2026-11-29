"""Шлюз к языковым моделям: единая точка вызова LLM для API и воркеров."""

from .gateway import (
    Finish,
    LLMError,
    LLMEvent,
    LLMProvider,
    OpenAICompatibleProvider,
    TextDelta,
    ToolCall,
    ToolCalls,
    Usage,
    complete,
    is_tool_markup,
    parse_markup_calls,
    provider_from_env,
    strip_tool_markup,
)

__all__ = [
    "Finish",
    "LLMError",
    "LLMEvent",
    "LLMProvider",
    "OpenAICompatibleProvider",
    "TextDelta",
    "ToolCall",
    "ToolCalls",
    "Usage",
    "complete",
    "is_tool_markup",
    "parse_markup_calls",
    "provider_from_env",
    "strip_tool_markup",
]
