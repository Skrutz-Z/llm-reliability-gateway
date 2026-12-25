from datetime import date

import pytest
from fastapi.testclient import TestClient

from llm_gateway import Gateway
from llm_gateway.budget import Budget, BudgetExceeded
from llm_gateway.config import ConfigError, gateway_from_dict
from llm_gateway.server import build_app
from llm_gateway.simulate import SCENARIOS, run
from llm_gateway.types import Price, Unavailable

from .helpers import Scripted


def test_http_success_and_status():
    client = TestClient(build_app(Gateway([Scripted("a", '{"n": 1}')])))
    body = {"prompt": "hi", "json_schema": {"type": "object"}}
    assert client.post("/v1/complete", json=body).json()["data"] == {"n": 1}
    assert client.get("/status").json() == {"breakers": {"a": "closed"}, "attempts": {"a.ok": 1}}


def test_http_errors():
    client = TestClient(build_app(Gateway([Scripted("a", Unavailable("no key"))])))
    response = client.post("/v1/complete", json={"prompt": "hi"})
    assert (response.status_code, response.json()["error"]) == (502, "exhausted")
    assert client.post("/v1/complete", json={"prompt": "hi", "typo": 1}).status_code == 422
    broke = Gateway([Scripted("a", "x", price=Price(0, 10**6))], budget=Budget(0.01))
    response = TestClient(build_app(broke)).post("/v1/complete", json={"prompt": "hi"})
    assert response.status_code == 402


def test_budget_resets_each_day():
    today = date(2026, 1, 1)
    budget = Budget(1.0, {"vip": 5.0}, today=lambda: today)
    late = budget.reserve("t", 1.0)
    with pytest.raises(BudgetExceeded):
        budget.reserve("t", 0.1)
    budget.reserve("vip", 4.0)
    today = date(2026, 1, 2)
    budget.reserve("t", 0.4)
    late.settle(0.0)  # yesterday's call finishing must not change today's total
    assert budget.committed("t") == pytest.approx(0.4)


def test_config_builds_providers_and_rejects_typos():
    raw = {"providers": [{"kind": "ollama", "name": "local"}], "settings": {"deadline": 5}}
    gateway = gateway_from_dict(raw)
    assert gateway.settings.deadline == 5
    for bad in (
        {},
        {"providers": []},
        {"providers": [{"kind": "nope"}]},
        {**raw, "settings": {"dedline": 5}},
    ):
        with pytest.raises(ConfigError):
            gateway_from_dict(bad)


def test_simulated_outage_favours_the_gateway_and_is_repeatable():
    outage = SCENARIOS[1]
    single = run(outage, "Single call", seeds=1)
    gateway = run(outage, "**Gateway**", seeds=1)
    assert gateway["usable"] > 0.99 > 0.8 > single["usable"]
    assert gateway["incident_calls"] < 0.1 * single["incident_calls"]
    assert run(outage, "**Gateway**", seeds=1) == gateway
