# Backlog
Ideas and features deferred from the current phase MVP cutline.
| Item | Deferred from | Notes |
|------|--------------|-------|
| Custom short aliases | Phase 1 | Nice-to-have; scope creep risk |
| User accounts / auth | Phase 1 | Out of scope for portfolio goals |
| Web UI | All phases | API-only is sufficient |
| Find the cause of the Postgres-wide stalls in bench runs | Phase 1 bench (2026-11-29) | 0.3-0.8 s pauses where the whole Hikari pool's statements finish together, recurring about every 16 or 32 s during long checkpoints; they set the p99 spread. Sample cgroup `cpu.stat` (`nr_throttled`) for Postgres and disk writeback (`/proc/meminfo` Dirty/Writeback) per second; try `checkpoint_timeout`/`vm.dirty_*` changes one at a time. (The startup burst was fixed 2026-11-29: warm-up collapse, see REPORT.md.) |
| v0 runs record `cache_lock_enabled=true` | Phase 1 bench (2026-11-29) | The compose file always passes the variable; v0's code ignores it. Label from the version, not this field. |
| Find why the host got ~40-50% slower per request | Phase 1 bench (2026-11-29) | Same commit, same load, more CPU in every container since 2026-11-24. Untested suspect: kernel 7.0.0-43 → -44 (boot into -43 and re-run v0). |
| Give k6 more headroom or move it off the host | Phase 1 bench (2026-11-29) | k6 reached its 2-CPU cap at the v2 plateau, so the v2 knee is a lower bound. |
| Re-run v4 with the lock off | Phase 1 bench (2026-11-30) | v4 used v3's setup (lock on); the lock is off by default since the ADR 0004 amendment. Same 5-min warm-up, 1900 req/s. |
| Why do keys stored exceed counted misses after a flush (lock off)? | Phase 1 bench (2026-11-30) | Slow-db cold burst: loads − keys is −58 to −443 per flush even with the bracketing sampler, so lock-off duplicates can't be measured below a few hundred. Find the uncounted stores (or count duplicates in the app). |
| Per-JVM cost at small CPU quotas | Phase 1 bench (2026-11-30) | 3 × 0.67 CPU: p99 15× and +37 points app CPU vs 1 × 2 CPU at the same load; 1 × 1 CPU knee ~1,500 vs ~4,100 at 2 CPUs. Not isolated: GC/JIT threads, CFS throttling (check `nr_throttled`), `system_cpu_count` 1 vs 2. |
| v4 cold start: small instances can't take load right after starting | Phase 1 bench (2026-11-30) | Three fresh 0.67-CPU JVMs collapse under a 2-min ramp to 1900 req/s (passes with 5 min). Relevant for Kubernetes rollouts: readiness/warm-up or slow-start on the load balancer. |
| Docker ghcr.io login looks stale | Phase 1 bench (2026-11-29) | Pulling `ghcr.io/shopify/toxiproxy` was denied with the saved credential; the bench uses Docker Hub's `shopify/toxiproxy:2.1.4`. Refresh or remove the ghcr.io entry in `~/.docker/config.json`. |
| p99 stays ~8× higher after a Redis outage | Phase 1 failure test (2026-12-01) | After Redis recovers, p50, hit ratio and DB load are normal but p99 is 22–28 ms vs ~3 ms before, as spikes of 20–90 ms every 2–3 s, for the rest of the run. Candidates: 200 Tomcat threads and 1,000 k6 VUs left alive, GC of a bigger heap. Check a GC log and thread counts. 2026-12-03: with fail-fast, refused runs (never more than ~40 busy threads) went back to ~4 ms; hang runs (200 busy) stayed at 21–30 ms. Points at the grown thread pool. |
| Re-run refused-3 of the Redis-down test | Phase 1 failure test (2026-12-01) | Failed the warm-up gate (130 dropped in the last 30 s); only 2 valid refused runs. |
| Redis-down test with "slow" mode (+latency) | Phase 1 failure test (2026-12-01) | Not run in the first round. Expected to show whether a slow (not dead) Redis also caps throughput through threads. |
| Re-run refused-3 of the fail-fast Redis-down test | Phase 1 failure test (2026-12-03) | Failed the warm-up gate again (`20261202T233500`); only 2 valid refused runs in both rounds. |
| Why Lettuce reconnected in ~4 s after a 120 s outage | Phase 1 failure test (2026-12-03) | Its default reconnect delay is exponential up to 30 s; save the app log in run-bench.sh to see the attempts. |
