# Benchmark Report

Redirect latency (`GET /{code}` → 302), median of 3 runs, 2500 redirects/s plus 25 creates/s (100:1),
Zipf(s=1) key popularity over 10M seeded links. Raw output: `benchmarks/results/<version>/<timestamp>/`.

| Version | Change | p50 | p95 | p99 | Max RPS @ p99<200ms | Notes |
|---------|--------|-----|-----|-----|----------------------|-------|
| v0-naive | baseline | 0.67 ms | 6.6 ms (6.1–9.4) | 62 ms (36–93) | ~3,500 (rough, one ramp) | 0 failed requests; app CPU-bound; p99 noisy |
| v2-redis-cache | Redis cache-aside, TTL 60 s, no lock | 0.73 ms | 65 ms (4.3–111) | 235 ms (47–344) | ≥ ~4,630 (k6 also at its cap) | hit rate 57–58%; Postgres CPU 55% → 21%; whole-run tail hurt by the startup burst |
| v3-stampede-protection | v2 + per-key reload lock | 1.24 ms | 488 ms (474–489) | 705 ms (687–715) | ~4,100 | lock almost never contended; app CPU +30 points; 100 s startup burst |

The p95/p99 columns are whole-run values and include a startup burst at the beginning of every measured
run, which hurts v2 and v3 much more than v0 (see "Startup burst" below). Steady-state comparisons are in
the per-version sections.

---

## v0-naive — Baseline

**Hypothesis:** none beyond establishing the baseline: what the system does with no cache and no
schema tuning, so every later version has a fixed point to be compared against.

This baseline was measured on 2026-11-29 and replaces the one from 2026-11-24, which no longer
reproduces on this machine (see "Superseded baseline" below). Same code (`a137157`), same scenario,
same container limits.

**Result:**

Measured at 2500 redirects/s (about 67-70% of the saturation point, see below), 5 minutes after a
2-minute warm-up at the same rate, 3 runs on the same commit (`a137157`, clean tree).

| Run | p50 | p95 | p99 | max | dropped iterations | failed |
|---|---|---|---|---|---|---|
| 1 (`20261129T102702`) | 0.67 ms | 6.11 ms | 35.9 ms | 332 ms | 691 | 0 |
| 2 (`20261129T103725`) | 0.67 ms | 6.63 ms | 62.2 ms | 485 ms | 594 | 0 |
| 3 (`20261129T104814`) | 0.67 ms | 9.38 ms | 93.3 ms | 1,428 ms | 2,377 | 0 |
| **Median (range)** | **0.67 (0.67–0.67)** | **6.63 (6.11–9.38)** | **62.2 (35.9–93.3)** | 485 (332–1,428) | 691 (594–2,377) | 0 |

- Each run served about 749,000 redirects (0 failed). Dropped iterations were 0.08–0.31% of the offered load.
- Creates: p99 66–70 ms in runs 1–2, 265 ms in run 3.
- CPU (average over the 5 minutes, limit 200% each): app 119–124%, Postgres 54–55%, k6 107–108%.
- Postgres: the redirect query averaged 0.052–0.075 ms per call.
- **The median is steady, the tail is not.** p50 is identical in all three runs, but p99 varies by a
  factor of about 2.6 between runs. It is set by short stalls: 10-second windows with a p99 above
  100 ms (run 1: 2 of 31, run 2: 3, run 3: 5). The first 10 seconds of the measurement are slow in
  every run (p99 66, 187, 87 ms). Cause not identified (JVM GC, CPU contention on a shared laptop
  and the gap between warm-up and measurement are untested candidates). Compare later versions on
  p50/p95 with confidence; treat a p99 difference as real only if it falls outside this range.

**Saturation point** (one ramp, 1 → 6000 redirects/s over 5 minutes, after a 2-minute warm-up at
1000/s; run `20261129T101646-saturation`; 10-second windows, because the raw k6 output was not kept (`KEEP_RAW=1` keeps it) and
the saved series has no coarser step):

| Ramp second | Achieved req/s | p50 | p95 | p99 | dropped |
|---|---|---|---|---|---|
| 150–160 | 3,089 | 0.65 ms | 1.6 ms | 5.7 ms | 0 |
| 160–170 | 3,289 | 0.70 ms | 2.5 ms | 5.9 ms | 0 |
| 170–180 | 3,483 | 0.71 ms | 7.8 ms | 24 ms | 60 |
| 180–190 | 3,512 | 2.0 ms | 181 ms | 271 ms | 1,427 |
| 190–200 | 3,791 | 95 ms | 250 ms | 334 ms | 705 |
| 200–300 | 3,190–3,820 | 207–292 ms | 393–490 ms | 484–600 ms | 3,458–24,980 per window |

