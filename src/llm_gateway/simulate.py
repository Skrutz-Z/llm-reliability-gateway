"""Chaos benchmark: the real gateway code, simulated providers and a virtual clock.

Ten simulated minutes run in seconds. Every random draw depends only on the request, provider and
attempt number, so all strategies face the same traffic and the same luck.
"""

from __future__ import annotations

import asyncio
import json
import random
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any

from .gateway import Gateway, GatewayError, Settings
from .types import Completion, Price, Request, Transient

DURATION = 600.0
INCIDENT = (180.0, 360.0)
REQUESTS_PER_SECOND = 2.0
SCHEMA = {
    "type": "object",
    "properties": {"label": {"enum": ["billing", "bug", "other"]}},
    "required": ["label"],
}


class VirtualClockLoop(asyncio.SelectorEventLoop):
    """An event loop that jumps straight to the next timer instead of sleeping."""

    def __init__(self) -> None:
        super().__init__()
        self._virtual = 0.0
        real_select = self._selector.select

        def select(timeout: float | None) -> Any:
            if timeout:
                self._virtual += timeout
            return real_select(0 if timeout is not None else None)

        self._selector.select = select

    def time(self) -> float:
        return self._virtual


@dataclass(frozen=True)
class Health:
    error_rate: float = 0.01
    slow_rate: float = 0.0  # share of calls that hang for a minute
    bad_output_rate: float = 0.005


HEALTHY = Health()


@dataclass(frozen=True)
class Scenario:
    name: str
    primary: Health = HEALTHY  # during the incident
    backup: Health = HEALTHY
    whole_run: bool = False


SCENARIOS = [
    Scenario("Normal day"),
    Scenario("Primary outage, 3 min", primary=Health(error_rate=1.0)),
    Scenario("Primary hangs, 3 min", primary=Health(slow_rate=0.8)),
    Scenario("10% bad JSON, all day", primary=Health(bad_output_rate=0.10), whole_run=True),
    Scenario(
        "Outage and weak backup, 3 min",
        primary=Health(error_rate=1.0),
        backup=Health(error_rate=0.25, bad_output_rate=0.05),
    ),
]


class SimulatedProvider:
    def __init__(self, name: str, price: Price, incident: Health, whole_run: bool) -> None:
        self.name, self.price = name, price
        self.incident, self.whole_run = incident, whole_run
        self.incident_calls = 0
        self._per_request: Counter = Counter()

    async def complete(self, request: Request, timeout: float) -> Completion:
        now = asyncio.get_running_loop().time()
        in_incident = INCIDENT[0] <= now < INCIDENT[1]
        health = self.incident if self.whole_run or in_incident else HEALTHY
        self.incident_calls += in_incident
        self._per_request[request.id] += 1
        rng = random.Random(f"{request.id}/{self.name}/{self._per_request[request.id]}")
        fails, hangs, garbles = (rng.random() for _ in range(3))
        latency = rng.lognormvariate(0.4, 0.4)  # median about 1.5 s
        if fails < health.error_rate:
            await asyncio.sleep(0.2)
            raise Transient("simulated 503")
        await asyncio.sleep(60 if hangs < health.slow_rate else latency)
        text = '{"label": "bil' if garbles < health.bad_output_rate else '{"label": "billing"}'
        return Completion(text, input_tokens=800, output_tokens=60, model=self.name)


BASE = Settings(deadline=30, attempt_timeout=8, attempts_per_provider=2)
NO_BREAKER = 10**9
# name -> (settings, use the backup provider, check the output)
STRATEGIES: dict[str, tuple[Settings, bool, bool]] = {
    "Single call": (
        replace(BASE, attempts_per_provider=1, attempt_timeout=30, breaker_threshold=NO_BREAKER),
        False,
        False,
    ),
    "Retry up to 3 times": (
        replace(BASE, attempts_per_provider=3, breaker_threshold=NO_BREAKER),
        False,
        False,
    ),
    "Gateway without breaker": (replace(BASE, breaker_threshold=NO_BREAKER), True, True),
    "**Gateway**": (BASE, True, True),
}


def _usable(text: str) -> bool:
    try:
        return json.loads(text)["label"] in ("billing", "bug", "other")
    except (ValueError, KeyError):
        return False


async def _run(scenario: Scenario, strategy: str, seed: int) -> dict[str, float]:
    settings, use_backup, check_output = STRATEGIES[strategy]
    primary = SimulatedProvider("primary", Price(4, 20), scenario.primary, scenario.whole_run)
    backup = SimulatedProvider("backup", Price(2, 10), scenario.backup, scenario.whole_run)
    providers = [primary, backup] if use_backup else [primary]
    gateway = Gateway(providers, settings, rng=random.Random(seed))
    loop = asyncio.get_running_loop()
    good: list[bool] = []
    latencies: list[float] = []

    async def one(number: int) -> None:
        request = Request(
            "classify this ticket",
            max_tokens=200,
            schema=SCHEMA if check_output else None,
            id=f"{seed}-{number}",
        )
        started = loop.time()
        try:
            good.append(_usable((await gateway.complete(request)).text))
        except GatewayError:
            good.append(False)
        latencies.append(loop.time() - started)

    arrivals = random.Random(f"arrivals-{seed}")
    tasks = []
    while loop.time() < DURATION:
        tasks.append(asyncio.create_task(one(len(tasks))))
        await asyncio.sleep(arrivals.expovariate(REQUESTS_PER_SECOND))
    await asyncio.gather(*tasks)
    latencies.sort()
    return {
        "requests": len(good),
        "usable": sum(good) / len(good),
        "p50": latencies[len(latencies) // 2],
        "p95": latencies[int(len(latencies) * 0.95)],
        "incident_calls": primary.incident_calls,
    }


def run(scenario: Scenario, strategy: str, seeds: int = 5) -> dict[str, float]:
    """Average over several seeds."""
    results = []
    for seed in range(seeds):
        loop = VirtualClockLoop()
        try:
            results.append(loop.run_until_complete(_run(scenario, strategy, seed)))
        finally:
            loop.close()
    return {key: sum(r[key] for r in results) / seeds for key in results[0]}


def report(seeds: int = 5) -> str:
    lines = [
        "# Chaos benchmark",
        "",
        f"{seeds} runs of {DURATION / 60:.0f} simulated minutes at {REQUESTS_PER_SECOND:g} "
        "requests per second. An answer is usable when it is valid JSON and arrives within 30 "
        "seconds. Three-minute incidents run from minute 3 to minute 6.",
    ]
    for scenario in SCENARIOS:
        lines += [
            "",
            f"## {scenario.name}",
            "",
            "| Strategy | Usable answers | p50 | p95 | Calls to primary, min 3-6 |",
            "|---|---|---|---|---|",
        ]
        for strategy in STRATEGIES:
            r = run(scenario, strategy, seeds)
            lines.append(
                f"| {strategy} | {r['usable']:.1%} | {r['p50']:.1f} s | {r['p95']:.1f} s | "
                f"{r['incident_calls']:.0f} |"
            )
    return "\n".join(lines) + "\n"
