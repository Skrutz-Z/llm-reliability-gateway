# llm-reliability-gateway

[![CI](https://github.com/Skrutz-Z/llm-reliability-gateway/actions/workflows/ci.yml/badge.svg)](https://github.com/Skrutz-Z/llm-reliability-gateway/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

A small gateway that sits between your product and its language models. It keeps answers coming through outages, hangs and malformed output, and it stops runaway spend before it happens.

It works with Claude through the official SDK and with local models through [Ollama](https://ollama.com). Use it as a Python library, a command line tool or an HTTP service.

```text
$ llm-gateway ask --schema examples/ticket_schema.json --config examples/gateway.yaml \
    "Classify this support ticket: I was charged twice this month and need a refund today!"

  "data": {"category": "billing", "urgent": true},
  "provider": "local",
  "attempts": [
    {"provider": "claude", "outcome": "unavailable", "detail": "client not configured: ..."},
    {"provider": "local",  "outcome": "ok", "seconds": 11.25}
  ]
```

That is a real run on a laptop without a Claude API key. The gateway moved on to a local Phi-4 Mini, checked the answer against the schema, and recorded what happened.

## Results

The chaos benchmark runs the real gateway code against **simulated** providers: 10 minutes of traffic at 2 requests per second, averaged over 5 runs. Each cell shows usable answers, then 95th percentile latency.

| Scenario | Single call | Retry up to 3 times | Gateway without breaker | **Gateway** |
|---|---|---|---|---|
| Normal day | 98.7%, 2.8 s | 99.6%, 2.8 s | 100%, 2.8 s | **100%, 2.8 s** |
| Primary down for 3 min | 69.9%, 2.6 s | 70.6%, 2.6 s | 100%, 3.2 s | **100%, 2.9 s** |
| Primary hangs for 3 min | 75.5%, 30.0 s | 86.0%, 24.9 s | 100%, 18.1 s | **100%, 4.9 s** |
| 10% malformed JSON | 88.8%, 2.8 s | 89.6%, 2.8 s | 100%, 3.6 s | **100%, 3.6 s** |
| Primary down, backup weak | 69.9%, 2.6 s | 70.6%, 2.6 s | 97.6%, 3.3 s | **96.8%, 2.9 s** |

- **Retries barely help in an outage** (69.9% to 70.6%), and they triple the calls to a provider that is already down: 1,051 instead of 351. The gateway makes 18.
- **The circuit breaker is mainly about latency.** When the primary hangs, it cuts the 95th percentile from 18.1 to 4.9 seconds.
- **The breaker has a cost.** With a weak backup it sometimes shuts out both providers at once and loses 0.8 points of availability.

**Read the numbers with care.** Failure rates and latencies are my assumptions, not measurements of any real provider. Providers fail independently here, and in real life they sometimes fail together. The benchmark compares strategies and does not predict your uptime. Full tables are in [`results/chaos.md`](results/chaos.md).

## What it does

| Problem | Response |
|---|---|
| Overload, rate limit, network error | Retry with jittered backoff. Honour a short `retry-after`, and move on if it is long. |
| Provider down or hanging | Per-attempt timeout, then a circuit breaker that tests recovery with a single request. |
| Bad key, missing model, no quota | Go straight to the next provider. |
| Invalid request | Stop at once, because no provider will fix it. |
| Malformed or off-schema JSON | Validate, retry, then fail over. |
| Model refuses for safety reasons | Return the refusal. It is never passed around until some model agrees. |
| Runaway spend | Reserve the worst-case cost *before* each call, per tenant and day. |
| Slow everything | One deadline covers the whole request, including retries. |

Every response includes the full list of attempts, with outcome, time and cost.

## Quick start

```bash
git clone https://github.com/Skrutz-Z/llm-reliability-gateway.git
cd llm-reliability-gateway
pip install -e ".[dev]"

llm-gateway simulate --seeds 1                       # no keys or models needed
cp examples/gateway.yaml gateway.yaml
ollama pull phi4-mini                                # local fallback
llm-gateway ask "Say hello"                          # add ANTHROPIC_API_KEY to use Claude first
llm-gateway serve --port 8080
```

```bash
curl localhost:8080/v1/complete -H "content-type: application/json" \
  -d '{"prompt": "Say hello", "tenant": "acme"}'
```

As a library:

```python
from llm_gateway import Gateway, Request
from llm_gateway.providers import AnthropicProvider, OllamaProvider

gateway = Gateway([AnthropicProvider(), OllamaProvider()])
result = await gateway.complete(Request("Classify this ticket: ...", schema=schema))
```

To add a provider, write a class with `name`, `price` and an async `complete` method that raises `Transient`, `Unavailable` or `InvalidRequest`.

## Limitations

- **One process.** Budgets and breakers live in memory, so several replicas do not share them, and a restart resets the day's spend.
- **No authentication.** The server listens on localhost only and trusts the `tenant` field. Put it behind your own auth.
- **No streaming, tool use or multi-turn chat.**
- **The Claude adapter is tested against a stubbed API**, not yet against the live one. The Ollama adapter has been run against a real local model.
- **A backup model is a different model.** Schema checks catch malformed answers, not worse ones. Evaluate your prompts on every provider you list.

How the pieces fit together is described in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## License

[MIT](LICENSE)
