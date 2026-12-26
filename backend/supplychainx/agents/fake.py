"""Scripted stand-in for the API, used by tests and by the clearly labelled fake mode."""

import json
from collections.abc import Callable
from typing import Any

from anthropic.types.beta import BetaMessage, BetaTextBlock, BetaToolUseBlock, BetaUsage
from pydantic import BaseModel

Scripted = BetaMessage | Exception


def _message(content: list[Any], stop_reason: Any) -> BetaMessage:
    return BetaMessage.model_construct(
        id="msg_fake", type="message", role="assistant", model="fake", content=content,
        stop_reason=stop_reason, usage=BetaUsage(input_tokens=1, output_tokens=1),
    )


def text_message(value: BaseModel | dict[str, Any] | str, stop_reason: str = "end_turn") -> BetaMessage:
    if isinstance(value, BaseModel):
        value = value.model_dump_json()
    elif isinstance(value, dict):
        value = json.dumps(value)
    return _message([BetaTextBlock(type="text", text=value)], stop_reason)


def tool_message(name: str, tool_input: dict[str, Any], stop_reason: str = "tool_use") -> BetaMessage:
    block = BetaToolUseBlock(type="tool_use", id="tu_1", name=name, input=tool_input)
    return _message([block], stop_reason)


class FakeClient:
    """Plays back a list of responses, or asks a function for each one."""

    def __init__(self, script: list[Scripted] | Callable[[dict[str, Any]], Scripted]) -> None:
        self._script = script
        self.requests: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> BetaMessage:
        self.requests.append(kwargs)
        response = self._script(kwargs) if callable(self._script) else self._script[len(self.requests) - 1]
        if isinstance(response, Exception):
            raise response
        return response