Throughput plateaus at about 3,750 req/s; p99 starts rising at about 3,480 req/s and passes 200 ms
at about 3,500. From the knee onward the app sits at its 2-CPU cap (about 200%) while Postgres is at
about 90–97% of 200% and k6 at 140–163%, so the load generator is not the limit. The ~3,500 in the
table is the highest 10-second window with a p99 under 200 ms; it comes from a single ramp.

A short pass through a rate during the ramp looks better than holding it: in the ramp, 3,000 req/s
had a p99 of about 6 ms, but two 5-minute runs at 3000 req/s on the same day had a p99 of 145 ms and
213 ms (`20261129T094200`, `20261129T100348`). 3000 is about 80% of the plateau, too close to the
knee to hold, which is why the measurement rate is 2500.

**Next bottleneck:** the application's CPU (2 CPUs), not the database. The Postgres lookup is about
0.05–0.08 ms and the database is at about a quarter of its CPU limit at 2500 req/s. Whether the Hikari
pool (10 connections) is also a limit is not established (its acquire-time metric was found
inconsistent with request latencies in the earlier baseline and is not used as evidence). A cache
removes the database lookup, but a hit still costs the app the HTTP handling, so the expected gain is
smaller than the database share suggests. To be measured in v2, not assumed.

### Superseded baseline (2026-11-24)

The first baseline (runs `20261124T*`, kernel 7.0.0-43) measured p50 0.45 ms, p95 1.00 ms, p99 5.40 ms
(3.64–6.08) at 3000 req/s and a plateau of about 4,450 req/s. On 2026-11-29 the same commit no longer
reproduced it:

| v0 at 3000 req/s (redirects) | 2026-11-24 | 2026-11-29, kind cluster running | 2026-11-29, kind cluster stopped |
|---|---|---|---|
| p50 / p95 / p99 | 0.45 / 1.00 / 5.4 ms | 0.70 / 26.5 / 145 ms | 0.66 / 68.6 / 213 ms |
| 10 s windows with p99 > 100 ms | 0 of 31 | 8 of 31 | 11 of 31 |
| CPU avg: app / Postgres / k6 | 100 / 47 / 89% | 151 / 68 / 133% | 141 / 65 / 126% |

Every container, including the unchanged k6 load generator, used about 40–50% more CPU for the same
load, so the change is in the host, not the code. Ruled out: battery power (on AC), power profile
(performance), turbo off or a frequency cap (turbo on, 4.9 GHz max), thermal throttling (67 °C, no
throttle events), and a local kind Kubernetes cluster (stopping it did not help). The one recorded
difference is the kernel, 7.0.0-43 → 7.0.0-44; it was not tested (that needs a reboot into -43), so the
cause is **not identified**. The old baseline's raw results stay in `benchmarks/results/v0-naive/` but
are not used for comparison.

### Query plan analysis (redirect lookup)

Hand-run on 2026-11-24, before the host change above. The plan and the pages touched do not depend on
the host; the timings do, so read them only as ratios.

`EXPLAIN (ANALYZE, BUFFERS)` of the app's redirect query
(`select … from links where short_code = ?`) on a freshly seeded 10M-row bench database. Raw output:
`benchmarks/results/v0-naive/explain-analyze.txt` (one hand-run session, not part of `make bench`).

| Case | Plan | Pages touched | Execution time |
|---|---|---|---|
| Existing code (`w7eN`) | Index Scan on `uq_links_short_code` | 4 (hit) | 0.060 ms (second run 0.066 ms) |
| Missing code (404 path) | Index Scan on `uq_links_short_code` | 3 (hit) | 0.056 ms |
| Existing code, index/bitmap scans disabled | Parallel Seq Scan (2 workers + leader) | 113,531 (39,475 hit + 74,056 read) | 532 ms |

- `short_code` is already covered by a unique B-tree index (`uq_links_short_code`, 363 MB; heap 887 MB,
  primary key index 214 MB), so there is no missing index to add. The planner picks it on its own: the seed
  ends with `VACUUM ANALYZE`, and `pg_stats` reports `n_distinct = -1` (all unique) for the column.
- An indexed lookup reads 4 pages: 3 B-tree levels plus 1 table page (a miss reads only the 3 index
  pages). Without the index, Postgres reads every page of the table (113,531 × 8 KB ≈ 887 MB) and
  discards 3.33M rows per worker.
