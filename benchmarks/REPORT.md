# Benchmark Report

Redirect latency (`GET /{code}` → 302), median of 3 runs, 2500 redirects/s plus 25 creates/s (100:1),
Zipf(s=1) key popularity over 10M seeded links. Raw output: `benchmarks/results/<version>/<timestamp>/`.

| Version | Change | p50 | p95 | p99 | Max RPS @ p99<200ms | Notes |
|---------|--------|-----|-----|-----|----------------------|-------|
| v0-naive | baseline | 0.67 ms | 6.6 ms (6.1–9.4) | 62 ms (36–93) | ~3,500 (rough, one ramp) | 0 failed requests; app CPU-bound; p99 noisy |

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
1000/s; run `20261129T101646-saturation`; 10-second windows, because the raw k6 output is not kept and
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
