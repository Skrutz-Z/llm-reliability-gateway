"""HTTP front end."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .gateway import Gateway, GatewayError
from .types import Request

STATUS = {"invalid_request": 400, "budget": 402, "exhausted": 502, "deadline": 504}


class CompletionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1)
    system: str = ""
    max_tokens: int = Field(4096, ge=1, le=16_000)
    json_schema: dict[str, Any] | None = None
    tenant: str = "default"


def build_app(gateway: Gateway) -> FastAPI:
    app = FastAPI(title="llm-reliability-gateway")
    outcomes: Counter = Counter()

    @app.post("/v1/complete")
    async def complete(body: CompletionBody) -> Any:
        fields = body.model_dump()
        request = Request(schema=fields.pop("json_schema"), **fields)
        try:
            result = await gateway.complete(request)
        except GatewayError as exc:
            attempts = exc.attempts
            response = JSONResponse(
                {
                    "error": exc.kind,
                    "message": str(exc),
                    "attempts": [asdict(a) for a in attempts],
                },
                status_code=STATUS[exc.kind],
            )
        else:
            attempts = result.attempts
            response = asdict(result)
        outcomes.update(f"{a.provider}.{a.outcome}" for a in attempts)
        return response

    @app.get("/status")
    async def status() -> dict[str, Any]:
        return {
            "breakers": {name: b.state for name, b in gateway.breakers.items()},
            "attempts": dict(outcomes),
        }

    return app
