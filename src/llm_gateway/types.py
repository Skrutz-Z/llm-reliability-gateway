"""Shared types. Providers translate their own errors into the three classes below."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class Request:
    prompt: str
    system: str = ""
    max_tokens: int = 4096
    schema: dict[str, Any] | None = None  # JSON Schema the answer must satisfy
    tenant: str = "default"
    id: str = ""


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    model: str = ""
    refused: bool = False


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens."""

    input: float = 0.0
    output: float = 0.0

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input + output_tokens * self.output) / 1_000_000


class ProviderError(Exception):
    """Base class for provider failures."""


class Transient(ProviderError):
    """Worth retrying: overload, rate limit, network trouble, server error."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class Unavailable(ProviderError):
    """Retrying this provider will not help, another might: bad key, missing model, no quota."""


class InvalidRequest(ProviderError):
    """The request itself is wrong. Neither a retry nor another provider will fix it."""


class Provider(Protocol):
    name: str
    price: Price

    async def complete(self, request: Request, timeout: float) -> Completion: ...
