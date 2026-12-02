# Prediction: Redis down under load, with fail-fast (written before any run)

Written 2026-12-02 by the **owner**, before the runs. Recorded verbatim (lightly formatted), to be graded
against the measured result.

## Experiment

Same as `redis-down.md` (v2 setup, lock off, 1 instance, 2500 req/s, Redis cut through Toxiproxy from 60 s
to 180 s of the measurement, modes `refused` and `hang`), with ADR 0005's change: Redis command timeout
50 ms (was 2 s) and Lettuce rejects commands while disconnected (it used to queue them). No circuit
breaker. Lettuce's reconnect backoff is left at its default (exponential, capped at 30 s).

## Owner's prediction

- Served req/s and p99 while Redis is down: "p99 is near v0, never equal, for a single instance."
  (v0 at 2500 req/s: p50 0.63 ms, p95 2.5 ms, p99 14 ms.)
- Recovery after Redis is back (until the app uses the cache again): "based on the exponential retry. You
  said grow up to 30 s. So that is the number + cache fill up after restoration, **about 38 s**."
- The prediction doesn't separate refused from hang.

## Reference numbers

| | served during the fault | p99 during | cache used again after |
|---|---|---|---|
| before ADR 0005 (2 s timeout, commands queued), refused | 102–118 req/s | 10.2–10.3 s | 5 s |
| before ADR 0005, hang | 104–113 req/s | 10.2–11.7 s | 1 s |
| v0-naive (no Redis) | 2,500 req/s | 14 ms | n/a |
