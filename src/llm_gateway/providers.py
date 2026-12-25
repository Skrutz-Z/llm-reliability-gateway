"""Adapters for Claude and for local models served by Ollama."""

from __future__ import annotations

from typing import Any

import anthropic
import httpx

from .types import Completion, InvalidRequest, Price, Request, Transient, Unavailable

OPUS_PRICE = Price(input=4.0, output=20.0)
FREE = Price()


def _retry_after(headers: Any) -> float | None:
    try:
        return max(0.0, float(headers.get("retry-after", "")))
    except ValueError:
        return None


class AnthropicProvider:
    """Claude through the official SDK. Credentials come from the environment."""

    def __init__(
        self,
        name: str = "claude",
        model: str = "claude-opus-5-5",
        price: Price = OPUS_PRICE,
        client: anthropic.AsyncAnthropic | None = None,
    ) -> None:
        self.name, self.model, self.price = name, model, price
        # The gateway owns retries. Two layers of retries would multiply the load in an outage.
        self._client = client or anthropic.AsyncAnthropic(max_retries=0)

    async def complete(self, request: Request, timeout: float) -> Completion:
        options: dict[str, Any] = {}
        if request.system:
            options["system"] = request.system
        if request.schema is not None:
            options["output_config"] = {"format": {"type": "json_schema", "schema": request.schema}}
        try:
            response = await self._client.messages.create(
                model=self.model,
                max_tokens=request.max_tokens,
                messages=[{"role": "user", "content": request.prompt}],
                timeout=timeout,
                **options,
            )
        except anthropic.EnforcedSpendLimitReachedError as exc:
            raise Unavailable(exc.message) from exc  # a 429 that no retry will fix
        except anthropic.RateLimitError as exc:
            raise Transient("rate limited", _retry_after(exc.response.headers)) from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code in (400, 413, 422):
                raise InvalidRequest(exc.message) from exc
            if exc.status_code in (408, 409) or exc.status_code >= 500:
                message = f"HTTP {exc.status_code}"
                raise Transient(message, _retry_after(exc.response.headers)) from exc
            raise Unavailable(f"HTTP {exc.status_code}: {exc.message}") from exc
        except anthropic.APITimeoutError as exc:
            raise TimeoutError from exc
        except anthropic.APIConnectionError as exc:
            raise Transient("connection failed") from exc
        except (anthropic.AnthropicError, TypeError) as exc:
            raise Unavailable(f"client not configured: {exc}") from exc
        return Completion(
            text="".join(block.text for block in response.content if block.type == "text"),
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            model=response.model,
            refused=response.stop_reason == "refusal",
        )


class OllamaProvider:
    """A local model. Useful as a last resort that does not depend on the network."""

    def __init__(
        self,
        name: str = "ollama",
        model: str = "phi4-mini",
        base_url: str = "http://localhost:11434",
        price: Price = FREE,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.name, self.model, self.price = name, model, price
        self._url = f"{base_url.rstrip('/')}/api/chat"
        self._client = client or httpx.AsyncClient()

    async def complete(self, request: Request, timeout: float) -> Completion:
        messages = [{"role": "user", "content": request.prompt}]
        if request.system:
            messages.insert(0, {"role": "system", "content": request.system})
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"num_predict": request.max_tokens},
        }
        if request.schema is not None:
            body["format"] = request.schema
        try:
            response = await self._client.post(self._url, json=body, timeout=timeout)
        except httpx.ReadTimeout as exc:
            raise TimeoutError from exc
        except httpx.TransportError as exc:
            raise Transient(f"connection failed: {type(exc).__name__}") from exc
        if response.status_code == 400:
            raise InvalidRequest(response.text[:200])
        if response.status_code == 429 or response.status_code >= 500:
            message = f"HTTP {response.status_code}"
            raise Transient(message, _retry_after(response.headers))
        if response.status_code != 200:
            raise Unavailable(f"HTTP {response.status_code}: {response.text[:200]}")
        payload = response.json()
        return Completion(
            text=payload["message"]["content"],
            input_tokens=payload.get("prompt_eval_count", 0),
            output_tokens=payload.get("eval_count", 0),
            model=payload.get("model", self.model),
        )
