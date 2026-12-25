# Chaos benchmark

5 runs of 10 simulated minutes at 2 requests per second. An answer is usable when it is valid JSON and arrives within 30 seconds. Three-minute incidents run from minute 3 to minute 6.

## Normal day

| Strategy | Usable answers | p50 | p95 | Calls to primary, min 3-6 |
|---|---|---|---|---|
| Single call | 98.7% | 1.5 s | 2.8 s | 351 |
| Retry up to 3 times | 99.6% | 1.5 s | 2.8 s | 354 |
| Gateway without breaker | 100.0% | 1.5 s | 2.8 s | 356 |
| **Gateway** | 100.0% | 1.5 s | 2.8 s | 356 |

## Primary outage, 3 min

| Strategy | Usable answers | p50 | p95 | Calls to primary, min 3-6 |
|---|---|---|---|---|
| Single call | 69.9% | 1.2 s | 2.6 s | 351 |
| Retry up to 3 times | 70.6% | 1.4 s | 2.6 s | 1051 |
| Gateway without breaker | 100.0% | 1.7 s | 3.2 s | 701 |
| **Gateway** | 100.0% | 1.5 s | 2.9 s | 18 |

## Primary hangs, 3 min

| Strategy | Usable answers | p50 | p95 | Calls to primary, min 3-6 |
|---|---|---|---|---|
| Single call | 75.5% | 1.7 s | 30.0 s | 351 |
| Retry up to 3 times | 86.0% | 1.7 s | 24.9 s | 828 |
| Gateway without breaker | 100.0% | 1.7 s | 18.1 s | 622 |
| **Gateway** | 100.0% | 1.5 s | 4.9 s | 96 |

## 10% bad JSON, all day

| Strategy | Usable answers | p50 | p95 | Calls to primary, min 3-6 |
|---|---|---|---|---|
| Single call | 88.8% | 1.5 s | 2.8 s | 351 |
| Retry up to 3 times | 89.6% | 1.5 s | 2.8 s | 354 |
| Gateway without breaker | 100.0% | 1.6 s | 3.6 s | 394 |
| **Gateway** | 100.0% | 1.6 s | 3.6 s | 394 |

## Outage and weak backup, 3 min

| Strategy | Usable answers | p50 | p95 | Calls to primary, min 3-6 |
|---|---|---|---|---|
| Single call | 69.9% | 1.2 s | 2.6 s | 351 |
| Retry up to 3 times | 70.6% | 1.4 s | 2.6 s | 1051 |
| Gateway without breaker | 97.6% | 1.7 s | 3.3 s | 702 |
| **Gateway** | 96.8% | 1.5 s | 2.9 s | 18 |
