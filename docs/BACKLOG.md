# Backlog

Ideas and features deferred from the current phase MVP cutline.

| Item | Deferred from | Notes |
|------|--------------|-------|
| Custom short aliases | Phase 1 | Nice-to-have; scope creep risk |
| User accounts / auth | Phase 1 | Out of scope for portfolio goals |
| Web UI | All phases | API-only is sufficient |
| Fix the overload burst at the start of each measured bench run | Phase 1 bench (2026-11-29) | Every run starts overloaded for 10-100 s (cause unknown). Options: continue straight from warm-up, or discard a pre-declared first N s and run with `KEEP_RAW=1` so true percentiles can be computed. Re-run v0/v2/v3 afterwards. |
| Cold-burst experiment for the stampede lock | Phase 1 bench (2026-11-29) | Steady Zipf traffic never shows the lock's benefit. Flush Redis under load, compare duplicate Postgres loads and p99 with `CACHE_LOCK_ENABLED` on/off. Needed before ADR 0004 can claim a benefit. |
| Find why the host got ~40-50% slower per request | Phase 1 bench (2026-11-29) | Same commit, same load, more CPU in every container since 2026-11-24. Untested suspect: kernel 7.0.0-43 → -44 (boot into -43 and re-run v0). |
| Give k6 more headroom or move it off the host | Phase 1 bench (2026-11-29) | k6 reached its 2-CPU cap at the v2 plateau, so the v2 knee is a lower bound. |
