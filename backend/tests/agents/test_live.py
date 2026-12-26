"""Costs money. Run only with the owner's permission: uv run pytest -m live."""

import pytest
from anthropic import beta_tool
from pydantic import BaseModel

from supplychainx.agents.runtime import AgentSpec, AnthropicClient, run_agent
from supplychainx.config import settings


class Stock(BaseModel):
    units: int


@beta_tool
def stock_level() -> str:
    """Return the current stock level."""
    return "17"


@pytest.mark.live
def test_real_structured_call_with_a_tool() -> None:
    spec = AgentSpec(name="live", system="Use the tool, then answer.", output_model=Stock,
                     tools=(stock_level,), effort="low")
    result = run_agent(AnthropicClient(), spec, "How many units are in stock?", lambda _: None,
                       settings().model)
    assert result.units == 17
