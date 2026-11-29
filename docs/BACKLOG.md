# Backlog

Ideas and features deferred from the current phase MVP cutline.

| Item | Deferred from | Notes |
|------|--------------|-------|
| Custom short aliases | Phase 1 | Nice-to-have; scope creep risk |
| User accounts / auth | Phase 1 | Out of scope for portfolio goals |
| Web UI | All phases | API-only is sufficient |
| Find the cause of the Postgres-wide stalls in bench runs | Phase 1 bench (2026-11-29) | 0.3-0.8 s pauses where the whole Hikari pool's statements finish together, recurring about every 16 or 32 s during long checkpoints; they set the p99 spread. Sample cgroup `cpu.stat` (`nr_throttled`) for Postgres and disk writeback (`/proc/meminfo` Dirty/Writeback) per second; try `checkpoint_timeout`/`vm.dirty_*` changes one at a time. (The startup burst was fixed 2026-11-29: warm-up collapse, see REPORT.md.) |
| v0 runs record `cache_lock_enabled=true` | Phase 1 bench (2026-11-29) | The compose file always passes the variable; v0's code ignores it. Label from the version, not this field. |
| Cold-burst experiment for the stampede lock | Phase 1 bench (2026-11-29) | Steady Zipf traffic never shows the lock's benefit. Flush Redis under load, compare duplicate Postgres loads and p99 with `CACHE_LOCK_ENABLED` on/off. Needed before ADR 0004 can claim a benefit. |
| Find why the host got ~40-50% slower per request | Phase 1 bench (2026-11-29) | Same commit, same load, more CPU in every container since 2026-11-24. Untested suspect: kernel 7.0.0-43 → -44 (boot into -43 and re-run v0). |
| Give k6 more headroom or move it off the host | Phase 1 bench (2026-11-29) | k6 reached its 2-CPU cap at the v2 plateau, so the v2 knee is a lower bound. |
