"""OpenAI-совместимый клиент: поток, вызовы инструментов, повторы и резервная модель.

Текст запросов не логируем. Повторяем и переходим на резервную модель только до первого
полученного события: иначе пользователь увидел бы ответ дважды.
"""

import asyncio
import json
import os
import re
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
import structlog

log = structlog.get_logger()

ATTEMPTS_PER_MODEL = 2
RETRY_DELAY = 0.5

# модели иногда пишут разметку вызова вместо текста: `<｜｜DSML｜｜ calls>`, `<|tool_call|>`,
# `<tool_call>` и их варианты с закрывающим тегом
TOOL_MARKUP = re.compile(
    r"<\s*/?\s*(?:"
    r"\|[^>]*?(?:tool|call|dsml)[^>]*?\|[^>]*"
    r"|｜｜[^>]*(?:DSML|tool|call)[^>]*"
    r"|(?:tool|function)[_\s-]?calls?\b[^>]*"
    r")\s*>",
    re.I,
)


def is_tool_markup(text: str) -> bool:
    """В тексте — сырая разметка вызова инструмента, а не ответ ученику."""
    return bool(TOOL_MARKUP.search(text))


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON-строка от модели: недоверенные данные


@dataclass(frozen=True)
class ToolCalls:
    calls: tuple[ToolCall, ...]


@dataclass(frozen=True)
class Usage:
    """Расход токенов обращения, если провайдер его отдаёт (последний кусок потока).

    cost — цена обращения, если провайдер считает её сам (OpenRouter: usage.cost).
    """

    prompt_tokens: int
    completion_tokens: int
    cost: float | None = None


@dataclass(frozen=True)
class Finish:
    """Почему модель закончила: stop, tool_calls или length (упёрлась в лимит токенов)."""

    reason: str


LLMEvent = TextDelta | ToolCalls | Usage | Finish


def strip_tool_markup(text: str) -> str:
    """Текст без разметки вызова: всё от первого тега до последнего (вместе со значениями
    параметров между ними) вырезается, оставшиеся одиночные теги тоже."""
    tags = list(TOOL_MARKUP.finditer(text))
    if not tags:
        return text.strip()
    kept = text[: tags[0].start()] + " " + text[tags[-1].end() :]
    return re.sub(r"[ \t]+\n", "\n", re.sub(r"\n{3,}", "\n\n", kept)).strip()


# вызов в разметке DeepSeek: <…DSML… invoke name="инструмент"> с параметрами
# <…DSML… parameter name="имя" string="true|false">значение</…>; string="false" — значение
# JSON (число, список, true), иначе строка
INVOKE = re.compile(
    r"<[^<>]*?\binvoke\s+name\s*=\s*[\"']([^\"']+)[\"'][^<>]*>(.*?)</[^<>]*?\binvoke\s*>",
    re.I | re.S,
)
PARAMETER = re.compile(
    r"<[^<>]*?\bparameter\s+name\s*=\s*[\"']([^\"']+)[\"']([^<>]*)>(.*?)"
    r"</[^<>]*?\bparameter\s*>",
    re.I | re.S,
)
# вариант <tool_call>{"name": "...", "arguments": {...}}</tool_call>
JSON_CALL = re.compile(
    r"<\s*tool[_\s-]?call\s*>\s*(\{.*?\})\s*<\s*/\s*tool[_\s-]?call\s*>", re.I | re.S
)


def _parameter_value(attrs: str, raw: str) -> Any:
    value = raw.strip()
    if re.search(r"string\s*=\s*[\"']?false", attrs, re.I):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            pass
    return value


def parse_markup_calls(text: str, first_id: int = 1) -> tuple[ToolCall, ...]:
    """Вызовы инструментов, которые модель написала текстом вместо tool_calls; пусто — в тексте
    их нет или они не разбираются. Аргументы остаются недоверенными: проверяет run_tool."""
    calls: list[ToolCall] = []
    for name, body in INVOKE.findall(text):
        args = {key: _parameter_value(attrs, raw) for key, attrs, raw in PARAMETER.findall(body)}
        calls.append(ToolCall(f"markup{first_id + len(calls)}", name.strip(), json.dumps(args)))
    for raw in JSON_CALL.findall(text):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        name = data.get("name") if isinstance(data, dict) else None
        arguments = data.get("arguments", {}) if isinstance(data, dict) else {}
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                continue
        if isinstance(name, str) and isinstance(arguments, dict):
            calls.append(ToolCall(f"markup{first_id + len(calls)}", name, json.dumps(arguments)))
    return tuple(calls)


class LLMError(Exception):
    """Провайдер недоступен. В тексте только статус: без содержимого запроса и ответа."""


class _Retryable(LLMError):
    """Сбой, после которого есть смысл повторить запрос или сменить модель."""


class LLMProvider(Protocol):
    @property
    def model_label(self) -> str: ...

    def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> AsyncIterator[LLMEvent]: ...


