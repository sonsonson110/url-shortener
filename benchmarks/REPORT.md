# Benchmark Report

Redirect latency (`GET /{code}` → 302), median (range) of 3 runs, 2500 redirects/s plus 25 creates/s
(100:1), Zipf(s=1) key popularity over 10M seeded links, measured with the fixed warm-up of 2026-11-29
(see "Method change" below; true percentiles over the 5 measured minutes). Raw output:
`benchmarks/results/<version>/<timestamp>/`.

| Version | Change | p50 | p95 | p99 | Max RPS @ p99<200ms | Notes |
|---------|--------|-----|-----|-----|----------------------|-------|
| v0-naive | baseline | 0.63 ms | 2.5 ms (1.6–7.7) | 14 ms (11–70) | ~3,500 (rough, one ramp) | 0 failed; app CPU-bound; p99 set by Postgres stalls |
| v2-redis-cache | Redis cache-aside, TTL 60 s, no lock | 0.46 ms | 1.5 ms (1.4–1.5) | 7.3 ms (6.9–8.1) | ≥ ~4,630 (k6 also at its cap) | hit rate 56.7%; Postgres CPU 55% → 22%; best on every percentile |
| v3-stampede-protection | v2 + per-key reload lock | 0.53 ms | 3.0 ms (2.3–3.0) | 17 ms (15–17) | ~4,100 | lock contended on ≤ 9 of ~324,000 misses; app CPU +25 points over v2 |
| v4-multi-instance | v3 on 3 instances × 0.67 CPU (same 2 CPUs) | 1.02 ms* | 26 ms (13–29)* | 79 ms (79–101)* | ~2,700 | *at 1900 req/s with a 5-min warm-up (v3 at 1900: 0.48 / 1.5 / 5.4 ms); fails the standard warm-up; 0 duplicate codes in the collision test |

