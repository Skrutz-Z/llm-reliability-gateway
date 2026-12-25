import asyncio

from llm_gateway.simulate import VirtualClockLoop
from llm_gateway.types import Completion, Price


class Scripted:
    """A provider that plays back a list of outcomes. Numbers mean 'hang for N seconds'."""

    def __init__(self, name, *steps, price=Price(1.0, 1.0)):  # noqa: B008
        self.name, self.price, self.steps, self.calls = name, price, list(steps), 0

    async def complete(self, request, timeout):
        step = self.steps[min(self.calls, len(self.steps) - 1)]
        self.calls += 1
        if isinstance(step, BaseException):
            raise step
        if isinstance(step, (int, float)):
            await asyncio.sleep(step)
            step = "late"
        if isinstance(step, str):
            step = Completion(step, input_tokens=100, output_tokens=10, model=self.name)
        return step


def run(coroutine):
    """Run on a virtual clock, so waits and timeouts take no real time."""
    loop = VirtualClockLoop()
    try:
        return loop.run_until_complete(coroutine)
    finally:
        loop.close()
