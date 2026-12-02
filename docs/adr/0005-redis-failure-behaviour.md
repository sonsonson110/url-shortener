# 0005. Redirect behaviour when Redis is down or slow

**Status:** Accepted 2026-12-02, Option B, by the owner's decision below (Context and Options drafted by
the agent on 2026-12-01; Consequences to be written by the owner after the re-run)

**Date:** 2026-12-01

## Context

`RedirectCache` reads Redis first and fails open: any Redis exception is counted
(`links.cache{result="error"}`) and the redirect is served from Postgres. The integration test
`RedisFailureTest` proves that this is correct: with Redis refused or hung, redirects still return 302, and
the cache is used again once Redis is back.

Under load it is not enough. The Redis-down test (REPORT.md "Redis down under load", 2500 req/s, Redis cut
for 120 s) measured:

- Served redirects fell from 2,500 to 102–118 req/s; about 96% of arrivals were dropped; p99 10–12 s
  (the k6 VU cap). Refused and hung Redis behave the same.
- Cause: every request waits for the 2 s Lettuce timeout on a Tomcat thread. 200 threads / 2 s = 100
  req/s. Lettuce also queues commands while it reconnects, so a refused connection is not fast either.
- Postgres was not the limit: v0 (no Redis at all) handles the same load at p99 14 ms.
- Recovery: 3 s after a hang, 5–6 s after a refused connection (Lettuce reconnect backoff).

Constraints:

- Redirect correctness must not depend on Redis (the cache holds no data that Postgres doesn't).
- Every dependency needs a documented failure behaviour plus a test (AGENTS.md).
- Resilience4j is in the approved stack and already a dependency (`resilience4j-spring-boot3` 2.2.0).
- Several instances share one Redis (v4, Kubernetes later): Redis down hits all of them at once, and
  Postgres then gets the full load without a cache.

## Options Considered

### A. Keep fail-open as it is

**Pros:** No change; correct results.
**Cons:** Measured: an outage at 2500 req/s while Redis is unreachable.

### B. Short Redis timeout (for example 50–100 ms) and reject commands while disconnected

Set `spring.data.redis.timeout` low and Lettuce's `disconnectedBehavior` to reject commands, so a refused
connection fails in microseconds and a hang costs at most the timeout.

**Pros:** Small config change; refused becomes about as cheap as v0.
**Cons:** A hang still holds every thread for the timeout: 200 threads / 0.1 s = 2,000 req/s, still under
2500. A healthy Redis with a GC pause or slow command now produces errors and extra Postgres load.

### C. Circuit breaker around Redis calls (Resilience4j)

After a failure rate above a threshold, open the circuit: skip Redis entirely and go straight to Postgres
(v0 behaviour) for a wait period, then let a few calls probe Redis (half-open) and close when they succeed.
Usually combined with B's shorter timeout.

**Pros:** During the outage the app behaves like v0 (measured to hold 2500 req/s); bounded cost to detect
the failure; standard pattern; metrics for the breaker state.
**Cons:** More moving parts and settings to tune (failure threshold, window, wait duration); recovery is
delayed by the wait duration; each instance has its own breaker and decides separately.

### D. Fail closed: return 503 for redirects while Redis is down

**Pros:** Protects Postgres from a sudden full load.
**Cons:** Turns a cache outage into a user-visible outage even though Postgres could serve the load;
contradicts "correctness does not depend on Redis".

## Decision

Owner, 2026-12-02 (verbatim): "i changed my mind when you tell me about the use case and feature of a
circuit breaker in this case. this might put more pressure on the app, without a clear benefit. my
decision is: a short timeout plus failing fast while disconnected". Timeout value: 50 ms (agent's
suggestion, accepted by the owner: "ok").

Implemented as:

- `spring.data.redis.timeout: ${REDIS_TIMEOUT:50ms}` (was 2000 ms).
- Lettuce `disconnectedBehavior = REJECT_COMMANDS` (`ShortenerConfig.redisFailFast`): while the
  connection is down, commands fail at once instead of queuing until the timeout.
- Fail-open as before: a Redis error is counted and the redirect is served from Postgres. The warning is
  logged at most once per 10 s (with the number of suppressed errors), so that an outage at full load
  doesn't log every request.
- Lettuce's reconnect backoff is left at its default (exponential, capped at 30 s).
- Option C (circuit breaker) was considered and not chosen. Note from the discussion: an open breaker
  lowers the app's load (Redis is skipped entirely); its costs are code, settings to tune, recovery
  delayed by the open-state wait, and a separate decision per instance. Revisit if B's re-run shows that
  a hung Redis still overloads the app (with a 50 ms timeout each request still waits it out:
  200 threads / 50 ms = 4,000 req/s at most).

## Consequences

_To be written by the owner, after the decision._

## Evidence

- `RedisFailureTest` (refused and hung Redis, redirects fall back to Postgres, the cache comes back).
- Redis-down bench: `benchmarks/results/redis-fault/` (5 valid runs, commit `07623e2`), REPORT.md "Redis
  down under load", the owner's graded prediction in `benchmarks/predictions/redis-down.md`.
- `RedisFailureTest` checks fail-fast: with Redis refused, 10 redirects take under 300 ms (they fail
  without the `REJECT_COMMANDS` setting, verified 2026-12-02); with Redis hung, a redirect takes 40 ms–1 s.
- Lettuce command latency buckets (`lettuce.command.completion`, SLOs 1–100 ms) show how close healthy
  commands get to the 50 ms timeout.
- Re-run of `REDIS_FAULT=refused` and `REDIS_FAULT=hang` with this change (2026-12-02,
  `benchmarks/results/redis-fault-failfast/`, REPORT.md "Redis down under load, with fail-fast"); the
  owner's prediction graded in `benchmarks/predictions/redis-fail-fast.md`.

## Re-run result (2026-12-03, agent; for the owner's Consequences)

- **Refused: fixed.** Full 2,500 req/s from Postgres during the outage, p99 5.5–6.7 ms, cache used again
  about 4 s after Redis came back.
- **Hang: not fixed.** The first seconds work as designed (2,500 req/s at about 51 ms each), but
  unanswered commands pile up on the open shared connection, and the app degrades to about 130 req/s
  after 2 minutes; recovery takes 25–30 s while the pile is answered. This is the case named above as the
  reason to revisit ("if B's re-run shows that a hung Redis still overloads the app").
- Healthy Redis: no GET or SET over 50 ms in about 2 million commands; the timeout causes no false errors
  at this load.
- Options for the owner to decide between (not decided):
  1. Bound the pile: Lettuce `requestQueueSize` (default unbounded) rejects new commands once that many
     are waiting, so a hung connection fails fast after the first N commands, as a refused one does.
  2. Option C after all (circuit breaker): once timeouts pass a threshold, stop sending commands at all,
     so no pile builds, and probe Redis now and then.
  3. Detect the dead connection and reconnect (TCP keepalive or user timeout, or closing the connection
     after repeated timeouts), so a hang turns into a refused case.
  4. Accept it, and document a hung Redis as a known limitation.
