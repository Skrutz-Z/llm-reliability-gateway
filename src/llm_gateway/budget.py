"""Daily spend limit per tenant.

The worst-case cost is reserved before a call and corrected after it. Checking recorded spend alone
would let many simultaneous requests all pass the check and overshoot together.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime


class BudgetExceeded(Exception):
    pass


class Budget:
    def __init__(
        self,
        daily_limit: float | None,
        overrides: dict[str, float] | None = None,
        today: Callable[[], date] = lambda: datetime.now(UTC).date(),
    ) -> None:
        self.daily_limit = daily_limit
        self.overrides = overrides or {}
        self._today = today
        self._committed: dict[tuple[str, date], float] = {}

    def limit(self, tenant: str) -> float | None:
        return self.overrides.get(tenant, self.daily_limit)

    def committed(self, tenant: str) -> float:
        """Money spent today plus money reserved by calls in progress."""
        return self._committed.get((tenant, self._today()), 0.0)

    def reserve(self, tenant: str, amount: float) -> Reservation:
        limit = self.limit(tenant)
        if limit is not None and self.committed(tenant) + amount > limit:
            raise BudgetExceeded(f"tenant {tenant!r} would exceed its daily budget of ${limit:.2f}")
        key = (tenant, self._today())
        # Only the current day matters, so drop older entries.
        self._committed = {k: v for k, v in self._committed.items() if k[1] == key[1]}
        self._committed[key] = self._committed.get(key, 0.0) + amount
        return Reservation(self, key, amount)


class Reservation:
    def __init__(self, budget: Budget, key: tuple[str, date], amount: float) -> None:
        self._budget, self._key, self.amount = budget, key, amount

    def settle(self, actual: float) -> None:
        """Replace the reserved amount with the real cost."""
        if self._key in self._budget._committed:
            self._budget._committed[self._key] += actual - self.amount
        self.amount = actual
