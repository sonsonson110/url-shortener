# Prediction: Redis down under load (written before any run)

Written 2026-11-30 by the **owner**, before the experiment was built. Recorded verbatim (lightly
formatted), to be graded against the measured result.

## Experiment

The cached build (v2 setup, lock off, the default since 2026-11-30) under steady load at 2500 req/s.
Partway through the measurement Redis becomes unreachable for the app (through Toxiproxy), then comes
back. `RedirectCache` fails open: a Redis error falls back to Postgres.

## Owner's prediction

- p99 would get a bit higher compared to v0, as `LinkService` has to go through `RedirectCache`.
- The app's timeout to Redis definitely makes things worse than v0: every network call and exception
  catch is costly. Assumption: **p99 about 2× the v2-redis-cache version** (v2 at 2500 req/s: 7.3 ms,
  so about 15 ms; v0: 14 ms).

(The two bullets above are for the **refused** mode: Redis is gone and connections are refused.)

- **Hangs** (network partition: packets vanish, nothing answers): "so much worse, as each request
  waits up to 2 seconds before it hits the DB path. **p99 straight > 2 s.**"
- **Recovery** (after Redis is back, until the app uses the cache again): "around **2 seconds**, a
  blind guess."
- Slow mode (+latency): no prediction; not run in the first round.

## Reference numbers (2026-11-29, 2500 req/s, medians of 3 runs)

| | p50 | p95 | p99 |
|---|---|---|---|
| v0-naive (no cache) | 0.63 ms | 2.5 ms | 14 ms |
| v2-redis-cache (Redis healthy) | 0.46 ms | 1.5 ms | 7.3 ms |

## Grading (2026-12-01, after the runs; see REPORT.md "Redis down under load")

| prediction | measured | grade |
|---|---|---|
| Refused: p99 about 2× v2, ≈ 15 ms | p99 10.2–10.3 s (the k6 cap), 102–118 of 2500 req/s served, ≈ 96% dropped | **wrong** by about 700×; the mechanism was missed |
| Hang: "p99 straight > 2 s", each request waits up to 2 s | p99 10.2–11.7 s, the same throughput collapse | **right in direction**, the per-request 2 s wait is exactly what happens; the size was missed |
| Recovery about 2 s | hang: first cache hit 1 s, full service 3 s; refused: 5 s and 5–6 s | **close for hang, off for refused** |

What the predictions missed:

1. **Refused is not fast.** Lettuce queues commands while it reconnects and lets them time out at 2 s, so
   "refused" behaves exactly like "hang". A refused connection is only cheap if the client rejects
   commands while disconnected.
2. **A per-request wait becomes a throughput cap.** 2 s per request × 200 threads = 100 req/s at most.
   Above that, requests queue, so the latency is set by the queue, not by the timeout. The per-request
   cost ("every network call and exception catch is costly") is microseconds; the thread held for 2 s is
   what matters.
3. **Fail-open is not "v0 plus a little".** v0 never touches Redis. Fail-open only equals v0 if the app
   stops calling Redis once it is known to be down (a circuit breaker) or the call fails in microseconds.
