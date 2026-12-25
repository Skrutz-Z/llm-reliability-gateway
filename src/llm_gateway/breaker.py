"""Circuit breaker: stop calling a provider that keeps failing, then test it with one request."""

from __future__ import annotations

from collections.abc import Callable


class CircuitBreaker:
    def __init__(self, threshold: int, cooldown: float, clock: Callable[[], float]) -> None:
        self.threshold = threshold
        self.cooldown = cooldown
        self._clock = clock
        self._failures = 0
        self._open_until: float | None = None
        self._probing = False

    @property
    def state(self) -> str:
        if self._open_until is None:
            return "closed"
        return "open" if self._clock() < self._open_until else "half-open"

    def acquire(self) -> str | None:
        """Ask to make a call: 'call', 'probe' (the single test of recovery) or None (refused)."""
        state = self.state
        if state == "closed":
            return "call"
        if state == "open" or self._probing:
            return None
        self._probing = True
        return "probe"

    def success(self) -> None:
        self._failures = 0
        self._open_until = None
        self._probing = False

    def failure(self, cooldown: float | None = None) -> None:
        self._failures += 1
        if self._open_until is not None or self._failures >= self.threshold:
            self._open_until = self._clock() + max(self.cooldown, cooldown or 0)
        self._probing = False

    def release(self, permit: str) -> None:
        """The call ended without showing whether the provider is healthy."""
        if permit == "probe":
            self._probing = False
