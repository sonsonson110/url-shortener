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
