# Contributing

Bug reports, new providers and new failure scenarios are welcome.

## Setup

```bash
pip install -e ".[dev]"
ruff check . && ruff format . && pytest -q
```

## Adding a provider

Implement `complete` in `src/llm_gateway/providers.py`, register it in `config.py`, and cover its error mapping in `tests/test_providers.py` with a stubbed transport. Turn off the client's own retries.

## Adding a scenario

Append it to `SCENARIOS` in `src/llm_gateway/simulate.py`, then run `llm-gateway simulate --out results/chaos.md`.

## Commit messages

Use the imperative mood and keep the summary short, for example "Honour retry-after".
