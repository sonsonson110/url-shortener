# Prediction: cold-cache burst (written before any cold-burst run)

Written 2026-11-29 by the agent, before the experiment, while the owner was away. **The owner made no
prediction for this experiment**; everything below is the agent's own model and is labelled as such.

## Experiment

Steady load at 2500 redirects/s (Zipf s=1 over 10M links, TTL 60 s), warm cache. Redis is flushed
(`FLUSHDB`) three times per run, 90 s apart. Lock off (v2 setup) vs lock on (v3 setup), 2 runs each,
so 6 flush events per variant. Measured per flush: Postgres loads and distinct keys stored in the
first 10 s / 30 s (duplicates = loads - keys), peak per-second p99, recovery time, dropped requests.

## Agent's model

- Right after the flush every request misses, so Postgres goes from about 1,050 to about 2,500 lookups
  per second for the first seconds, then falls back as the hot keys are reloaded (they are requested
  most, so they come back first). Postgres handled 2,500 lookups/s in v0 at about 55% CPU, so the
  database itself is not expected to be the problem.
- A duplicate load needs a second request for the same key while the first load is still in
  flight. A load takes about 1-3 ms (Redis GET, Postgres, Redis SET), so the expected duplicates are
  about (request rate x load time) per second at most: 2,500/s x 0.003 s = about 8 per second, or
  **fewer than 100 in the first 10 s, under 1% of the ~15,000 loads**, unless the burst overloads the
  app and the load time grows.
- The app is the weak point: a miss costs more app CPU than a hit (three steps instead of one).
  Expected: a per-second p99 peak of tens of ms in the seconds after the flush, recovery within about
  10 s with the lock off.
- With the lock on, duplicates should be close to 0 (only waiters that time out after 200 ms load
  again). But every miss also pays for `SET NX`, the re-check `GET` and the release script, and in
  the burst nearly every request misses. So the app should hit its CPU cap sooner: **a higher peak
  p99 and a recovery at least as long as with the lock off**, possibly with some `wait_timeout`s if the
  app stalls.

## Summary of predicted numbers

| | lock off | lock on |
|---|---|---|
| duplicate loads, first 10 s | < 100 (< 1% of loads) | about 0 (only timeouts) |
| peak per-second p99 | tens of ms | higher than lock off |
| recovery | <= ~10 s | >= lock off |

If this holds, the lock's protection is worth fewer than 100 Postgres queries per cold start under
this workload, while it costs latency in exactly that moment.
