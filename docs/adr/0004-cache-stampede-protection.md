# 0004. Cache Stampede Protection for Redirect Cache

**Status:** Accepted, amended 2026-11-30: the lock (Option A) stays in the code but is **off by default** (`CACHE_LOCK_ENABLED=false`), by the owner's decision below

**Date:** 2026-11-25

## Context

v2 adds a Redis cache-aside layer in front of the redirect lookup (`GET /{code}`), TTL 60 s. Key popularity is Zipf(s=1), so a few keys take a large share of traffic (the top key gets about 6% of requests, roughly 180 req/s at 3000 req/s). When a hot key's entry expires, every request that arrives before the first reload finishes also misses and queries Postgres for the same row. That burst is a cache stampede.

Constraints:

- The baseline shows the database is cheap per lookup (about 0.05 ms) and at about 47% CPU at 3000 req/s, so a stampede may not hurt much. The value of protection here is mainly bounded DB load and a defensible design, and it must be measured, not assumed.
- Links can change (delete, expiry, and possibly update later). The cache should not keep serving a changed or removed link longer than necessary.
- Request threads are limited (Tomcat default 200 unless configured). Anything that makes requests wait must be short, or a hot key could block the whole app.

## Options Considered

### A. Per-key lock (single-flight)

On a miss, one request takes a short-lived lock for that key and loads from Postgres. Others wait briefly and re-read the cache.

**Pros:** One DB load per key per expiry; deterministic; the cached value stays a plain value; no staleness beyond the TTL.

**Cons:** Waiting requests see extra latency and hold a thread; the lock needs its own TTL in case the holder dies; one more Redis round trip on a miss.

### B. Probabilistic early refresh (XFetch)

Each hit may refresh the entry before expiry, with a probability that rises as expiry nears.

**Pros:** No waiting, no lock.

**Cons:** The cached value must carry load time and load cost metadata, which makes it larger; it is probabilistic, so there is no guarantee that only one request reloads.

### C. Serve-stale-while-refreshing

Keep a soft and a hard TTL; after the soft TTL, return the old value and refresh in the background.

**Pros:** No one waits; one reload.

**Cons:** Changed or deleted links can be served for up to the hard TTL; usually still needs a lock to make the refresh single.

## Decision

