# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

**Read [AGENTS.md](AGENTS.md) first — it is authoritative** (mentor-vs-builder collaboration mode, hard rules on never fabricating results, phase gate, benchmark/failure-test protocols, Definition of Done, end-of-task report format). Scope and phase order live in [roadmap.md](roadmap.md) (AGENTS.md calls it `ROADMAP.md`; the actual filename is lowercase). Commit messages and benchmark tags follow `.agents/skills/git-conventions/SKILL.md`.

## Commands

Maven wrapper + Makefile. The Makefile defaults `JAVA_HOME` to `/usr/local/android-studio/jbr` (override with `JAVA_HOME=... make ...`); the project targets Java 21.

```bash
make build                 # ./mvnw package -DskipTests
make test                  # ./mvnw test — needs Docker (Testcontainers starts real Postgres and Redis)
./mvnw test -Dtest=LinkRepositoryTest                 # single test class
./mvnw test -Dtest=NplusOneDemoTest#methodName        # single test method
make up-infra              # postgres, redis, prometheus, grafana, loki only (run the app from the IDE/mvn)
make up / make down        # full stack incl. app container (deploy/docker-compose.yml)
make db-shell              # psql in the running postgres container
make bench VERSION=v0-naive RATE=2500   # full run: clean bench stack, seed 10M rows, warm-up, k6, save, tear down (~11 min)
CACHE_LOCK_ENABLED=true make bench VERSION=v3-stampede-protection RATE=2500   # v2 and v3 are one build; the lock switch (default off) selects the version
make test-multi-instance   # 3 instances, concurrent creates, checks for duplicate codes and cross-instance resolves (~4 min)
make bench-saturation VERSION=v0-naive RATE=6000   # ramp to RATE (peak) to find the knee; measure at ~70% of it
```

Notes: `make test-unit` filters on `-Dgroups="unit"` but no tests are tagged `@Tag("unit")` yet, so it runs nothing. `make format` is a placeholder. `src/test/resources/docker-java.properties` pins `api.version=1.44` for Testcontainers against newer Docker daemons — keep it.

## Architecture

Single Spring Boot 3 / Java 21 app, package-by-feature under `com.urlshortener`. Currently only `shortener`: `RedirectCache` (Redis cache-aside for the redirect, optional per-key lock via `app.cache.lock-enabled` / `CACHE_LOCK_ENABLED`, **off by default** since the ADR 0004 amendment of 2026-11-30, fail-open; `LinkService.resolve` is deliberately not `@Transactional`), `LinkController` (`POST /api/v1/links`, 201), `RedirectController` (`GET /{code:[0-9A-Za-z]{1,12}}`, 302), `LinkService`, `Link` entity (assigned id from `links_id_seq`, implements `Persistable`), `Base62`, and `ShortenerExceptionHandler` (ProblemDetail 400/404/410). The manual API collection lives in Postman, not the repo; see the `postman-sync` skill. Planned feature packages (`ratelimit`, `jobs`) are not started.

- **Schema is owned by Flyway** (`src/main/resources/db/migration`); Hibernate is `ddl-auto: validate`, `open-in-view: false`. Never edit an applied migration — add a new `V<n>__*.sql`.
- **Config is env-driven** with local defaults in `application.yml` (`DB_URL`, `DB_USERNAME`, `DB_PASSWORD`, `REDIS_HOST/PORT`, `HIKARI_MAX_POOL_SIZE`, `SERVER_PORT`, `CACHE_TTL`, `CACHE_LOCK_TTL/WAIT/POLL`, `CACHE_LOCK_ENABLED`); `.env.example` lists them all.
- **Observability baseline:** Actuator exposes `health,info,prometheus,metrics`; `http.server.requests` publishes percentile histograms. Prometheus scrape config and the provisioned Grafana dashboard/datasources (fixed UIDs) are under `deploy/`. New endpoints/jobs must add RED metrics in the same change.
- **Tests use real infrastructure:** shared Postgres and Redis containers started once in `AbstractIntegrationTest` + `@DynamicPropertySource` (no H2/mocks); Hibernate statistics are on in tests so `RedirectCacheTest` can count Postgres queries. `src/test/java/com/urlshortener/jpademo/` (with its own `model/` and `repository/`) holds deliberate JPA-pitfall demos (N+1, lazy-init, transaction boundaries/connection starvation) — they are teaching artifacts, not production code; don't "fix" the pitfalls in them.
- **Benchmarks:** `benchmarks/scripts/run-bench.sh` (via `make bench`) drives a separate compose project, `deploy/docker-compose.bench.yml` (`urlshortener-bench`, never touches dev data), and builds the app image from the **current working tree**, so check out the version's commit first. The bench stack includes Redis (1 CPU, 256 MB LRU, no persistence). Each run writes `benchmarks/results/<version>/<timestamp>/` (`env.txt` with commit, dirty flag, kernel and `cache_lock_enabled`, `summary.json`, `timeseries.csv`, `pg_stat_statements.csv`, `docker-stats.csv`, `app-metrics-before.prom`/`app-metrics.prom` for counter deltas, `redis-info.txt`); the raw k6 JSON is deleted after `timeseries.csv` is built unless `KEEP_RAW=1`. Summaries go in `benchmarks/REPORT.md`; tags `v0-naive`, `v2-redis-cache`, `v3-stampede-protection` mark the benchmarked code (v2 and v3 both point at the same commit, see the tag messages for the lock setting). The current baseline (2026-11-29, kernel 7.0.0-44) measures at 2500 req/s: the 2026-11-24 one stopped reproducing on this host, so re-check v0 before comparing whenever the host changes. Runs use a gentle warm-up (1% → RATE over 120 s, hold 60 s) continuous with the 5-minute measurement in one k6 process; only `phase=measure` requests are reported (`measure-summary.json`), and a run whose warm-up tail is unhealthy exits 3 with `warmup_valid=no` and must not be used (the old full-rate warm-up collapsed and caused a 10-100 s burst; see REPORT.md "Method change"). Options: `WARMUP_SHAPE`, `WARMUP_RAMP/HOLD/START`, `CONTINUOUS`, `SAMPLE` (per-second samples in `samples.txt`), `GATE`, `KEEP_RAW`, `APP_SRC` (build the app from another worktree, e.g. v0), `APP_REPLICAS`/`APP_CPU_QUOTA` (several instances, k6 round robin over `BASE_URLS`; v4 needs `WARMUP_RAMP=300s`, see REPORT.md), `FLUSH_AT` (Redis `FLUSHDB` at those seconds into the measurement; analyse with `benchmarks/scripts/coldburst.py`), `DB_LATENCY_MS` (Postgres through Toxiproxy with that latency, 1 instance only); `benchmarks/scripts/summarize.py RUN_DIR...` prints per-run and per-group results. Don't edit tracked files during a run (it marks the run dirty). Scenario: `benchmarks/k6/scenarios/redirect-read-heavy.js` (open model, Zipf keys; `SEED_ROWS` must match `seed.sql`). CPU limits are set with `cpu_quota` because the installed Compose v2.3.3 silently ignores `cpus:`; re-verify after changing limits. Don't run other heavy workloads during a bench. Any number in docs must come from a saved real run.
