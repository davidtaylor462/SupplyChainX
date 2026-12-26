from typing import Any

import pytest

from supplychainx.agents.fake import text_message
from supplychainx.agents.intake import SupplierDirectory, run_intake
from supplychainx.agents.runtime import AgentError
from supplychainx.config import Settings

DIRECTORY = SupplierDirectory(suppliers={"SUP-01": "One"}, open_orders={"PO-0001": "SUP-01"})


class Client:
    def __init__(self, answer: Any) -> None:
        self.answer = answer

    def create(self, **_: Any) -> Any:
        if isinstance(self.answer, Exception):
            raise self.answer
        return text_message(self.answer)


def read(answer: Any, notice: str):
    return run_intake(Client(answer), notice, DIRECTORY, lambda _: None, "m")


def test_a_client_without_credentials_is_an_agent_failure() -> None:
    with pytest.raises(AgentError):
        read(TypeError("Could not resolve authentication method"), "late")


def test_fake_mode_is_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SCX_LLM_MODE", raising=False)
    assert Settings(_env_file=None).llm_mode == "fake"


def test_values_that_match_nothing_are_reported_not_dropped() -> None:
    answer = {"supplier_id": "SUP-01", "po_ids": ["PO-0001"], "delay_days": 400, "missing": []}
    result = read(answer, "PO-0001 and PO-9999 are 400 days late")
    assert result.po_ids == ["PO-0001"]
    assert any("PO-9999" in r for r in result.rejected)
    assert any("400" in r for r in result.rejected)
    unknown = read({**answer, "supplier_id": "SUP-99", "delay_days": 3}, "SUP-99 is late")
    assert any("SUP-99" in r for r in unknown.rejected)
