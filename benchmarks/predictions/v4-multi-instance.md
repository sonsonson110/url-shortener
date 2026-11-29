# Prediction: v4-multi-instance (written before any multi-instance run)

Written 2026-11-29 by the agent, before the runs, while the owner was away. **The owner made no
prediction for this version**; everything below is the agent's own model.

## Change

v3's setup (Redis cache-aside, lock on) split over **3 app instances with 0.67 CPU each**, so the
total app CPU stays at 2 CPUs as in v0-v3. k6 sends requests round robin to the instances (no load
balancer). Everything else unchanged. A separate scaling series runs 1, 2 and 3 instances with
1 CPU each.

## Agent's model

- **Same total CPU, more JVMs: expect slightly worse, not better.** Each JVM has fixed overhead (GC,
  JIT, Tomcat and Hikari threads, metrics), now paid three times out of the same 2 CPUs. With a quota
  of 0.67 CPU per container, a burst of work (a GC cycle, a JIT compilation) hits the CFS quota and
  the container is paused until the next 100 ms period. That shows up as tail-latency spikes, not
  as lower median latency.
  - Knee (p99 < 200 ms): **10-25% below v3's ~4,100 req/s**, i.e. about 3,100-3,700.
  - At 2500 req/s: p50 about the same as v3; p95/p99 higher than v3.
- **Correctness does not depend on the instance count:** ids come from one Postgres sequence, so the
  collision test should show 0 duplicate codes, rows = successful creates, and every cross-instance
  resolve correct.
- **Scaling series (1 CPU per instance):** the knee should grow with the instance count while there is
  spare host CPU. Roughly 1 instance about 2,000 req/s, 2 instances about 3,500-4,000. With 3, the CPU
  quotas add up to the host's 8 threads and k6 reaches its own cap at about 4,600 req/s, so the
  3-instance number is expected to be **limited by the load generator or the host**, not the app.
- Postgres connections: 3 x 10 Hikari connections = 30. No connection limit is expected to matter.

## Summary of predicted numbers

| | v3 (measured) | v4 predicted |
|---|---|---|
| p99 < 200 ms up to | ~4,100 req/s | ~3,100-3,700 req/s |
| p50 at 2500 req/s | v3's | about the same |
| p95/p99 at 2500 req/s | v3's | higher |
| duplicate codes (collision test) | n/a | 0 |
