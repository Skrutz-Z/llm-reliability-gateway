import asyncio

import pytest

from llm_gateway import Completion, Gateway, GatewayError, Request, Settings
from llm_gateway.budget import Budget
from llm_gateway.types import InvalidRequest, Price, Transient, Unavailable

from .helpers import Scripted, run

ASK = Request("hi", max_tokens=100)
JSON_ASK = Request("hi", schema={"type": "object", "required": ["a"]})


def outcomes(attempts):
    return [(a.provider, a.outcome) for a in attempts]


def test_transient_errors_are_retried_then_failed_over():
    a, b = Scripted("a", Transient("503")), Scripted("b", "fine")
    result = run(Gateway([a, b]).complete(ASK))
    assert (result.text, result.provider) == ("fine", "b")
    assert outcomes(result.attempts) == [("a", "transient"), ("a", "transient"), ("b", "ok")]


def test_unavailable_provider_is_not_retried():
    a, b = Scripted("a", Unavailable("bad key")), Scripted("b", "fine")
    assert run(Gateway([a, b]).complete(ASK)).provider == "b"
    assert a.calls == 1


def test_invalid_request_stops_everywhere():
    a, b = Scripted("a", InvalidRequest("too long")), Scripted("b", "fine")
    with pytest.raises(GatewayError) as info:
        run(Gateway([a, b]).complete(ASK))
    assert info.value.kind == "invalid_request"
    assert b.calls == 0


def test_refusal_is_returned_and_not_passed_to_another_model():
    refusal = Completion("", 10, 0, refused=True)
    a, b = Scripted("a", refusal), Scripted("b", "sure, here is how")
    result = run(Gateway([a, b]).complete(ASK))
    assert result.refused
    assert b.calls == 0


def test_bad_json_is_retried_and_billed():
    a = Scripted("a", '{"a": ', '{"b": 1}', '{"a": 1}')
    result = run(Gateway([a], Settings(attempts_per_provider=3)).complete(JSON_ASK))
    assert result.data == {"a": 1}
    assert [a.outcome for a in result.attempts] == ["bad_output", "bad_output", "ok"]
    assert result.cost == pytest.approx(3 * 110 / 1_000_000)


def test_short_retry_after_is_honoured_and_long_one_moves_on():
    short = Scripted("a", Transient("429", retry_after=3), "fine")
    assert run(Gateway([short]).complete(ASK)).seconds == pytest.approx(3)
    long, b = Scripted("a", Transient("429", retry_after=120)), Scripted("b", "fine")
    result = run(Gateway([long, b]).complete(ASK))
    assert (result.provider, long.calls, result.seconds) == ("b", 1, 0)


def test_hanging_provider_is_cut_off():
    a, b = Scripted("a", 999), Scripted("b", "fine")
    settings = Settings(attempt_timeout=5, attempts_per_provider=1)
    result = run(Gateway([a, b], settings).complete(ASK))
    assert result.seconds == pytest.approx(5)
    assert result.attempts[0].cost > 0  # a timed-out call may still be billed


def test_deadline_covers_all_attempts():
    settings = Settings(deadline=10, attempt_timeout=8, attempts_per_provider=5, backoff=0)

    async def main():
        loop = asyncio.get_running_loop()
        with pytest.raises(GatewayError) as info:
            await Gateway([Scripted("a", 999), Scripted("b", 999)], settings).complete(ASK)
        return loop.time(), info.value.kind

    seconds, kind = run(main())
    assert seconds == pytest.approx(10)
    assert kind == "deadline"


def test_breaker_skips_a_failing_provider_then_recovers():
    a = Scripted("a", *[Transient("503")] * 3, "recovered")
    b = Scripted("b", "fine")
    settings = Settings(attempts_per_provider=1, breaker_threshold=3, breaker_cooldown=20)
    gateway = Gateway([a, b], settings)

    async def main():
        for _ in range(3):
            await gateway.complete(ASK)
        assert gateway.breakers["a"].state == "open"
        skipped = await gateway.complete(ASK)
        assert outcomes(skipped.attempts) == [("a", "skipped"), ("b", "ok")]
        await asyncio.sleep(20)
        assert gateway.breakers["a"].state == "half-open"
        assert (await gateway.complete(ASK)).provider == "a"
        assert gateway.breakers["a"].state == "closed"

    run(main())


def test_only_one_request_probes_a_recovering_provider():
    a = Scripted("a", Transient("503"), 2)
    gateway = Gateway(
        [a, Scripted("b", "fine")], Settings(attempts_per_provider=1, breaker_threshold=1)
    )

    async def main():
        await gateway.complete(ASK)
        await asyncio.sleep(20)
        results = await asyncio.gather(*(gateway.complete(ASK) for _ in range(5)))
        return [r.provider for r in results]

    assert sorted(run(main())) == ["a", "b", "b", "b", "b"]


def test_cancelled_probe_does_not_block_recovery():
    a = Scripted("a", Transient("503"), 999, "recovered")
    gateway = Gateway([a], Settings(attempts_per_provider=1, breaker_threshold=1))

    async def main():
        with pytest.raises(GatewayError):
            await gateway.complete(ASK)
        await asyncio.sleep(20)
        probe = asyncio.create_task(gateway.complete(ASK))
        await asyncio.sleep(1)
        probe.cancel()
        with pytest.raises(asyncio.CancelledError):
            await probe
        return (await gateway.complete(ASK)).text

    assert run(main()) == "recovered"


def test_concurrent_requests_cannot_overshoot_the_budget():
    price = Price(0, 10_000)  # 100 tokens = $1 worst case
    a = Scripted("a", 1, price=price)
    gateway = Gateway([a], budget=Budget(3.0))

    async def main():
        tasks = (gateway.complete(ASK) for _ in range(10))
        return await asyncio.gather(*tasks, return_exceptions=True)

    results = run(main())
    refused = [r for r in results if isinstance(r, GatewayError)]
    assert len(refused) == 7
    assert {r.kind for r in refused} == {"budget"}
    # Each call really used 10 tokens ($0.10), so the unused reservations were returned.
    assert gateway.budget.committed("default") == pytest.approx(0.3)


def test_over_budget_request_can_use_a_cheaper_provider():
    costly, free = Scripted("a", "x", price=Price(0, 10**6)), Scripted("b", "ok", price=Price())
    assert run(Gateway([costly, free], budget=Budget(1.0)).complete(ASK)).provider == "b"
    assert costly.calls == 0


def test_invalid_schema_is_rejected_before_any_call():
    a = Scripted("a", "{}")
    with pytest.raises(GatewayError, match="bad schema"):
        run(Gateway([a]).complete(Request("hi", schema={"type": "nonsense"})))
    assert a.calls == 0