The lock is off by default since 2026-11-30 (owner's decision, ADR 0004); v3 and v4 ran with it on.

The earlier numbers for the same versions (old warm-up, whole run including a startup burst) are kept
in the per-version sections, marked superseded. The saturation ramps are unaffected by the method
change (their measured part starts from about 1 req/s) and are still used for the RPS column.

---

## Current comparison at 2500 req/s (fixed warm-up, 2026-11-29)

Tooling `bb15442` for every run. v0 built from a worktree at `a137157` (`APP_SRC`), v2/v3 from
`bb15442` (same app code as `8c475ac`). All 9 runs have `warmup_valid=yes` and 0 failed requests.
Runs `20261129T170655` (v2) and `20261129T171932` (v0) show `git_dirty=yes`/`tooling_dirty=yes`:
the only uncommitted change at the time was this file, `REPORT.md`, which neither the build nor the
scripts read. Each run served about 749,000 redirects.

| | v0-naive | v2-redis-cache | v3-stampede-protection |
|---|---|---|---|
| runs | `151309`, `154943`, `171932` | `152511`, `163934`, `170655` | `153746`, `161450`, `165229` |
| p50 | 0.63 / 0.64 / 0.63 ms | 0.46 / 0.46 / 0.47 ms | 0.53 / 0.51 / 0.53 ms |
| p95 | 7.74 / 2.47 / 1.62 ms | 1.36 / 1.46 / 1.48 ms | 2.96 / 2.26 / 3.01 ms |
| p99 | 69.8 / 14.3 / 11.5 ms | 6.94 / 8.05 / 7.33 ms | 17.0 / 15.4 / 16.7 ms |
| max | 835 / 380 / 427 ms | 262 / 252 / 249 ms | 278 / 298 / 300 ms |
| dropped iterations | 1,761 / 251 / 241 | 364 / 286 / 138 | 286 / 338 / 277 |
| create p99 | 181 / 25 / 20 ms | 18 / 19 / 18 ms | 21 / 22 / 17 ms |
| Postgres redirect queries | 748,501–749,820 | 324,060–324,578 | 324,168–325,442 |
| CPU avg: app / Postgres / Redis | 116–122 / 54–55 / 3–4 % | 107–110 / 22 / 17 % | 132–135 / 23–24 / 30 % |

(Run ids are `20261129T` + the time shown.)

- **The cache improves latency at every percentile** once the measurement is clean: v2's p50 is 27%
  lower than v0's and its p99 about half of v0's median, with a much smaller spread (6.9–8.1 ms vs
  11–70 ms). Under the old method this was hidden by v2's longer startup burst.
- **The lock costs latency and CPU and buys nothing here.** v3 vs v2: p95 about 2×, p99 about 2.3×,
  app CPU +25 points, Redis CPU 17% → 30%. The lock was contended on 2–9 misses per run
  (`waited_hit`; 0 `wait_timeout`), out of about 324,000. That is fewer than under the old method
  (183–203), because the overload burst, which kept many requests in flight on the same hot keys, is gone.
- With the lock on, most of the cache's gain is gone: v3's p50 is still below v0's (0.53 vs 0.63 ms),
  but its p95 (2.3–3.0 ms) and p99 (15–17 ms) sit inside v0's range (1.6–7.7 ms, 11–70 ms). v3 is
  just steadier than v0.
- v0 run `151309` (p99 69.8 ms, 1,761 dropped) is the outlier. Its slow 10 s windows (p99 300–605 ms,
  at 08:20:58–08:21:48 UTC) line up with Postgres stalls logged at 08:21:06, 08:21:22 and 08:21:38
  (10–12 statements each, up to 800 ms). v0 sends 2.3× more queries to Postgres than v2/v3, so a
  database stall reaches more of its requests.
- Hit rate 56.6–56.7% for v2 and v3 (app counters over the measured window).

---

## v0-naive — Baseline

**Hypothesis:** none beyond establishing the baseline: what the system does with no cache and no
schema tuning, so every later version has a fixed point to be compared against.

This baseline was measured on 2026-11-29 and replaces the one from 2026-11-24, which no longer
reproduces on this machine (see "Superseded baseline" below). Same code (`a137157`), same scenario,
same container limits.

**Result (superseded 2026-11-29: old warm-up, which collapsed; see "Current comparison" for the numbers in use):**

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
  every run (p99 66, 187, 87 ms), later explained by the collapsed warm-up (see "Method change"). Compare later versions on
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

## Method change (2026-11-29): the warm-up collapsed, and that caused the startup burst

**What was wrong.** The old warm-up sent the full rate (2500 req/s) to a just-started JVM for 2 minutes.
A cold JVM (interpreted code, small pools) cannot serve that, so latency rose, and because k6 is an open
model, requests kept arriving and each slow one held a k6 VU. Within seconds k6 hit its 1,000-VU cap
with about 1,000 requests queued in the app, all 200 Tomcat threads busy and the CPU at its quota. The
overload kept the app slow (a metastable state), so it never recovered within the 2 minutes. The saved
`warmup.log` files show this in every earlier run, including the 2026-11-24 baseline:

| warm-up (old method) | target | completed | median latency | dropped | k6 VUs |
|---|---|---|---|---|---|
| v0, 2026-11-24 | 3000/s | 1,582/s | 497 ms | 1,448/s | 1,085 (cap) |
| v0, 2026-11-29 | 2500/s | 1,122/s | 785 ms | 1,395/s | 1,077 (cap) |
| v2, 2026-11-29 | 2500/s | 1,462/s | 502 ms | 1,061/s | 1,060 (cap) |
| v3, 2026-11-29 | 2500/s | 1,135/s | 744 ms | 1,380/s | 1,061 (cap) |

The measured run then started in a new k6 process, from 0 to the full rate. A version with CPU
headroom (v0) settled in about 10 s; one near its limit (v3) was pushed straight back into overload and
needed about 100 s. That was the "startup burst" described below.

**Diagnosis** (v3, 2500 req/s, one run each, `benchmarks/results/diag-measurement-start/`). Valid
means the warm-up's last 30 s had p99 < 200 ms and < 0.1% dropped requests:

| run | warm-up | measured in the same k6 process? | warm-up valid | p50 | p95 | p99 | dropped | burst |
|---|---|---|---|---|---|---|---|---|
| D1 `20261129T130826` | full rate at once, 2 min (old) | no | no | 1.11 ms | 303 ms | 478 ms | 5,018 | 60 s |
| D2 `20261129T131911` | ramp 10% → 100% over 60 s, hold 60 s | no | no | 1.16 ms | 442 ms | 643 ms | 16,567 | 90 s |
| D3 `20261129T132958` | as D2 | yes | no | 1.17 ms | 431 ms | 615 ms | 14,109 | 80 s |
| D4 `20261129T134317` | ramp 1% → 100% over 120 s, hold 60 s | no | yes | 0.57 ms | 2.76 ms | 23.2 ms | 1,280 | 0 (one 20 s slow start) |
| D5 `20261129T135441` | as D4 | yes | yes | 0.54 ms | 3.28 ms | 18.5 ms | 377 | 0 |

- Starting at 10% (250 req/s) was still too much for a cold JVM: D2 and D3 collapsed like D1. The
  collapse, not the pause or the k6 restart, is the main cause.
- A gentle ramp (D4, D5) stays healthy and removes the burst. Keeping the warm-up and the measurement
  in one k6 process (D5) also removed D4's 20 s slow start at the jump to a new process.
- **Adopted (tooling `bb15442`):** ramp from 1% to the rate over 120 s, hold 60 s, measure 5 minutes,
  all in one k6 process (`WARMUP_SHAPE=ramp`, `CONTINUOUS=1`, the defaults). Requests carry a
  `phase` tag and only `phase=measure` is reported (`measure-summary.json`, true percentiles from the
  raw k6 output). The run fails (exit 3, `warmup_valid=no` in `env.txt`) if the warm-up's last 30 s
  are not healthy, so an invalid run cannot quietly become a result.
- One run per diagnosis variant: enough to tell a collapse (p99 ~500 ms) from a healthy run (~20 ms),
  not to rank D4 against D5 finely.

**Remaining tail noise: Postgres-wide stalls.** With the burst gone, p99 still varies between runs
(v0: 14–70 ms). The bench Postgres now logs checkpoints and statements over 200 ms. In the slow
seconds, up to 10 unrelated SELECTs and COMMITs (the whole Hikari pool) report 0.3–0.8 s at the same
instant, while the app's CPU and GC look normal and the Hikari queue jumps to 80–120 waiting requests.
So the stalls are whole-database pauses. In the runs examined they recur at intervals of about 16 or
32 s and come during a checkpoint whose write phase is spread over 100–150 s. Whether they come from
disk writeback (the host's `vm.dirty_expire_centisecs` is 30 s, an untested match for the interval)
or from the container's CPU quota throttling Postgres is **not identified** (next step: sample cgroup
`cpu.stat` throttling and disk writeback during a run; see BACKLOG). Two of the first nine re-runs
failed the warm-up gate narrowly (0.17% and 0.20% dropped; each had a 10-statement stall inside the
gate's 30 s window). They are kept in `benchmarks/results/` but not used, and were replaced by one
extra run each.

---

## Startup burst at the start of each measured run (old method, superseded)

Explained by the warm-up collapse above; kept as recorded. Every measured run starts with a short overload: the app jumps to its 2-CPU cap as soon as the measured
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

**Result (superseded 2026-11-29: old warm-up, which collapsed; see "Current comparison" for the numbers in use)** (2500 req/s, 3 runs: `20261129T111313`, `20261129T112337`, `20261129T113416`):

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

**Result (superseded 2026-11-29: old warm-up, which collapsed; see "Current comparison" for the numbers in use)** (2500 req/s, 3 runs: `20261129T114442`, `20261129T115509`, `20261129T120551`):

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

---

## Cold-cache burst: does the lock help when every key is missing at once?

**Hypothesis:** the owner made no prediction; the agent's, written before the runs, is in
`benchmarks/predictions/cold-burst.md` (lock off: < 100 duplicate loads in the first 10 s; lock on:
about 0 duplicates but a higher peak p99 and a recovery at least as long).

**Setup:** v2/v3 build (`3b7cce2`, clean tree), 2500 redirects/s with the fixed warm-up, Redis
`FLUSHDB` at 90, 180 and 270 s into the measurement (`FLUSH_AT="90 180 270"`), so every cached key is
gone at once. Lock off: runs `20261129T180029`, `20261129T182502`; lock on: `20261129T181254`,
`20261129T183704` (alternating). 6 flushes per setting. All warm-ups valid, 0 failed requests.
Analysis: `benchmarks/scripts/coldburst.py` (per flush; loads and Redis `DBSIZE` sampled together
once per second) and its `--series` output (per second, true percentiles from the raw k6 output).

| per flush, median (range) of 6 | lock off | lock on |
|---|---|---|
| Postgres loads in the first 10 s | 13,147 (12,714–14,291) | 13,594 (12,910–14,590) |
| distinct keys stored in the first 10 s | 13,150 (12,720–14,297) | 13,597 (12,911–14,597) |
| duplicate loads (loads − keys), first 10 s | −6 (−7 to +17) | −7 (−8 to +2) |
| duplicate loads, first 30 s | −6 (−14 to −4) | −5 (−9 to −2) |
| lock waits served by another load / timed out, first 10 s | – | 0–4 / 0 |
| hit rate: 10 s before → 10 s after → 21–30 s after | 56% → 45% → 55% | 56% → 45% → 55% |
| per-second p50: 10 s before → 10 s after | 0.50 → 0.74 ms (0.73–0.75) | 0.54 → 1.06 ms (1.05–1.08) |
| peak per-second p99 in the 30 s after | 106 ms (30–193) | 208 ms (93–257) |
| dropped requests in the 30 s after | 0 (0–127) | 0 (0–142) |

- **There is no stampede to prevent.** Duplicate loads are zero within the measurement error in both
  settings. (The small negative values are that error: loads and `DBSIZE` are read about 0.1 s apart,
  which shifts the difference by up to roughly a hundred at about 1,300 loads/s.) With the lock on,
  at most 4 requests per flush waited for another request's load.
- **The flush is a dip, not a burst.** Zipf traffic reloads the hot keys within the first moments, so
  the hit rate drops only from 56% to 45% for about 10 s and Postgres sees about 1,300 lookups/s instead
  of about 1,080. Nothing overloads; dropped requests are 0 in 8 of the 12 flushes.
- **The lock costs most exactly when it should help.** Every miss pays for `SET NX`, the re-check `GET`
  and the release script, and a flush makes more misses: p50 in the 10 s after a flush is 1.05–1.08 ms
  with the lock vs 0.73–0.75 ms without, no overlap across the 12 flushes.
- **Peak p99 and recovery time are not usable here.** The per-second series shows the peaks are single
  seconds, often several seconds after the flush (for example 7 and 16 s), of the same kind as the Postgres stalls seen without flushes
  ("Method change"). `recovery_s` (p99 back under 2× its baseline for 5 s) is undefined for 4 of 12
  flushes for the same reason. The higher median peak with the lock on is consistent with the
  prediction but is not evidence on its own.

**Prediction vs. measured** (agent's prediction, graded by the agent):

| Predicted | Measured | Verdict |
|---|---|---|
| lock off: < 100 duplicate loads in the first 10 s (< 1%) | about 0 (−7 to +17) | right |
| lock on: about 0 duplicates | about 0, 0 timeouts | right, but no better than lock off |
| lock on: higher peak p99 | median 208 vs 106 ms, but peaks are dominated by Postgres stalls | direction right, weak evidence |
| lock on: recovery at least as long | median 4 vs 8 s, undefined for 4 of 12 flushes | not supported (metric too noisy) |
| per-second p99 peak of tens of ms with the lock off | 30–193 ms | roughly right |

**Not tested:** a slow database. A duplicate needs a second request for the same key while its load is
still in flight; with loads this fast that window is tiny. With a reload taking tens of ms (a slow or
remote database), the window grows by an order of magnitude, the case the lock is designed for.

### Cold-cache burst with a slow database (Postgres + 5 ms)

**Hypothesis:** the agent's, written before the runs (`benchmarks/predictions/slow-db-cold-burst.md`):
lock off about 10–30 duplicate loads per flush; lock on about 0, with a higher p50.

**Setup:** as above, but the app reaches Postgres through Toxiproxy with 5 ms added latency
(`DB_LATENCY_MS=5`, `shopify/toxiproxy:2.1.4`), so every load takes at least 5 ms more and concurrent
misses on one key become 5 ms × 2500 req/s ≈ 12× more likely. Valid runs (`cold-burst-slow-db/20261129T…`):
lock off `211003`, `220742`; lock on `212238`, `222023`; 6 flushes each. Four other runs failed the
warm-up gate and are not used (`213441`, `214645`, `223309`, `224558`: 0.13–0.45% dropped in the
warm-up tail). `220742` and `222023` use the sampler of `2d39e3c`, which reads `DBSIZE` before and after
the counter scrape and gives bounds on the duplicate count.

| per flush, median (range) of 6 | lock off | lock on |
|---|---|---|
| loads in the first 10 s | 13,357 (11,556–14,275) | 13,444 (12,846–14,450) |
| loads − keys stored, first 10 s | −166 (−415 to −97) | −7 (−17 to −1) |
| bounds from the bracketing sampler (3 flushes each) | lo −443 to −183, hi −117 to −58 | lo −37 to −17, hi 25 to 57 |
| lock waits served by another load / timed out, 10 s | – | 11–87 / 0–2 |
| pre-flush per-second p99 (baseline) | 12–76 ms | 15–58 ms |
| peak per-second p99 in the 30 s after | 377 ms (276–1,103) | 262 ms (167–872) |
| recovery (p99 ≤ 2× baseline for 5 s) | 9 s (5–20), undefined for 1 of 6 | 7 s (4–10), undefined for 3 of 6 |
| dropped in the 30 s after | 143 (0–1,431) | 0 (0–1,149) |

- **The lock-off duplicate count can't be measured with this method.** Loads minus keys is negative for
  every lock-off flush, and stays negative even at the upper bound of the bracketing sampler (−58 to −117).
  More keys were stored than misses were counted, by about 60–440 per flush. The scrape skew explains part
  of it (the scrape took up to 210 ms); the rest is not explained (BACKLOG). So lock-off duplicates below a
  few hundred per flush (about 1–3% of loads) can't be detected here.
- **With the lock on, duplicates are about 0** (bounds −37 to +57), and 11–87 requests per flush were served
  by another request's load, more than with the fast database (0–4). That is the lock working as designed,
  but it saves at most tens to a few hundred queries out of about 13,000 per flush.
- **No clear latency benefit.** Peak p99 and recovery overlap widely; the slow database raises the baseline
  p99 to 12–76 ms in both settings, and the peaks are dominated by stalls. Recovery is undefined (never
  back under 2× baseline within 30 s) for 3 of 6 flushes with the lock on.
- **Owner's decision (2026-11-30): turn the lock off by default** (ADR 0004).

| Predicted (agent) | Measured | Verdict |
|---|---|---|
| lock off: 10–30 duplicates per flush | not measurable (method error of a few hundred) | untested |
| lock on: about 0 duplicates, waits of 10–30 | about 0 (−37 to +57), waits 11–87 | right |
| lock on: higher p50 | not compared per second here | untested |

---

## v4-multi-instance — v3's setup on 3 instances × 0.67 CPU

**Hypothesis:** the owner made no prediction; the agent's, written before the runs, is in
`benchmarks/predictions/v4-multi-instance.md` (same 2 CPUs in total spread over 3 JVMs: knee 10–25%
below v3's, about 3,100–3,700 req/s; p50 about v3's, p95/p99 higher; 0 duplicate codes).

**Setup:** the v3 build (lock on), `APP_REPLICAS=3`, `APP_CPU_QUOTA=66667` (0.67 CPU each, 2 CPUs in
total as in v0–v3), 1 GB per instance, 10 Hikari connections per instance (30 in total). k6 sends
requests round robin to the instances' container addresses (`BASE_URLS`, no load balancer). Per-instance
metrics are saved as `app-metrics-<N>.prom`.

### Saturation ramp: the knee

Ramp from 1 req/s to 6000 req/s (`make bench-saturation`), one run. "Knee" = highest 10 s window with
p99 < 200 ms; also the first window over 200 ms, because the windows above the knee are noisy.

| setup | run | highest window p99 < 200 ms | first window over 200 ms | plateau (completed req/s) |
|---|---|---|---|---|
| v3: 1 instance × 2 CPU | (v3 section) | ~4,100 | | |
| **v4: 3 instances × 0.67 CPU** | `v4-multi-instance/20261129T190205-saturation` | ~2,709 (at 130 s) | 2,610 (at 140 s) | ~3,300–3,600 |

**v4's knee is about a third below v3's** on the same total CPU. During the ramp the instances used
56–63% CPU each (quota 67%) in the 100–150 s windows, so they were close to their quotas.

### Scaling series: 1, 2 and 3 instances with 1 CPU each (not a version)

| instances × CPU | run (`scaling-1cpu-per-instance/`) | highest window p99 < 200 ms | first window over 200 ms | plateau |
|---|---|---|---|---|
| 1 × 1 | `20261129T191427-saturation` | ~1,492 | ~1,586 | ~1,900 |
| 2 × 1 | `20261129T192542-saturation` | ~2,691 | ~2,761 | ~3,700–4,000 |
| 3 × 1 | `20261129T193803-saturation` | 4,726 (at 240 s, noisy) | 3,516 | ~4,800 |

- From 1 to 2 instances the knee grows by about 1.8×. With 3 the first window over 200 ms comes at
  about 3,500, but a later window at about 4,700 was under 200 ms again, so the knee lies somewhere in
  3,500–4,700. At that point k6 itself used 105–127% CPU and the quotas add up to the host's 8
  threads (3 app + Postgres + Redis + k6 + …), so the 3-instance number is limited by the host as much
  as by the app, as predicted.
- 1 instance × 1 CPU (~1,500) vs one instance × 2 CPU (v3, ~4,100): halving the CPU cut the knee by
  more than half. The CPU quota is close to the per-JVM fixed cost (GC, JIT, Tomcat threads, metrics),
  and the JVM sees 1 CPU instead of 2 (`system_cpu_count`), which changes its thread pools. The cause is
  not isolated (see BACKLOG).

### Measured runs at 1900 req/s

1900 req/s is about 70% of v4's knee (2,700), the same margin v3 has at 2500 req/s (~61% of ~4,100);
2500 would be 93% of v4's knee. v3 was run at 1900 too, so the two are compared at the same load.

**The standard warm-up fails for v4.** All three v4 runs with the standard warm-up (ramp 1% → 1900/s
over 120 s, hold 60 s) failed the gate and are not used: `20261129T195454`, `20261129T201947`,
`20261129T204530`. In the last 30 s of the warm-up they completed only 810–1,221 of 1,900 req/s with p99
2.7–3.9 s. The collapse started early: in run `195454` the redirect p99 was 1.8 s in the first 10 s and
the drops began at 20–30 s, at about 400 req/s. The same three JVMs had passed a warm-up ramp to
1000 req/s before the saturation run. So three freshly started JVMs at 0.67 CPU each handle only a few
hundred requests per second at first; with 120 s to reach 1900/s, the load outruns their warm-up and
the system enters the same metastable overload as the old full-rate warm-up ("Method change"). In
run `195454` the per-10 s p50 fell back under 5 ms only after about 310 s (well into the measured
window), and p99 was still about 2 s at 390 s.

**This is recorded as a v4 result in its own right (owner's decision, 2026-11-30): three freshly
started 0.67-CPU instances cannot take 1900 req/s within 2 minutes of starting.** In production terms,
a newly deployed or restarted small instance needs a slow traffic ramp (or warm-up requests) before it
gets its full share.

**With a 5-minute warm-up ramp** (`WARMUP_RAMP=300s`, hold 60 s, everything else unchanged), all three
v4 runs passed the gate. These are the v4 numbers at 1900 req/s; note that v3's warm-up was the standard
2-minute ramp. One v3 run with the 5-minute ramp, as a check (`20261129T234634`), narrowly failed the gate
(0.21% dropped in the warm-up tail, p99 13 ms) and is not used.

| at 1900 req/s | v3: 1 × 2 CPU (standard warm-up) | v4: 3 × 0.67 CPU (5-min warm-up) |
|---|---|---|
| runs (`20261129T…`) | `200723`, `203308`, `205805` | `225842`, `231444`, `233028` |
| p50 | 0.47 / 0.48 / 0.48 ms | 0.99 / 1.02 / 1.04 ms |
| p95 | 1.45 / 1.62 / 1.49 ms | 13.2 / 26.2 / 28.8 ms |
| p99 | 5.16 / 8.99 / 5.41 ms | 78.8 / 78.6 / 101 ms |
| dropped iterations | 152 / 280 / 119 | 296 / 596 / 589 |
| hit rate | 0.549–0.550 | 0.549 |
| Postgres redirect queries | 256,356–257,037 | 256,459–256,832 |
| CPU avg: app (total) / Postgres / Redis | 101–103 / 19 / 24 % | 139–140 / 20–22 / 25 % |

- **On the same 2 CPUs, three instances are clearly worse than one:** p50 about 2×, p95 about 17×,
  p99 about 15× v3's, and about 37 points more app CPU for the same work (same hit rate and the same
  Postgres queries). Per-JVM overhead and the 0.67-CPU quota (bursts throttled until the next 100 ms
  period) are the likely causes; neither is isolated here.
- Correctness is unaffected: the collision test (ADR 0002) found 0 duplicate codes in 13,514 creates
  across the three instances.
- v4 runs v3's cache setup (lock on). The lock is off by default since 2026-11-30, so a lock-off v4 run
  is still to do (BACKLOG).

### Prediction vs. measured

| Predicted | Measured | Verdict |
|---|---|---|
| knee 10–25% below v3's, ~3,100–3,700 req/s | ~2,700 (about 34% below) | wrong: the penalty is larger |
| p50 at the measured rate about v3's | 1.02 vs 0.48 ms at 1900 req/s | wrong: about 2× |
| p95/p99 higher than v3's | p95 26 vs 1.5 ms, p99 79 vs 5.4 ms | right, but far larger than expected |
| 0 duplicate codes (collision test) | 0 of 13,514 | right |
| scaling: 1 instance ~2,000 | ~1,500 | wrong: too optimistic |
| scaling: 2 instances ~3,500–4,000 | ~2,700 | wrong: too optimistic |
| scaling: 3 instances limited by k6/the host | first window over 200 ms ~3,500, noisy up to ~4,700, k6 at 105–127% CPU | roughly right |
| (not predicted) | the standard warm-up collapses three cold 0.67-CPU JVMs | — |

### Caveats

- One laptop (8 threads): app instances, Postgres, Redis and k6 share the CPU, so the CPU quotas are
  upper limits, not reserved capacity.
- Client-side round robin, not a load balancer: no health checks, no least-connections, no extra
  hop. A real balancer (the Kubernetes Service in week 11) adds a hop and may spread load differently.
- One saturation ramp per setup; the knees are rough (±10 s window).
- k6 used about 1 CPU at the highest rates; above ~4,500 req/s it is part of the limit.

## Redis down under load: fail-open is an outage (2026-11-30)

**Question:** `RedirectCache` fails open (a Redis error falls back to Postgres). Under 2500 req/s, what
happens to redirects while Redis is unreachable, and how fast does the app recover when Redis returns?
Prediction (owner's, written first): `benchmarks/predictions/redis-down.md`.

**Setup:** v2 setup (lock off, the default), 1 instance, 2 CPUs, 2500 req/s, the app reaches Redis through
Toxiproxy (`REDIS_FAULT=refused|hang`, fault from 60 s to 180 s of the measurement, `KEEP_RAW=1`). `refused`
disables the proxy (connections closed and refused); `hang` adds a timeout toxic with timeout 0 (data
stops, nothing answers). Lettuce timeout 2000 ms (`spring.data.redis.timeout`), Tomcat 200 threads,
k6 `maxVUs` 1000 for redirects. Analysis: `benchmarks/scripts/redisfault.py` (true percentiles from the raw
k6 output per window). Commit `07623e2`, all runs `git_dirty=no`.

Runs: refused `20261130T230354`, `20261130T233654`; hang `20261130T232546`, `20261130T234837`,
`20261201T001132`. The third refused run (`20261201T000002`) failed the warm-up gate (`warmup_valid=no`,
130 dropped in the last 30 s) and is **not used**. The third hang run's before-window is disturbed (p99
11 ms, a moment with 200 busy threads); its fault and recovery numbers match the other two.

**Results (redirects):**

| window | mode | served req/s | dropped | p50 | p99 | cache errors |
|---|---|---|---|---|---|---|
| before (60 s) | both | 2,492–2,500 | 0–494 | 0.39–0.43 ms | 2.9–3.6 ms (11.1 in hang-3) | 0 |
| during (120 s) | refused | 102–118 | ~287,000 (≈ 96% of arrivals) | 10.0 s | 10.2–10.3 s | 12,181 |
| during (120 s) | hang | 104–113 | ~287,000 (≈ 96%) | 10.0 s | 10.2–11.7 s | 11,783–11,921 |
| after, first 30 s | refused | 2,198–2,219 | 9,425–10,067 | 0.59 ms | 7.5 s | 0 |
| after, first 30 s | hang | 2,458–2,529 | 137–2,254 | 0.59–0.61 ms | 3.8–4.3 s | 0–60 |
| after, rest (~120 s) | both | 2,477–2,487 | 0 | 0.54–0.55 ms | 21.8–27.6 ms | 0 |

| recovery after Redis is back | refused | hang |
|---|---|---|
| first cache hit (±1 s, app samples) | 5 s, 5 s | 1 s, 1 s, 1 s |
| full rate at baseline p50 for 5 s | 5 s, 6 s | 3 s, 3 s, 3 s |

**What happened** (per-second series, `redisfault.py --series`):

- Within 1 s of the fault, all 200 Tomcat threads are busy, and requests complete in bursts of about 200
  every 2 s: each request holds its thread for the full 2 s Lettuce timeout, then falls back to Postgres
  (Postgres is not the limit: up to 23–128 requests wait for a Hikari connection when about 200 fallbacks
  arrive at once, and that clears within the burst). 200 threads / 2 s = **100 req/s**, the measured
  102–118 req/s.
- **Refused behaves like hang.** Lettuce does not fail fast on a refused connection: while it reconnects
  it queues commands (its default disconnected behaviour), and each one ends at the 2 s timeout. The
  error count per second is the same in both modes.
- The **10 s** latency is the measuring tool's ceiling, not the app's: k6 has 1,000 VUs for redirects, and
  1,000 in flight at 100 req/s is 10 s each (Little's law). The rest of the arrivals (about 96%) are
  dropped by k6. Without that cap the queue (and latency) would keep growing for the whole fault.
  `failed=0` because the requests that got through still returned 302.
- Recovery: hang is back within about 3 s (the TCP connection survives; the first command after the
  toxic is removed succeeds). Refused takes 5–6 s: Lettuce reconnects with backoff, so the cache comes back
  later and the queued backlog drains first.
- **After recovery the p99 stays about 8× higher** (22–28 ms vs about 3 ms) for the rest of the run, as
  regular spikes of 20–90 ms in roughly every second or third second; p50, hit ratio and Postgres load are
  back to normal. Not explained yet (candidates: 200 Tomcat threads and 1,000 k6 VUs now alive instead of
  about 20, GC of the larger heap). Parked in the backlog.

**Conclusion:** fail-open keeps correctness (every served redirect returned 302, no errors) but not
availability: with a 2 s client timeout and no circuit breaker, losing Redis cuts redirect throughput to
about 4% of the load, and the app is effectively down. It is far worse than v0, which never calls Redis.
Postgres alone would carry the load (v0: p99 14 ms at 2500 req/s); the time is spent waiting on Redis,
not on the database. The design question (shorter timeout, fail fast when disconnected, circuit breaker,
or fail closed) is drafted as `docs/adr/0005-redis-failure-behaviour.md`, decision pending.

## Redis down under load, with fail-fast (ADR 0005, 2026-12-02)

**Change:** Redis command timeout 50 ms (was 2 s) and Lettuce rejects commands while disconnected
(`ShortenerConfig`), commit `ff88325`. Same experiment as above (2500 req/s, Redis cut from 60 s to 180 s
of the measurement). Owner's prediction: `benchmarks/predictions/redis-fail-fast.md`.

Runs (`benchmarks/results/redis-fault-failfast/`, all `git_dirty=no`): refused `20261202T224356`,
`20261202T231008`; hang `20261202T225734`, `20261202T232241`, `20261202T234736`. The third refused run
(`20261202T233500`) failed the warm-up gate and is **not used**. A kind cluster of the owner's (`ckad`,
3 nodes, about 10% of one CPU) was running on the host during these runs.

| window | mode | served req/s | dropped | p50 | p99 | cache errors |
|---|---|---|---|---|---|---|
| before (60 s) | both | 2,498–2,499 | 59–94 | 0.43–0.60 ms | 3.7–9.1 ms | 0–1 |
| during (120 s) | refused | **2,499** | 100–148 | 0.44 ms | **5.5–6.7 ms** | 297,700–297,800 |
| during (120 s) | hang | 1,530–1,536 | 115,000–115,700 (≈ 39%) | 51–90 ms | **3.5–3.7 s** | 182,000–184,000 |
| after, first 30 s | refused | 2,500 | 0 | 0.55–0.58 ms | 5.3–20.5 ms | 11,900–12,000 |
| after, first 30 s | hang | 827–1,129 | 42,000–51,000 | 1.1–2.4 ms | 14.9–18.1 s | 2,200–3,000 |
| after, rest (~120 s) | refused | 2,490–2,496 | 0–3 | 0.45 ms | 4.1–4.2 ms | 0 |
| after, rest (~120 s) | hang | 2,476–2,498 | 0 | 0.58–0.65 ms | 20.7–29.7 ms | 0 |

| recovery after Redis is back | refused | hang |
|---|---|---|
| first cache hit (±1 s) | 4 s, 4 s | 13 s, 21 s, 21 s |
| full rate at baseline p50 for 5 s | 0 s, 6 s | 25 s, 26 s, 30 s |

**Refused: fixed.** The app served the full 2,500 req/s from Postgres for the whole outage, p99 5.5–6.7 ms
(v0, which never calls Redis: 14 ms on 2026-11-29). Busy Tomcat threads stayed at 9 or fewer. After Redis
came back, errors continued for about 4 s (Lettuce reconnecting), then the cache was used again; no
backlog, no drop.

**Hang: better at first, then a slow collapse** (per-second series, `redisfault.py --series`, run
`20261202T232241`):

- First seconds of the hang: the full 2,500 req/s, each request at about 51 ms (the 50 ms timeout, then
  Postgres), about 130 busy threads (2,500/s × 0.05 s = 125, Little's law). This part works as designed.
- It does not last. 60 s into the hang: about 1,600 req/s at p50 600 ms, 200 busy threads. 118 s in:
  about 130 req/s at p50 5 s.
- After the toxic is removed it gets **worse for about 20 s** (down to about 20–60 req/s, p50 up to 19 s),
  then recovers within 2–3 s.
- Reading (not verified in the client's code): every request still sends its GET down the one shared
  Redis connection, which stays open during a hang, so unanswered commands pile up on it (about 2,500 a
  second, roughly 180,000 by the end). Handling a growing pile slows the client, and when the connection
  starts moving again the whole pile has to be answered before new commands are. A refused connection has
  no pile: commands are rejected before they are sent.
- The 2 s timeout run had the same pile, but about 20 times smaller (100 requests a second got through),
  which is why its recovery after a hang took 1 s.

**Healthy Redis vs the 50 ms timeout:** over the two refused runs (about 1.07 million GET and SET each,
from `lettuce_command_completion` buckets), no command took more than 50 ms; 0–19 took more than 25 ms.
In the before and after windows of all five runs there was 1 cache error in total (about 2.2 million
requests). The timeout is not producing false errors at this load.

**The p99 after the outage:** in the refused runs p99 went back to about 4 ms; in the hang runs it stayed
at 21–30 ms, as in all runs of the first round. The runs where p99 stays high are exactly the ones where
all 200 Tomcat threads were busy. This supports, but doesn't prove, the hypothesis in the backlog that a pool
grown to 200 threads causes it.

**Conclusion:** fail-fast fixes a Redis that is gone (refused). It does not fix a Redis that stops
answering while the connection stays open (hang): each request is bounded to 50 ms, but the commands
keep going into the connection and the backlog brings the app down within a minute or two. Bounding
that backlog is a follow-up decision for the owner (see ADR 0005, "Re-run result").
