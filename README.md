# URL Shortener

> **Phase 1 — URL Shortener (MVP in progress).** `POST /api/v1/links` creates a short link; `GET /{code}` redirects (302). See [docs/phase1-mvp-architecture.md](docs/phase1-mvp-architecture.md).

A production-grade URL shortener built as a learning portfolio covering system design, distributed systems, and observability. Java 21 · Spring Boot 3 · PostgreSQL · Redis · Kubernetes.

---

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│                     Load Balancer                        │
└─────────────────────┬───────────────────────────────────┘
                      │
         ┌────────────▼────────────┐
         │   Spring Boot App (3x)  │
         │   Port 8080             │
         └──────┬──────────┬───────┘
                │          │
       ┌────────▼──┐  ┌────▼──────┐
       │ PostgreSQL│  │   Redis   │
       │  (read +  │  │  (cache + │
       │   write)  │  │  rate lim)│
       └───────────┘  └───────────┘
```

## Quick Start

```bash
# Start the full stack
make up

# View logs
make logs

# Open Grafana (admin/admin)
open http://localhost:3000

# Open Prometheus
open http://localhost:9090

# Stop everything
make down
```

## Project Layout

```
.
├── AGENTS.md               # AI coding agent instructions
├── roadmap.md              # Phase roadmap and benchmarking playbook
├── Dockerfile
├── Makefile
├── pom.xml
├── benchmarks/
│   ├── k6/scenarios/       # k6 load test scripts
│   ├── results/            # Raw benchmark output (JSON)
│   └── REPORT.md           # Benchmark summary table
├── deploy/
│   ├── docker-compose.yml
│   ├── prometheus/
│   └── grafana/
├── docs/
│   ├── adr/                # Architecture Decision Records
│   └── db/                 # Schema notes and EXPLAIN ANALYZE output
└── src/
    ├── main/java/com/urlshortener/
    │   └── shortener/      # Feature package
    └── test/java/com/urlshortener/
```

## Tech Stack

| Area | Choice |
|------|--------|
| Language / framework | Java 21, Spring Boot 3 |
| Database | PostgreSQL 16, Flyway, HikariCP |
| Cache | Redis 7 (Lettuce) |
| Resilience | Resilience4j |
| Testing | JUnit 5, Testcontainers |
| Load testing | k6 |
| Observability | Micrometer, Prometheus, Grafana, Loki |
| Packaging | Docker, Docker Compose, Kubernetes, Helm |

## Phases

| Phase | Status | Focus |
|-------|--------|-------|
| 0. Foundation | 🔄 In progress | Walking skeleton, metrics |
| 1. URL Shortener | 🔄 In progress | Create/redirect, caching, benchmarks |
| 2. Rate Limiter | ⏳ Upcoming | Distributed token bucket, Lua, concurrency proof |
| 3. Background Jobs | ⏳ Upcoming | SKIP LOCKED queue, retries, idempotency |
| 4. Observability | ⏳ Upcoming | SLOs, traces, fault injection |

## Headline Numbers

Single laptop (i7-10510U), app limited to 2 CPUs, 10M seeded links, Zipf traffic, 100:1 reads to writes. Full method and caveats: [`benchmarks/REPORT.md`](benchmarks/REPORT.md).

- Redis cache-aside (TTL 60 s) at 2500 req/s: p99 **14 → 7.3 ms**, p50 **0.63 → 0.46 ms** (median of 3 runs), **57% hit rate**, Postgres CPU **55% → 22%**; max throughput with p99 < 200 ms **~3,500 → ~4,630 req/s** (one ramp each; the load generator was also at its cap).
- Per-key stampede lock under steady traffic: contended on **< 0.01%** of misses, p99 **7.3 → 17 ms**, app CPU **+25 points**, throughput **~4,630 → ~4,100 req/s**. In a cold-cache burst (Redis flushed under load) there was no stampede to prevent, even with Postgres slowed by 5 ms, so the lock is **off by default** (ADR 0004).
- 3 instances × 0.67 CPU (same 2 CPUs as one 2-CPU instance): **0 duplicate codes** in 13,514 concurrent creates; but p99 **5.4 → 79 ms** at 1900 req/s and a knee of **~2,700** instead of ~4,100 req/s.

## Known Limitations

- Phase 1 is partial: create, redirect and the Redis cache are done; multi-instance deployment, failure tests and Helm are not.
- p99 is still noisy run to run (v0: 11-70 ms) because of unexplained whole-database Postgres stalls of 0.3-0.8 s (see `benchmarks/REPORT.md`).
- Single-machine benchmarks do not prove multi-instance behavior.

## What I Would Do Differently

> Will be written after each chapter is complete.

---

*See [`roadmap.md`](roadmap.md) for the full plan and benchmarking playbook.*
