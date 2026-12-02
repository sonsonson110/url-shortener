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

## Grading (2026-12-03, after the runs; see REPORT.md "Redis down under load, with fail-fast")

| prediction | measured | grade |
|---|---|---|
| p99 near v0, never equal (single instance) | refused: full 2,500 req/s, p99 5.5–6.7 ms (v0: 14 ms); hang: 1,530 req/s, 39% dropped, p99 3.5–3.7 s | **right for refused** (it now behaves like v0; the p99 even came out lower than v0's older number), **wrong for hang** |
| Recovery: reconnect backoff up to 30 s + cache fill, about 38 s | refused: first cache hit 4 s, full rate 0–6 s; hang: first hit 13–21 s, full rate 25–30 s | **wrong for refused**; **close for hang, but for another reason** |

Notes:

1. **The 30 s figure came from the agent**, not the owner: "Lettuce reconnects with an exponential backoff
   that grows up to 30 s by default." The upper limit is Lettuce's default, but the measured reconnect
   took about 4 s after a 120 s outage, so the delay did not reach that limit here. Why is not known; the
   app's log, where Lettuce logs each reconnect attempt, wasn't saved. The prediction built on a claim
   the agent hadn't checked against a measurement.
2. **A hung connection never reconnects**: it was never disconnected. Its slow recovery (13–30 s) comes
   from answering the backlog of commands that piled up on the open connection, not from a backoff. The
   number was close; the mechanism was not.
3. What was missed in the hang case: bounding each request (50 ms) doesn't bound the work still flowing
   into the shared connection.
