# Prediction: cold-cache burst with a slow database (written before any slow-database run)

Written 2026-11-29 by the agent, before the experiment, while the owner was away. **The owner made no
prediction for this experiment**; everything below is the agent's own model.

## Experiment

As the cold-cache burst (`cold-burst.md`): 2500 redirects/s, Redis flushed at 90, 180 and 270 s, lock
off vs lock on, 2 runs each. The difference: the app reaches Postgres through Toxiproxy, which adds
**5 ms** to every response from Postgres (`DB_LATENCY_MS=5`). So a cache load takes about 5 ms instead
of well under 1 ms.

Why 5 ms and not 20: the app sends about 1,080 lookups/s to Postgres in steady state (about 1,300/s right
after a flush). At 20 ms each that needs about 22-26 connections busy at once, more than the Hikari pool
(10), so the run would measure pool exhaustion, not the stampede. At 5 ms it needs about 5.5-6.5.

## Agent's model

- A duplicate load needs a second request for a key while that key's first load is in flight. For a key
  requested at r_k per second, a load taking L seconds collects about r_k x L duplicates (while r_k x L < 1).
  Summed over all keys that get reloaded, that is at most about (total request rate) x L per flush:
  2,500/s x 0.005 s = **about 12 duplicates per flush, lock off**, plus a few more on the hottest keys,
  whose r_k x L is close to 1 (the top key gets about 150 req/s, so 0.75 per load).
- With the lock on, those requests wait instead (`waited_hit`), so duplicates go to about 0 and
  `waited_hit` rises to about the same number (tens per flush).
- Latency: every miss now waits about 5 ms for Postgres, so p50 rises in both settings, and more so right
  after a flush (more misses). The lock adds its Redis calls on top, and a waiter sleeps at least one poll
  (10 ms), so p99 after a flush is expected to be **higher with the lock on**.
- Steady state: p50 roughly 0.5 ms + 0.44 x 5 ms, i.e. about 2.5-3 ms, the same with or without the lock.

## Summary of predicted numbers

| per flush | lock off | lock on |
|---|---|---|
| duplicate loads, first 10 s | about 10-30 | about 0 |
| `waited_hit`, first 10 s | - | about 10-30 |
| p50 in the 10 s after the flush | higher than without the slow database | higher than lock off |

If this holds, the lock saves tens of Postgres queries per cold start even with a 5 ms database, still far
below anything Postgres would notice at about 1,300 lookups/s.