- The sequential scan was forced with `SET enable_indexscan/bitmapscan/indexonlyscan = off` in one session
  to show the cost of a missing index; it is not something the application does. Timings vary run to run
  (an earlier hand run gave 0.088 ms and 470 ms), so read the ratio (about four orders of magnitude), not the digits.
- Planning time (about 0.45–0.5 ms) is larger than execution time here. `pg_stat_statements` reports
  execution only, which is why the baseline shows about 0.05 ms per query. Whether the app re-plans the
  statement on every call or reuses a prepared plan was not checked.
- Conclusion: the database lookup is not the cost in v0. A separate "add an index" version would change
  nothing, and the next candidate optimization is the cache (v2).

### Method and environment

- Host: Intel i7-10510U (4 cores / 8 threads), 23 GB RAM, Linux 7.0.0-44, Docker 29.9.2, Compose v2.3.3.
  No other containers running (the local kind cluster was stopped).
- Containers: Postgres 16.16 (2 CPU, 2 GB, `shared_buffers=512MB`, `shm_size=1g`), app (2 CPU, 1 GB,
  Hikari pool 10, `-XX:MaxRAMPercentage=50`), k6 0.54.0 (2 CPU, 2 GB), all on one machine.
- Data: 10M rows (`links` is 1,465 MB), deterministic seed (`benchmarks/scripts/seed.sql`).
- Load: k6 open model (`constant-arrival-rate`), Zipf(s=1) keys scattered over ids, 100:1 redirects to creates.
- Run with `make bench VERSION=v0-naive RATE=2500` (baseline) and `make bench-saturation VERSION=v0-naive RATE=6000`.

### Caveats

- **The host changed between baselines** and the cause is not identified (see "Superseded baseline").
  Every later version must be measured on the same host state as this baseline; re-check v0 first if
  the kernel or anything else on the host changes.
- **p99 is noisy** (35.9–93.3 ms across three runs at the same rate). Three runs are the protocol
  minimum; with this spread, a p99 comparison is weak unless the difference is large.
- **An earlier set of runs was discarded.** Compose v2.3.3 silently ignored the `cpus:` key, so the
  first saturation runs had no CPU limits (their knee was about 5,400 req/s). CPU is now set with
  `cpu_quota`, and enforcement was verified with a CPU burn (about 199% for a 2-CPU limit).
- The saturation point comes from one ramp; the baseline from three runs. A single ramp is enough to
  choose a rate, but the "Max RPS" figure should not be read as more precise than about one window.
- Everything runs on one laptop, so the load generator, app and database compete for 8 threads.
- `benchmarks/results/v0-naive/profile.md` (JFR CPU profile) was taken on 2026-11-24, before the host
  change; its proportions are likely still useful, but it was not repeated.
- The `v0-naive` git tag's message still carries the 2026-11-24 numbers. Tags are never moved once a
  result references them, so this report, not the tag, holds the current v0 baseline.

---

## Startup burst at the start of each measured run (applies to all versions)

Every measured run starts with a short overload: the app jumps to its 2-CPU cap as soon as the measured
k6 run begins, requests queue, and latency stays high until the backlog drains. How long it lasts depends
on how much CPU headroom the version has at 2500 req/s:

| Version | First 10 s window back under 2 ms p50 | Dropped iterations in the first 100 s / in 100–300 s (per run) |
|---|---|---|
| v0-naive | 0–10 s | 398–539 / 55–1,942 |
| v2-redis-cache | 10–40 s | 535–2,464 / 0–678 |
| v3-stampede-protection | about 100 s | 24,006–27,259 / 0 |

The saturation ramp starts from about 1 req/s and never shows this, which is why the ramp at 2,500 req/s
looks better than a held run at 2,500. The cause is **not identified**. Untested candidates: the pause
between warm-up and measurement (Tomcat idle threads reaped, k6 opening fresh connections) and k6
starting the full arrival rate at once. The whole-run numbers in the summary table follow the protocol
and include the burst; the steady-state tables below use 100–300 s for every run (cut-off chosen once,
applied to all versions). Because the raw k6 output was not kept for these runs (`KEEP_RAW=1` would keep it), the steady-state figures are the
**median of the 10-second-window percentiles**, not true percentiles: use them to compare versions,
not as headline numbers.

---

## v2-redis-cache — Redis cache-aside (no lock)