class OpenAICompatibleProvider:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        fallback_model: str | None = None,
        timeout: float = 30,
        max_tokens: int = 4000,
        temperature: float | None = None,
        top_p: float | None = None,
        deny_data_collection: bool = True,
        include_usage: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.api_key = api_key
        self.models = [model, *([fallback_model] if fallback_model else [])]
        self.timeout = timeout
        self.max_tokens = max_tokens
        # None — значение провайдера по умолчанию: помощнику нужна низкая (0.2), парсерам — 0
        self.temperature = temperature
        self.top_p = top_p
        # параметр есть только у OpenRouter, другие серверы могут отвергнуть лишнее поле
        self.deny_data_collection = deny_data_collection and "openrouter.ai" in base_url
        # просить у сервера расход токенов в потоке; оценка включает, чат — нет: не все серверы
        # принимают поле stream_options
        self.include_usage = include_usage
        self.transport = transport

    @property
    def model_label(self) -> str:
        return self.models[0]

    async def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> AsyncIterator[LLMEvent]:
        for model in self.models:
            for attempt in range(ATTEMPTS_PER_MODEL):
                started = False
                try:
                    async for event in self._stream_once(model, messages, tools):
                        started = True
                        yield event
                    return
                except _Retryable as exc:
                    if started:
                        raise LLMError(str(exc)) from None
                    log.warning("llm_retry", model=model, attempt=attempt, reason=str(exc))
                if attempt + 1 < ATTEMPTS_PER_MODEL:
                    await asyncio.sleep(RETRY_DELAY)
        raise LLMError("все модели недоступны")

    def _body(
        self, model: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": True,
            "max_tokens": self.max_tokens,
        }
        # без явной температуры многие провайдеры берут ≈1: больше выдумок
        if self.temperature is not None:
            body["temperature"] = self.temperature
        if self.top_p is not None:
            body["top_p"] = self.top_p
        if tools:
            body["tools"] = tools
        if self.include_usage:
            body["stream_options"] = {"include_usage": True}
        if self.deny_data_collection:
            body["provider"] = {"data_collection": "deny"}
        return body

    async def _stream_once(
        self, model: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> AsyncIterator[LLMEvent]:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        pending: dict[int, dict[str, str]] = {}
        try:
            async with (
                httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client,
                client.stream(
                    "POST", self.url, json=self._body(model, messages, tools), headers=headers
                ) as response,
            ):
                if response.status_code in (401, 403):
                    raise LLMError(f"провайдер отказал в доступе: {response.status_code}")
                if response.status_code != 200:
                    raise _Retryable(f"статус {response.status_code}")
                async for line in response.aiter_lines():
                    # строки-комментарии вида «: OPENROUTER PROCESSING» держат соединение
                    if not line.startswith("data:"):
                        continue
                    payload = line.removeprefix("data:").strip()
                    if payload == "[DONE]":
                        break
                    for event in _events(json.loads(payload), pending):
                        yield event
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise _Retryable(type(exc).__name__) from None
        except json.JSONDecodeError:
            raise _Retryable("неразборчивый ответ") from None
        if pending:
            yield ToolCalls(
                tuple(
                    ToolCall(call["id"], call["name"], call["arguments"])
                    for _, call in sorted(pending.items())
                )
            )


def _usage(raw: Any) -> Usage | None:
    if not isinstance(raw, dict):
        return None
    cost = raw.get("cost")
    return Usage(
        int(raw.get("prompt_tokens") or 0),
        int(raw.get("completion_tokens") or 0),
        float(cost) if isinstance(cost, int | float) and not isinstance(cost, bool) else None,
    )


def _events(chunk: dict[str, Any], pending: dict[int, dict[str, str]]) -> list[LLMEvent]:
    """Разбирает кусок потока; части вызовов инструментов копятся в pending по индексу."""
    if "error" in chunk:
        raise _Retryable("ошибка в потоке")
    events: list[LLMEvent] = []
    if usage := _usage(chunk.get("usage")):
        events.append(usage)
    for choice in chunk.get("choices") or []:
        delta = choice.get("delta") or {}
        if text := delta.get("content"):
            events.append(TextDelta(text))
        if reason := choice.get("finish_reason"):
            events.append(Finish(str(reason)))
        for part in delta.get("tool_calls") or []:
            call = pending.setdefault(part.get("index", 0), {"id": "", "name": "", "arguments": ""})
            function = part.get("function") or {}
            call["id"] = part.get("id") or call["id"]
            call["name"] = function.get("name") or call["name"]
            call["arguments"] += function.get("arguments") or ""
    return events


async def complete(provider: LLMProvider, messages: list[dict[str, Any]]) -> str:
    """Ответ модели целиком, без инструментов: для парсеров, которые ждут JSON."""
    parts: list[str] = []
    async for event in provider.stream(messages, []):
        if isinstance(event, TextDelta):
            parts.append(event.text)
    return "".join(parts)


def provider_from_env(
    env: Mapping[str, str] | None = None, *, model_var: str = "OLYMP_LLM_MODEL"
) -> OpenAICompatibleProvider | None:
    """Провайдер из переменных OLYMP_LLM_*; None, если их нет или OLYMP_LLM_ENABLED=false.

    model_var позволяет взять отдельную модель (например, OLYMP_PARSER_MODEL), а если она не
    задана — общую OLYMP_LLM_MODEL.
    """
    env = os.environ if env is None else env
    base_url = env.get("OLYMP_LLM_BASE_URL", "").strip()
    api_key = env.get("OLYMP_LLM_API_KEY", "").strip()
    model = (env.get(model_var) or env.get("OLYMP_LLM_MODEL") or "").strip()
    enabled = env.get("OLYMP_LLM_ENABLED", "true").strip().lower() not in ("0", "false", "no")
    if not (enabled and base_url and api_key and model):
        return None
    return OpenAICompatibleProvider(
        base_url,
        api_key,
        model,
        fallback_model=env.get("OLYMP_LLM_FALLBACK_MODEL", "").strip() or None,
        timeout=float(env.get("OLYMP_LLM_TIMEOUT", "60")),
        max_tokens=int(env.get("OLYMP_LLM_MAX_TOKENS", "4000")),
        deny_data_collection=env.get("OLYMP_LLM_DENY_DATA_COLLECTION", "true").strip().lower()
        not in ("0", "false", "no"),
    )