**Amendment (2026-11-30, owner's decision):** turn the lock off by default. Owner's words: "the bench
already prove that. it doesn't help for database slowed by 5 ms either, ... the recovery time is only
helpful for 1 of 3 cache flush." Plain cache-aside is the default; the lock remains available with
`CACHE_LOCK_ENABLED=true` (the v3-stampede-protection setup). Evidence below.

Original decision (2026-11-25): Option A, a per-key lock.

Owner's reasoning:

- Over C: when a link is updated or deleted, the cache should stay up to date, and serving stale values until a hard TTL works against that.
- Over B: it can bloat the cached value, and it is not deterministic.

Parameters (initial values, to be checked by benchmark):

| Parameter | Value | Why |
|---|---|---|
| Lock TTL | 2 s | Safety net only. The reload takes about 0.05 ms, so a live holder releases in milliseconds. The TTL matters only if the holder crashes. |
| Loser poll interval | 10 ms | A loser returns as soon as the winner fills the cache. |
| Loser wait cap | 200 ms | After this, the loser queries Postgres itself. The lookup is cheap, so a fall-through costs little. |

A fixed wait of 3 s (lock 2 s, worst case 5 s) was considered and rejected. The winner fills the cache in milliseconds, so a 3 s sleep is about 1000 times longer than needed. With about 180 req/s on the top key, roughly 540 threads would be asleep at once, more than the default 200 request threads, which would stall every key, not only the hot one. The "5 s is a common UX limit" argument did not hold: the usual response-time references are 0.1 s, 1 s and 10 s, and a redirect is expected to be near-instant.

## Consequences

Draft, to be confirmed or rewritten by the owner:

- A request that loses the lock waits at most 200 ms, then goes to Postgres. Worst-case extra latency on a miss is about 0.2 s, and only for requests that arrive during a reload of the same key.
- If the lock holder crashes, the lock expires after 2 s. Losers never wait that long because they give up after 200 ms.
- When a loser falls through, several requests may query Postgres for the same key. This only happens if the winner is slow, and it is bounded by the wait cap.
- The lock controls who reloads. It does not make the cache fresh after an update or delete; that needs explicit invalidation (delete the cache key on write) on top of the 60 s TTL. Today the API has no update or delete endpoint, so only expiry (410) applies.
- Each miss costs extra Redis calls (try to take the lock, then release it).
- Behavior when Redis is down (fail open to Postgres, or fail closed) is a separate decision, to be recorded in its own ADR.
- Revisit if the benchmark shows lock contention in the tail latency, or if Postgres shows no stampede at all without the lock (then the lock may not be worth its cost).

Agent-drafted from the 2026-11-29 benchmarks (see Evidence), at the owner's request; not the owner's words:

- Under steady Zipf traffic with a 60 s TTL the lock is almost never contended (< 0.1% of misses) but costs three Redis calls on every miss: about +30 points of app CPU and a lower knee (about 4,100 vs 4,630 req/s). The revisit condition above is met.
- Options for the owner: keep the lock but default `CACHE_LOCK_ENABLED` to false until a cold-burst experiment shows a benefit; make it cheaper (for example skip the re-check `GET`, or lock only keys known to be hot); or keep it on and accept the cost as insurance against a cold-cache burst.

## Evidence

Benchmarks of 2026-11-29 (`benchmarks/REPORT.md`, sections v2-redis-cache and v3-stampede-protection; raw
results in `benchmarks/results/v2-redis-cache/` and `benchmarks/results/v3-stampede-protection/`). Same
build (`8c475ac`), lock switched with `CACHE_LOCK_ENABLED`; steady Zipf(s=1) traffic at 2500 req/s, TTL 60 s,
3 runs each.

- **Lock contention:** per run, about 318,000 cache misses; 317,210–318,572 took the lock uncontended,
  183–203 waited and were served by the winner, 8–19 hit the 200 ms wait cap, 5–11 found the value on
  the re-check. The lock removed fewer than 0.1% of misses from Postgres.
- **DB loads without the lock:** Postgres received exactly one query per miss (about 316,000 per run);
  from the v3 counters, concurrent misses on one key are a few hundred per 5 minutes. Not measured per
  key per expiry.
- **Cost of the lock:** steady-state app CPU 111–113% → 140–144%, Redis CPU 16–17% → 28%, steady-state
  p95 6.9 → 11.5 ms and p99 18.5 → 32.5 ms (medians of 10-second windows), p99 < 200 ms up to about
  4,100 req/s instead of about 4,630. With little CPU headroom left, the startup burst at the beginning
  of each measured run lasted about 100 s and dropped about 25,000 requests (v2: 10–40 s).
- **Postgres CPU:** 21–23% with or without the lock (v0: 54–57%).
- **Not measured then:** request thread usage on the hot key, and behaviour in a cold-cache burst (measured
  since, below).

Re-run with the fixed warm-up (2026-11-29, `REPORT.md` "Current comparison", tooling `bb15442`, 3 valid
runs each, true percentiles): v2 p50/p95/p99 0.46 / 1.5 / 7.3 ms, v3 0.53 / 3.0 / 17 ms; app CPU 107–110% →
132–135%, Redis CPU 17% → 30%. The lock was contended on 2–9 of about 324,000 misses per run (`waited_hit`),
0 `wait_timeout`.

Cold-cache burst (2026-11-29, `REPORT.md` "Cold-cache burst", runs in `benchmarks/results/cold-burst/`,
commit `3b7cce2`, clean tree): Redis `FLUSHDB` three times per run under 2500 req/s, 2 runs per setting,
6 flushes each.

- **Duplicate loads:** about 0 with and without the lock (loads minus distinct keys stored in the 10 s
  after a flush: −7 to +17 per flush with the lock off, −8 to +2 with it on; the measurement's error is
  larger than that). About 13,000 keys were loaded in those 10 s. With the lock on, 0–4 requests per
  flush waited for another request's load; 0 timed out.
- **Why so few:** with Zipf keys the hot keys are reloaded in the first milliseconds, so the hit rate only
  dips from about 56% to 44–46% in the 10 s after a flush. A load is a Redis GET, one Postgres lookup
  (0.07–0.18 ms server-side in v2) and a Redis SET, and the whole request's median is under 1 ms, so two
  requests rarely miss the same key while it is being loaded (load time itself was not measured).
- **Cost in that moment:** median per-second p50 in the 10 s after a flush 0.73–0.75 ms without the lock,
  1.05–1.08 ms with it (no overlap across 6 flushes each). Every miss pays for the lock's Redis calls, and a
  flush makes more misses. Per-second p99 peaks (lock off 30–193 ms, on 93–257 ms) are dominated by
  one-second Postgres stalls that also occur without a flush.
- **Not tested yet:** a slow database (reloads taking tens of ms), where concurrent misses on one key
  become likely. That is the remaining case in which the lock could pay off.

The Consequences draft says to revisit "if Postgres shows no stampede at all without the lock (then the
lock may not be worth its cost)". Under this workload that condition is met, and the cold-cache burst did not change it; the decision is
the owner's.

Cold-cache burst with Postgres slowed by 5 ms (2026-11-29/30, `REPORT.md` "Cold-cache burst with a slow
database", runs in `benchmarks/results/cold-burst-slow-db/`, Toxiproxy latency toxic, 6 flushes per setting):

- **Lock on:** duplicate loads about 0 (bounds −37 to +57 per flush of about 13,000 loads); 11–87 requests
  per flush were served by another request's load, 0–2 timed out.
- **Lock off:** the duplicate count could not be measured (loads − keys is negative, −58 to −443 even with
  bounds), so duplicates below a few hundred per flush (1–3% of loads) are not detectable.
- **Latency:** no clear difference. Peak per-second p99 377 ms (276–1,103) off vs 262 ms (167–872) on; recovery
  9 s (5–20) vs 7 s (4–10), undefined for 1 vs 3 of 6 flushes; the slow database raises the baseline p99 to
  12–76 ms in both settings.
- With these results the owner turned the lock off by default (Decision, amendment of 2026-11-30).
