"""A small manual tool loop around the Messages API with validated structured output."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import anthropic
from anthropic import transform_schema
from anthropic.types.beta import BetaMessage
from pydantic import BaseModel, Field, ValidationError

FALLBACK_BETA = "server-side-fallback-2026-07-01"

Reason = Literal["refusal", "max_tokens", "schema", "step_limit", "api", "timeout", "invalid_output"]


class LLMClient(Protocol):
    def create(self, **kwargs: Any) -> BetaMessage: ...


class AnthropicClient:
    def __init__(self) -> None:
        self._client = anthropic.Anthropic()

    def create(self, **kwargs: Any) -> BetaMessage:
        message: BetaMessage = self._client.beta.messages.create(**kwargs)
        return message


@dataclass(frozen=True)
class AgentSpec[T: BaseModel]:
    name: str
    system: str
    output_model: type[T]
    tools: tuple[Any, ...] = ()  # anthropic beta_tool functions
    effort: str = "medium"
    max_tokens: int = 16000
    max_steps: int = 8
    timeout_s: float = 120.0


class StepRecord(BaseModel):
    name: str
    status: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    detail: dict[str, Any] = Field(default_factory=dict)


class AgentError(Exception):
    def __init__(self, reason: Reason, message: str = "") -> None:
        super().__init__(f"{reason}: {message}" if message else reason)
        self.reason = reason


def _run_tool(tools: dict[str, Any], block: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"type": "tool_result", "tool_use_id": block.id}
    try:
        result["content"] = tools[block.name].call(block.input)
    except Exception as error:  # the model is told, and can recover
        result["content"] = f"{type(error).__name__}: {error}"
        result["is_error"] = True
    return result


def run_agent[T: BaseModel](
    client: LLMClient,
    spec: AgentSpec[T],
    content: str,
    record: Callable[[StepRecord], None],
    model: str,
) -> T:
    tools = {tool.name: tool for tool in spec.tools}
    request: dict[str, Any] = {
        "model": model,
        "max_tokens": spec.max_tokens,
        "system": spec.system,
        "thinking": {"type": "adaptive"},
        "output_config": {
            "effort": spec.effort,
            "format": {"type": "json_schema", "schema": transform_schema(spec.output_model)},
        },
        "betas": [FALLBACK_BETA],
        "fallbacks": "default",
        "timeout": spec.timeout_s,
    }
    if tools:
        request["tools"] = [{**tool.to_dict(), "strict": True} for tool in spec.tools]

    messages: list[dict[str, Any]] = [{"role": "user", "content": content}]
    schema_retried = False
    for _ in range(spec.max_steps):
        started = time.monotonic()
        try:
            response = client.create(**request, messages=list(messages))
        except anthropic.APITimeoutError as error:
            record(StepRecord(name=spec.name, status="timeout"))
            raise AgentError("timeout", str(error)) from error
        except anthropic.APIError as error:
            record(StepRecord(name=spec.name, status="api_error", detail={"error": str(error)}))
            raise AgentError("api", str(error)) from error
        except Exception as error:  # for example no credentials, which the SDK reports as TypeError
            record(StepRecord(name=spec.name, status="client_error", detail={"error": str(error)}))
            raise AgentError("api", str(error)) from error
        stop = response.stop_reason
        calls = [block for block in response.content if block.type == "tool_use"]
        record(StepRecord(
            name=spec.name, status=str(stop),
            input_tokens=response.usage.input_tokens, output_tokens=response.usage.output_tokens,
            latency_ms=int((time.monotonic() - started) * 1000),
            detail={"tools": [c.name for c in calls]},
        ))
        if stop == "end_turn":
            text = next((b.text for b in reversed(response.content) if b.type == "text"), "")
            try:
                return spec.output_model.model_validate_json(text)
            except ValidationError as error:
                raise AgentError("invalid_output", str(error)) from error
        if stop == "tool_use":
            messages.append({"role": "assistant", "content": response.content})
            messages.append({"role": "user", "content": [_run_tool(tools, c) for c in calls]})
        elif stop == "pause_turn":
            messages.append({"role": "assistant", "content": response.content})
        elif stop == "schema_enforcement_failed" and not schema_retried:
            schema_retried = True
        elif stop == "schema_enforcement_failed":
            raise AgentError("schema")
        elif stop in ("refusal", "max_tokens"):
            raise AgentError("refusal" if stop == "refusal" else "max_tokens")
        else:
            raise AgentError("api", f"unexpected stop reason {stop}")
    raise AgentError("step_limit")
