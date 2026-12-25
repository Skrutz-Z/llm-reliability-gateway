"""Adapters against stubbed HTTP, so the request and error handling are tested without a key."""

import asyncio
import json

import anthropic
import httpx
import httpx2
import pytest

from llm_gateway import Request
from llm_gateway.providers import AnthropicProvider, OllamaProvider
from llm_gateway.types import InvalidRequest, Transient, Unavailable

SCHEMA = {"type": "object"}


def claude(status, body, headers=None, seen=None):
    def handle(request):
        if seen is not None:
            seen.append(json.loads(request.content))
        return httpx2.Response(status, json=body, headers=headers)

    http = anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handle))
    return AnthropicProvider(
        client=anthropic.AsyncAnthropic(api_key="test", max_retries=0, http_client=http)
    )


def message(stop_reason="end_turn", text="hello"):
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [
            {"type": "thinking", "thinking": "", "signature": "x"},
            {"type": "text", "text": text},
        ],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 12, "output_tokens": 3},
    }


def error(kind):
    return {"type": "error", "error": {"type": kind, "message": kind}}


def test_claude_request_and_response():
    seen = []
    request = Request("hi", system="be brief", max_tokens=50, schema=SCHEMA)
    completion = asyncio.run(claude(200, message(), seen=seen).complete(request, 5))
    assert (completion.text, completion.input_tokens, completion.refused) == ("hello", 12, False)
    assert seen[0] == {
        "model": "claude-opus-5-5",
        "max_tokens": 50,
        "system": "be brief",
        "messages": [{"role": "user", "content": "hi"}],
        "output_config": {"format": {"type": "json_schema", "schema": SCHEMA}},
    }


def test_claude_refusal_is_flagged():
    completion = asyncio.run(claude(200, message("refusal", "")).complete(Request("hi"), 5))
    assert completion.refused


@pytest.mark.parametrize(
    ("status", "kind", "expected"),
    [
        (400, "invalid_request_error", InvalidRequest),
        (401, "authentication_error", Unavailable),
        (404, "not_found_error", Unavailable),
        (429, "rate_limit_error", Transient),
        (500, "api_error", Transient),
        (529, "overloaded_error", Transient),
    ],
)
def test_claude_errors_are_classified(status, kind, expected):
    provider = claude(status, error(kind), {"retry-after": "7"})
    with pytest.raises(expected) as info:
        asyncio.run(provider.complete(Request("hi"), 5))
    if expected is Transient:
        assert info.value.retry_after == 7


def ollama(handle):
    return OllamaProvider(client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))


def test_ollama_request_and_response():
    seen = []

    def handle(request):
        seen.append(json.loads(request.content))
        body = {"message": {"content": "{}"}, "prompt_eval_count": 5, "eval_count": 2}
        return httpx.Response(200, json=body)

    completion = asyncio.run(ollama(handle).complete(Request("hi", schema=SCHEMA), 5))
    assert (completion.text, completion.output_tokens) == ("{}", 2)
    assert seen[0]["format"] == SCHEMA


def test_ollama_errors_are_classified():
    def refuse(request):
        raise httpx.ConnectError("refused")

    for handle, expected in [
        (refuse, Transient),
        (lambda r: httpx.Response(503), Transient),
        (lambda r: httpx.Response(404, json={"error": "no model"}), Unavailable),
    ]:
        with pytest.raises(expected):
            asyncio.run(ollama(handle).complete(Request("hi"), 5))
