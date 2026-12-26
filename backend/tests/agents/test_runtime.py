from typing import Any

import anthropic
import pytest
from anthropic import beta_tool
from pydantic import BaseModel

from supplychainx.agents.fake import FakeClient, text_message, tool_message
from supplychainx.agents.runtime import AgentError, AgentSpec, StepRecord, run_agent

MODEL = "claude-opus-5-6"


class Answer(BaseModel):
    value: int


@beta_tool
def double(number: int) -> str:
    """Double a number.

    Args:
        number: what to double.
    """
    return str(number * 2)


@beta_tool
def broken() -> str:
    """Always fails."""
    raise RuntimeError("boom")


SPEC = AgentSpec(name="test", system="s", output_model=Answer, tools=(double, broken))


def run(
    client: FakeClient, spec: AgentSpec[Answer] = SPEC, records: list[StepRecord] | None = None
) -> Answer:
    return run_agent(client, spec, "go", (records if records is not None else []).append, MODEL)


def test_runs_a_tool_then_parses_the_answer() -> None:
    client = FakeClient([tool_message("double", {"number": 4}), text_message(Answer(value=8))])
    records: list[StepRecord] = []
    assert run(client, records=records) == Answer(value=8)
    result = client.requests[1]["messages"][-1]["content"][0]
    assert result == {"type": "tool_result", "tool_use_id": "tu_1", "content": "8"}
    assert [r.status for r in records] == ["tool_use", "end_turn"]


def test_request_settings() -> None:
    client = FakeClient([text_message(Answer(value=1))])
    run(client)
    request = client.requests[0]
    assert (request["model"], request["fallbacks"]) == (MODEL, "default")
    assert request["betas"] == ["server-side-fallback-2026-07-01"]
    assert request["thinking"] == {"type": "adaptive"}
    assert request["output_config"]["effort"] == "medium"
    assert request["output_config"]["format"]["schema"]["additionalProperties"] is False
    assert all(tool["strict"] for tool in request["tools"])
    assert not {"tool_choice", "temperature", "top_p", "top_k"} & request.keys()


def test_failing_and_unknown_tools_become_error_results() -> None:
    client = FakeClient([
        tool_message("broken", {}), tool_message("missing", {}), text_message(Answer(value=1)),
    ])
    run(client)
    for request in client.requests[1:]:
        assert request["messages"][-1]["content"][0]["is_error"] is True


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_bad_stops_raise_and_run_no_tools(stop: str) -> None:
    client = FakeClient([tool_message("double", {"number": 1}, stop_reason=stop)])
    with pytest.raises(AgentError) as error:
        run(client)
    assert error.value.reason == stop and len(client.requests) == 1


def test_schema_failure_is_retried_once() -> None:
    bad = text_message("{", stop_reason="schema_enforcement_failed")
    assert run(FakeClient([bad, text_message(Answer(value=2))])).value == 2
    with pytest.raises(AgentError) as error:
        run(FakeClient([bad, bad]))
    assert error.value.reason == "schema"


def test_step_limit() -> None:
    client = FakeClient([tool_message("double", {"number": 1})] * 3)
    with pytest.raises(AgentError) as error:
        run(client, AgentSpec(name="t", system="s", output_model=Answer, tools=(double,), max_steps=3))
    assert error.value.reason == "step_limit"


def test_invalid_output_and_api_errors() -> None:
    with pytest.raises(AgentError) as error:
        run(FakeClient([text_message('{"value": "x"}')]))
    assert error.value.reason == "invalid_output"
    failure: Any = anthropic.APIConnectionError(request=None)  # type: ignore[arg-type]
    with pytest.raises(AgentError) as error:
        run(FakeClient([failure]))
    assert error.value.reason == "api"
