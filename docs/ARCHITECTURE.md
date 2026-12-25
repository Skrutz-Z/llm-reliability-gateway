# Architecture

```text
Request --> for each provider, up to N attempts:
              breaker open? --> skip to next provider
              reserve worst-case cost --> over budget? --> next provider
              call with a timeout
              record health, settle real cost
              validate --> ok --> Result
                       --> bad --> retry, then next provider
```

## Errors have three kinds

Adapters translate every provider error into one of three classes, so the gateway never looks at status codes.

| Class | Meaning | Action |
|---|---|---|
| `Transient` | May work in a moment | Retry, then next provider |
| `Unavailable` | This provider cannot help now | Next provider |
| `InvalidRequest` | The request is wrong | Stop |

An exhausted spend limit arrives as HTTP 429, like a rate limit, but retrying cannot fix it. The Claude adapter maps it to `Unavailable`.

## Only one layer retries

The Anthropic SDK retries by default. The adapter turns that off (`max_retries=0`), because two layers with three attempts each would send nine calls to a struggling provider.

## Circuit breaker

Five consecutive failures open the breaker for 20 seconds, or longer if `retry-after` says so. After that, exactly one request is let through as a probe while the others keep using the backup. If the probe is cancelled, its permit is released. Otherwise no request would ever reach that provider again.

Bad output counts as healthy. The provider answered, and the problem is the content.

## Budget

Comparing recorded spend with the limit fails under load: ten simultaneous requests all see the same low number and all pass. The gateway reserves the worst case first (a high estimate of input tokens plus `max_tokens`), then replaces it with the real cost. A timed-out call keeps its full reservation, because the provider may still bill for it.

## Refusals

A refusal is returned to the caller with `refused: true`. Treating it as a failure would turn the gateway into a tool for finding the least careful model. If legitimate prompts are being declined, look at provider-side options such as Claude's server-side fallbacks, as a deliberate choice for that use case.

## Virtual clock

`VirtualClockLoop` is an asyncio event loop that jumps to the next timer instead of sleeping. The benchmark and the tests run the production code unchanged, including its timeouts and backoff, and a 60-second hang takes no real time.
