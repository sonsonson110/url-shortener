# 0005. Redirect behaviour when Redis is down or slow

**Status:** Proposed (Context and Options drafted by the agent on 2026-12-01; **Decision and Consequences
are the owner's to write**)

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

_To be written by the owner._

## Consequences

_To be written by the owner, after the decision._

## Evidence

- `RedisFailureTest` (refused and hung Redis, redirects fall back to Postgres, the cache comes back).
- Redis-down bench: `benchmarks/results/redis-fault/` (5 valid runs, commit `07623e2`), REPORT.md "Redis
  down under load", the owner's graded prediction in `benchmarks/predictions/redis-down.md`.
- After the chosen change: re-run `REDIS_FAULT=refused` and `REDIS_FAULT=hang` and compare.