**Hypothesis:** the owner's prediction, written before implementation against the 2026-11-24 baseline,
is in `benchmarks/predictions/v2-redis-cache.md` (p99 a steady 3 ms, hit rate about 40%, Postgres CPU
25–30%, app CPU still at the cap, knee about 5000 req/s).

Change from v0: Redis cache-aside on the redirect lookup, TTL 60 s (capped at the link's expiry),
`CACHE_LOCK_ENABLED=false` (no stampede protection). Redis 7: 1 CPU, 512 MB, `maxmemory 256mb`,
`allkeys-lru`, no persistence. Code: `8c475ac` (clean tree), same build as v3.

**Result** (2500 req/s, 3 runs: `20261129T111313`, `20261129T112337`, `20261129T113416`):

| | v0 (median) | v2 runs 1 / 2 / 3 | v2 median |
|---|---|---|---|
| whole run p50 | 0.67 ms | 0.73 / 0.74 / 0.57 ms | 0.73 ms |
| whole run p95 | 6.6 ms | 64.9 / 110.7 / 4.3 ms | 64.9 ms |
| whole run p99 | 62 ms | 234.6 / 344.1 / 46.7 ms | 234.6 ms |
| dropped iterations | 691 | 2,424 / 2,464 / 662 | 2,424 |
| steady state (100–300 s) p50 / p95 / p99 | 0.66 / 1.9 / 7.3 ms | 0.70/8.1/21.6, 0.64/6.9/18.5, 0.52/1.3/5.5 ms | 0.64 / 6.9 / 18.5 ms |
| CPU, steady state: app / Postgres / Redis | 120–126 / 54–57 / – % | 111–113 / 21–22 / 16–17 % | |

- 0 failed requests. Creates: p99 51–259 ms.
- **Hit rate 57.1–58.2%** (app counters `links.cache{result}` over the measured window; Redis
  `keyspace_hits/misses` agree exactly). Redis used about 9 MB, 0 evictions.
- Postgres received exactly one redirect query per cache miss (312,806–320,752 per run, about 42% of
  v0's), at 0.069–0.179 ms mean per call (v0: 0.052–0.075 ms).
- The database load fell by more than half, but the app's CPU only fell by about 10 points: a hit still
  costs a Redis round trip, and a miss now costs a Redis GET, the Postgres query and a Redis SET.
- Latency at 2500 req/s did **not** improve. Steady-state p95/p99 are higher than v0 in two of three
  runs (run 3 matches v0), and the whole-run tail is worse because v2's startup burst lasts longer.

**Saturation point** (one ramp, 1 → 6000 req/s, run `20261129T110316-saturation`, 10-second windows):

| Ramp second | Achieved req/s | p50 | p95 | p99 | dropped |
|---|---|---|---|---|---|
| 160–170 | 3,293 | 0.52 ms | 1.5 ms | 5.3 ms | 0 |
| 200–210 | 4,104 | 0.78 ms | 10.6 ms | 22.5 ms | 0 |
| 220–230 | 4,463 | 1.37 ms | 73 ms | 102 ms | 305 |
| 230–240 | 4,632 | 1.75 ms | 43 ms | 91 ms | 226 |
| 240–250 | 4,611 | 70 ms | 200 ms | 250 ms | 2,433 |
| 250–300 | 5,038–5,288 | 64–166 ms | 138–285 ms | 218–363 ms | 2–8,407 per window |

Throughput reaches about 5,100 req/s (v0: about 3,750); p99 stays under 200 ms up to about 4,630 req/s
(v0: about 3,500), **+33%**. But at the plateau both the app (about 204%) and **k6 (191–197%)** are at
their 2-CPU caps, so this knee is a lower bound: the load generator may be part of the limit.

**Prediction vs. measured** (the prediction was made against the old baseline; verdicts graded by the agent at the owner's request):

| Predicted | Measured | Verdict |
|---|---|---|
| hit rate about 40% | 57–58% | wrong (too low; a 40% hit rate matches a TTL of a few seconds, not 60 s) |
| Postgres CPU 25–30% | 21–22% | close (follows from the hit rate) |
| app CPU stays at the cap (95–100% at 3000 req/s on the old host) | app is still the bottleneck; 111–113% at 2500 req/s, about 10 points below v0 | right in direction |
| knee about 5000 req/s | plateau about 5,100, p99 < 200 ms up to about 4,630 (k6 also capped) | close |
| p99 a steady 3 ms | steady-state p99 5.5–21.6 ms; whole-run p99 47–344 ms | wrong (a hit still costs a Redis round trip, and the run-start burst dominates the tail) |

**Next bottleneck:** still the app's CPU. The cache removes most database work but not the per-request
cost in the app (HTTP handling, metrics, a Redis round trip on every request). For the knee, the load
generator is now close to its own cap, so a higher-throughput version needs k6 checked first.

---

## v3-stampede-protection — v2 plus a per-key reload lock (ADR 0004)

**Hypothesis:** none recorded before the run (owner to add). The expected benefit of the lock is fewer
duplicate Postgres loads when many requests miss the same key at once; its cost is extra Redis calls
on every miss (`SET NX` for the lock, a re-check `GET`, a Lua release).

Change from v2: `CACHE_LOCK_ENABLED=true` (lock TTL 2 s, waiters poll every 10 ms for at most 200 ms).
Same build (`8c475ac`, clean tree).

**Result** (2500 req/s, 3 runs: `20261129T114442`, `20261129T115509`, `20261129T120551`):

| | v2 median | v3 runs 1 / 2 / 3 | v3 median |
|---|---|---|---|
| whole run p50 | 0.73 ms | 1.24 / 1.23 / 1.26 ms | 1.24 ms |
| whole run p95 | 64.9 ms | 489.0 / 488.2 / 474.4 ms | 488.2 ms |
| whole run p99 | 234.6 ms | 715.2 / 687.3 / 705.0 ms | 705.0 ms |
| dropped iterations | 2,424 | 27,266 / 26,168 / 24,012 | 26,168 |
| steady state (100–300 s) p50 / p95 / p99 | 0.64 / 6.9 / 18.5 ms | 0.95/11.7/43.1, 0.92/10.6/32.5, 0.94/11.5/32.2 ms | 0.94 / 11.5 / 32.5 ms |
| CPU, steady state: app / Postgres / Redis | 111–113 / 21–22 / 16–17 % | 140–144 / 22–23 / 28 % | |

- 0 failed requests. Creates: p99 497–514 ms.
- Hit rate 56.1% in all three runs; Postgres 317,229–318,580 redirect queries per run, at 0.076–0.099 ms.
- **The lock was almost never contended.** Per run, of about 318,000 misses: 317,210–318,572 took the
  lock uncontended (`won`), 183–203 waited and were served by another request's load (`waited_hit`),
  8–19 gave up after 200 ms (`wait_timeout`), 5–11 found the value on the re-check (`recheck_hit`).
  So the lock prevented fewer than 0.1% of misses from becoming a duplicate Postgres query.
- Because the waits are this rare in v3, concurrent misses on the same key must be equally rare in v2
  (same workload): v2's "stampede" is a few hundred duplicate queries per 5 minutes out of about
  316,000. This is an inference from the v3 counters, not a separate measurement.
- Every miss still pays for the lock's Redis calls: app CPU +30 points over v2, Redis CPU 16% → 28%,
  steady-state p95/p99 about 1.7× v2's, and almost no headroom left at 2500 req/s, which is why the
  startup burst lasts about 100 s and drops about 25,000 requests.

**Saturation point** (one ramp, 1 → 6000 req/s, run `20261129T121603-saturation`, 10-second windows):

| Ramp second | Achieved req/s | p50 | p95 | p99 | dropped |
|---|---|---|---|---|---|
| 160–170 | 3,290 | 0.63 ms | 2.7 ms | 7.4 ms | 0 |
| 170–180 | 3,476 | 1.21 ms | 26 ms | 59 ms | 141 |
| 180–190 | 3,633 | 1.30 ms | 84 ms | 154 ms | 577 |
| 200–210 | 4,098 | 5.0 ms | 52 ms | 95 ms | 27 |
| 210–220 | 4,014 | 112 ms | 254 ms | 357 ms | 2,279 |
| 220–300 | 4,029–4,650 | 91–213 ms | 190–352 ms | 243–426 ms | 42–14,090 per window |

The app reaches its 2-CPU cap at about 3,600 req/s (k6 at about 170%), so here the app is the limit.
p99 stays under 200 ms up to about 4,100 req/s, below v2's about 4,630 and above v0's about 3,500.

**Next bottleneck:** the app's CPU, made worse by the lock's Redis calls. Under steady Zipf traffic with
a 60 s TTL the lock costs far more than it saves; its value would only show in a cold-cache or hot-key
expiry burst, which this scenario does not produce. That needs its own experiment (for example, flush
Redis under load and compare duplicate Postgres loads and p99 with the lock on and off) before ADR 0004
can claim a benefit.
