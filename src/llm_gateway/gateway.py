"""The request path: budget, breaker, attempt, validation, retry, next provider."""

from __future__ import annotations

import asyncio
import json
import random
from dataclasses import dataclass, field
from typing import Any

import jsonschema

from .breaker import CircuitBreaker
from .budget import Budget, BudgetExceeded
from .types import Completion, InvalidRequest, Provider, Request, Transient, Unavailable


@dataclass(frozen=True)
class Settings:
    deadline: float = 60.0  # seconds for the whole request, including retries
    attempt_timeout: float = 30.0
    attempts_per_provider: int = 2
    backoff: float = 0.5
    max_backoff: float = 8.0
    breaker_threshold: int = 5
    breaker_cooldown: float = 20.0


@dataclass(frozen=True)
class Attempt:
    provider: str
    outcome: str
    seconds: float
    cost: float
    detail: str = ""


@dataclass(frozen=True)
class Result:
    text: str
    data: Any  # parsed JSON when the request had a schema
    provider: str
    model: str
    refused: bool
    cost: float
    seconds: float
    attempts: list[Attempt] = field(default_factory=list)


class GatewayError(Exception):
    """No usable answer. `kind` is invalid_request, budget, deadline or exhausted."""

    def __init__(self, kind: str, message: str, attempts: list[Attempt]) -> None:
        super().__init__(message)
        self.kind = kind
        self.attempts = attempts


class _BadOutput(Exception):
    pass


class Gateway:
    def __init__(
        self,
        providers: list[Provider],
        settings: Settings | None = None,
        budget: Budget | None = None,
        rng: random.Random | None = None,
    ) -> None:
        if not providers:
            raise ValueError("at least one provider is required")
        if len({p.name for p in providers}) != len(providers):
            raise ValueError("provider names must be unique")
        self.providers = providers
        self.settings = settings or Settings()
        self.budget = budget or Budget(None)
        self.rng = rng or random.Random()
        self.breakers = {
            p.name: CircuitBreaker(
                self.settings.breaker_threshold, self.settings.breaker_cooldown, self._now
            )
            for p in providers
        }

    @staticmethod
    def _now() -> float:
        return asyncio.get_running_loop().time()

    async def complete(self, request: Request) -> Result:
        started = self._now()
        ends = started + self.settings.deadline
        attempts: list[Attempt] = []
        if request.schema is not None:
            try:
                jsonschema.Draft202012Validator.check_schema(request.schema)
            except jsonschema.SchemaError as exc:
                raise GatewayError("invalid_request", f"bad schema: {exc.message}", []) from None

        over_budget: BudgetExceeded | None = None
        for provider in self.providers:
            breaker = self.breakers[provider.name]
            for number in range(1, self.settings.attempts_per_provider + 1):
                if self._now() >= ends:
                    raise GatewayError("deadline", "ran out of time", attempts)
                permit = breaker.acquire()
                if permit is None:
                    attempts.append(Attempt(provider.name, "skipped", 0.0, 0.0, "circuit open"))
                    break
                try:
                    completion, data = await self._attempt(provider, request, ends, attempts)
                    return Result(
                        text=completion.text,
                        data=data,
                        provider=provider.name,
                        model=completion.model,
                        refused=completion.refused,
                        cost=sum(a.cost for a in attempts),
                        seconds=self._now() - started,
                        attempts=attempts,
                    )
                except BudgetExceeded as exc:
                    over_budget = exc  # a cheaper provider may still fit
                    break
                except InvalidRequest as exc:
                    raise GatewayError("invalid_request", str(exc), attempts) from None
                except Unavailable:
                    break
                except _BadOutput:
                    wait = 0.0  # the provider is healthy, so there is nothing to wait for
                except Transient as exc:
                    wait = self._backoff(number) if exc.retry_after is None else exc.retry_after
                finally:
                    breaker.release(permit)

                if number == self.settings.attempts_per_provider:
                    break
                if wait > self.settings.max_backoff or self._now() + wait >= ends:
                    break  # waiting costs more than moving on
                await asyncio.sleep(wait)

        if over_budget and all(a.outcome == "skipped" for a in attempts):
            raise GatewayError("budget", str(over_budget), attempts)
        raise GatewayError("exhausted", "every provider failed", attempts)

    def _backoff(self, number: int) -> float:
        """Exponential backoff with full jitter, so that clients do not retry in step."""
        ceiling = min(self.settings.max_backoff, self.settings.backoff * 2 ** (number - 1))
        return self.rng.uniform(0, ceiling)

    async def _attempt(
        self, provider: Provider, request: Request, ends: float, attempts: list[Attempt]
    ) -> tuple[Completion, Any]:
        breaker = self.breakers[provider.name]
        # Real text averages more than 3 characters per token, so this errs on the high side.
        size = len(request.prompt) + len(request.system) + len(json.dumps(request.schema or ""))
        worst_case = provider.price.cost(size // 3 + 50, request.max_tokens)
        reservation = self.budget.reserve(request.tenant, worst_case)
        started = self._now()
        timeout = min(self.settings.attempt_timeout, ends - started)

        def record(outcome: str, cost: float, detail: str = "") -> None:
            reservation.settle(cost)
            seconds = self._now() - started
            attempts.append(Attempt(provider.name, outcome, seconds, cost, detail))

        try:
            async with asyncio.timeout(timeout):
                completion = await provider.complete(request, timeout)
        except TimeoutError:
            breaker.failure()
            # The provider may still bill for this call, so assume the worst.
            record("timeout", worst_case)
            raise Transient("timed out") from None
        except Transient as exc:
            breaker.failure(exc.retry_after)
            record("transient", 0.0, str(exc))
            raise
        except Unavailable as exc:
            breaker.failure()
            record("unavailable", 0.0, str(exc))
            raise
        except InvalidRequest as exc:
            record("invalid_request", 0.0, str(exc))
            raise
        # A bug or a cancellation passes through, and its reservation stays: the safe side.

        breaker.success()
        cost = provider.price.cost(completion.input_tokens, completion.output_tokens)
        if completion.refused:
            # A refusal is an answer. Passing the prompt around until some model accepts it
            # would defeat the safety decision.
            record("refused", cost)
            return completion, None
        try:
            data = _validate(completion.text, request.schema)
        except _BadOutput as exc:
            record("bad_output", cost, str(exc))
            raise
        record("ok", cost)
        return completion, data


def _validate(text: str, schema: dict[str, Any] | None) -> Any:
    if schema is None:
        if not text.strip():
            raise _BadOutput("empty answer")
        return None
    try:
        data = json.loads(text)
    except ValueError:
        raise _BadOutput("not valid JSON") from None
    error = jsonschema.exceptions.best_match(
        jsonschema.Draft202012Validator(schema).iter_errors(data)
    )
    if error:
        raise _BadOutput(f"{error.json_path}: {error.message}"[:200])
    return data
