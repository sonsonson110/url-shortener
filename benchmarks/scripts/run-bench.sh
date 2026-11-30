#!/usr/bin/env bash
# One command per run: clean stack -> migrate -> seed -> warm up -> measure -> save -> tear down.
# Usage: VERSION=v0-naive benchmarks/scripts/run-bench.sh      (normally via: make bench VERSION=...)
# Env:   MODE=measure|saturation  RATE=500  SEED_ROWS=10000000  DURATION=5m
#        WARMUP_SHAPE=ramp|step   ramp: RATE*WARMUP_START (0.01) -> RATE over WARMUP_RAMP (120s), then hold WARMUP_HOLD (60s)
#                                 step: the full rate at once for WARMUP_DURATION (2m); the pre-2026-11-29
#                                       method, which overloads a just-started JVM (see REPORT.md)
#        WARMUP_RATE=<RATE, or 1000 in saturation>
#        CONTINUOUS=1|0           measure mode, default 1: warm-up and measurement in ONE k6 process (no pause,
#                                 same connections); the measured part is the requests tagged phase=measure
#        SAMPLE=1                 per-second samples of app/Postgres/Redis counters -> samples.txt (default on)
#        GATE=1                   exit 3 if the end of the warm-up was not healthy (default on; see below)
#        APP_SRC=<dir>            build the app image from another checkout (e.g. a worktree of an old
#                                 version) while using this checkout's bench tooling; both commits are recorded
#        FLUSH_AT="90 180 270"   cold-cache burst: FLUSHDB Redis at these seconds into the measurement;
#                                 each flush's epoch goes to events.txt; also starts the burst sampler
#                                 (samplers/burst.sh); analyse with benchmarks/scripts/coldburst.py
#        APP_REPLICAS=1           app instances; k6 sends requests round robin to them (no load balancer)
#        APP_CPU_QUOTA=200000     CPU quota per instance (100000 = 1 CPU); e.g. 3 x 66667 = 2 CPUs in total
#        DB_LATENCY_MS=5          slow-database experiment: route the app's Postgres traffic through Toxiproxy
#                                 and add this much latency to every response (APP_REPLICAS=1 only)
#        REDIS_FAULT=refused|hang Redis failure test: route the app's Redis traffic through Toxiproxy and, at
#                                 REDIS_FAULT_AT seconds into the measurement (60), make Redis unreachable for
#                                 REDIS_FAULT_FOR seconds (120). refused = proxy disabled (connections closed and
#                                 refused); hang = timeout toxic (connections stay open, no reply ever arrives).
#                                 fault_start/fault_end epochs go to events.txt; analyse with
#                                 benchmarks/scripts/redisfault.py
#        BUCKET=10 (timeseries.csv bucket, seconds)  KEEP_RAW=1 (keep raw k6 json.gz files)
#
# The app image is built from APP_SRC (default: this working tree). Check out the version first, or
# point APP_SRC at a worktree of it; commits and dirty flags are recorded in env.txt.
#
# Warm-up validity gate: over the last 30 s of the warm-up, redirect p99 must be < 200 ms and dropped
# iterations < 0.1% of the offered redirects. Otherwise env.txt says warmup_valid=no and (with GATE=1)
# the script exits 3 after saving everything, so a run that started from an overloaded state cannot
# silently become a result.
set -euo pipefail

VERSION=${VERSION:?set VERSION, e.g. VERSION=v0-naive}
MODE=${MODE:-measure}
RATE=${RATE:-500}
SEED_ROWS=${SEED_ROWS:-10000000}
WARMUP_SHAPE=${WARMUP_SHAPE:-ramp}
WARMUP_DURATION=${WARMUP_DURATION:-2m}
WARMUP_RAMP=${WARMUP_RAMP:-120s}
WARMUP_START=${WARMUP_START:-0.01}
WARMUP_HOLD=${WARMUP_HOLD:-60s}
# Saturation's RATE is the ramp peak, far above a safe warm-up rate, so warm up at a fixed low rate.
if [[ "$MODE" == "saturation" ]]; then WARMUP_RATE=${WARMUP_RATE:-1000}; else WARMUP_RATE=${WARMUP_RATE:-$RATE}; fi
DURATION=${DURATION:-5m}
# Default in measure mode: one k6 process for warm-up and measurement. Diagnosis D4/D5 (2026-11-29):
# with the gentle warm-up both were valid, but the separate process still had a 20 s transient at the
# start of the measurement (p99 ~45 ms, 252 dropped) and the continuous one had none.
if [[ "$MODE" == "measure" ]]; then CONTINUOUS=${CONTINUOUS:-1}; else CONTINUOUS=${CONTINUOUS:-0}; fi
SAMPLE=${SAMPLE:-1}
GATE=${GATE:-1}
FLUSH_AT=${FLUSH_AT:-}
APP_REPLICAS=${APP_REPLICAS:-1}
DB_LATENCY_MS=${DB_LATENCY_MS:-}
REDIS_FAULT=${REDIS_FAULT:-}
REDIS_FAULT_AT=${REDIS_FAULT_AT:-60}
REDIS_FAULT_FOR=${REDIS_FAULT_FOR:-120}
case "$REDIS_FAULT" in ""|refused|hang) ;; *) echo "REDIS_FAULT must be refused or hang" >&2; exit 2;; esac
export APP_CPU_QUOTA=${APP_CPU_QUOTA:-200000}
export MODE RATE SEED_ROWS DURATION WARMUP_RAMP WARMUP_HOLD WARMUP_START

if [[ "$CONTINUOUS" == "1" && ( "$MODE" != "measure" || "$WARMUP_SHAPE" != "ramp" ) ]]; then
  echo "CONTINUOUS=1 needs MODE=measure and WARMUP_SHAPE=ramp" >&2; exit 2
fi
if [[ "$WARMUP_SHAPE" == "ramp" ]]; then
  WARMUP_DESC="ramp ${WARMUP_RAMP} from ${WARMUP_START}x to ${WARMUP_RATE}/s + hold ${WARMUP_HOLD}"
else
  WARMUP_DESC="step ${WARMUP_DURATION} at ${WARMUP_RATE}/s"
fi

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
APP_SRC=$(cd "${APP_SRC:-$ROOT}" && pwd)
export APP_BUILD_CONTEXT="$APP_SRC"
TS=$(date +%Y%m%dT%H%M%S)
if [[ "$MODE" == "measure" ]]; then LABEL=""; else LABEL="-$MODE"; fi
export BENCH_OUT="$ROOT/benchmarks/results/$VERSION/$TS$LABEL"
BENCH_UID=$(id -u); BENCH_GID=$(id -g)
export BENCH_UID BENCH_GID
mkdir -p "$BENCH_OUT"

COMPOSE=(docker compose -f "$ROOT/deploy/docker-compose.bench.yml")
if [[ -n "$DB_LATENCY_MS" ]]; then
  [[ "$APP_REPLICAS" == "1" ]] || { echo "DB_LATENCY_MS needs APP_REPLICAS=1" >&2; exit 2; }
  export APP_DB_HOST=toxiproxy APP_DB_PORT=5433
fi
if [[ -n "$REDIS_FAULT" ]]; then
  export APP_REDIS_HOST=toxiproxy APP_REDIS_PORT=6380
fi
if [[ -n "$DB_LATENCY_MS" || -n "$REDIS_FAULT" ]]; then
  COMPOSE+=(--profile toxiproxy)
fi
TOXI=("${COMPOSE[@]}" exec -T toxiproxy /go/bin/toxiproxy-cli)
PSQL=("${COMPOSE[@]}" exec -T postgres psql -U urlshortener -d urlshortener -v ON_ERROR_STOP=1)
K6_ENV=(-e MODE -e RATE -e SEED_ROWS -e DURATION -e WARMUP_RAMP -e WARMUP_HOLD -e WARMUP_START -e BASE_URLS)
TIMESERIES="$ROOT/benchmarks/scripts/timeseries.py"

BG_PIDS=()
cleanup() {
  for p in "${BG_PIDS[@]}"; do kill "$p" 2>/dev/null || true; done
  BG_PIDS=()
  # Scoped to the bench compose project only (name: urlshortener-bench); owner-approved.
  "${COMPOSE[@]}" --profile load --profile toxiproxy down -v --remove-orphans >/dev/null 2>&1 || true
}
trap cleanup EXIT
cleanup

dirty() { [[ -n "$(git -C "$1" status --porcelain -- . ':!benchmarks/results')" ]] && echo yes || echo no; }

echo "== [$VERSION] starting clean stack (app from $APP_SRC)"
if [[ -n "$DB_LATENCY_MS" || -n "$REDIS_FAULT" ]]; then
  "${COMPOSE[@]}" up -d --wait postgres redis toxiproxy
fi
"${COMPOSE[@]}" up -d --build --wait --scale app="$APP_REPLICAS" postgres app
if [[ -n "$DB_LATENCY_MS" ]]; then
  # After the app is up (Flyway ran at full speed). Applies to every response from Postgres to the app.
  "${TOXI[@]}" toxic add -t latency -n db_latency -a latency="$DB_LATENCY_MS" -d postgres
  "${TOXI[@]}" inspect postgres > "$BENCH_OUT/toxiproxy.txt"
fi
# One URL per app container, by container name (resolvable on the compose network).
BASE_URLS=$(docker ps --filter label=com.docker.compose.project=urlshortener-bench \
  --filter label=com.docker.compose.service=app --format '{{.Names}}' | sort | sed 's|.*|http://&:8080|' | paste -sd, -)
export BASE_URLS
[[ $(tr ',' '\n' <<< "$BASE_URLS" | wc -l) == "$APP_REPLICAS" ]] || { echo "expected $APP_REPLICAS app containers, got: $BASE_URLS" >&2; exit 1; }

echo "== seeding $SEED_ROWS rows"
SEED_START=$(date +%s)
"${PSQL[@]}" -v rows="$SEED_ROWS" < "$ROOT/benchmarks/scripts/seed.sql" > "$BENCH_OUT/seed.log"
SEED_SECONDS=$(( $(date +%s) - SEED_START ))
"${PSQL[@]}" -qc "CREATE EXTENSION IF NOT EXISTS pg_stat_statements" > /dev/null

{
  echo "version=$VERSION"
  echo "mode=$MODE rate=$RATE seed_rows=$SEED_ROWS warmup_rate=$WARMUP_RATE duration=$DURATION"
  echo "warmup_shape=$WARMUP_SHAPE warmup=\"$WARMUP_DESC\" continuous=$CONTINUOUS sample=$SAMPLE"
  echo "flush_at=\"$FLUSH_AT\""
  echo "db_latency_ms=${DB_LATENCY_MS:-0}"
  echo "redis_fault=${REDIS_FAULT:-none} redis_fault_at=$REDIS_FAULT_AT redis_fault_for=$REDIS_FAULT_FOR"
  echo "app_replicas=$APP_REPLICAS app_cpu_quota=$APP_CPU_QUOTA base_urls=$BASE_URLS"
  echo "seed_seconds=$SEED_SECONDS (setup time, not a benchmark result)"
  # What the app container actually got, not what the shell meant to pass ("unset" on versions without it).
  echo "cache_lock_enabled=$("${COMPOSE[@]}" exec -T app printenv CACHE_LOCK_ENABLED 2>/dev/null || echo unset)"
  echo "git_commit=$(git -C "$APP_SRC" rev-parse HEAD)"
  echo "git_dirty=$(dirty "$APP_SRC")"
  echo "tooling_commit=$(git -C "$ROOT" rev-parse HEAD)"
  echo "tooling_dirty=$(dirty "$ROOT")"
  echo "date=$(date -Is)"
  echo "kernel=$(uname -sr)"
  echo "cpu=$(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2- | xargs) cores=$(nproc)"
  echo "mem=$(free -h | awk '/Mem:/ {print $2}')"
  echo "docker=$(docker version --format '{{.Server.Version}}')"
  echo "postgres=$("${PSQL[@]}" -Atc 'select version()')"
  echo "links_rows=$("${PSQL[@]}" -Atc 'select count(*) from links')"
  echo "links_size=$("${PSQL[@]}" -Atc "select pg_size_pretty(pg_total_relation_size('links'))")"
} > "$BENCH_OUT/env.txt"
"${COMPOSE[@]}" --profile load config > "$BENCH_OUT/compose.resolved.yml"

# --no-deps: the app is already up. Without it, Compose v2.3.3 reconciles the k6 service's dependency
# and scales app back to 1 replica, removing the other instances (found by the collision test, 2026-11-29).
run_k6() { "${COMPOSE[@]}" --profile load run --rm --no-deps -T "${K6_ENV[@]}" k6 "$@"; }

reset_counters() {
  "${PSQL[@]}" -qc "SELECT pg_stat_statements_reset()" > /dev/null
  # Cache counters (no-ops on versions without Redis).
  "${COMPOSE[@]}" exec -T redis redis-cli CONFIG RESETSTAT > /dev/null 2>&1 || true
  snapshot_app_metrics before
}

# app-metrics[-before].prom for one instance; app-metrics[-before]-<N>.prom per instance when scaled.
snapshot_app_metrics() {
  local tag=${1:+-$1}
  for i in $(seq 1 "$APP_REPLICAS"); do
    local f="$BENCH_OUT/app-metrics$tag.prom"
    [[ "$APP_REPLICAS" -gt 1 ]] && f="$BENCH_OUT/app-metrics$tag-$i.prom"
    "${COMPOSE[@]}" exec -T --index="$i" app wget -qO- http://localhost:8080/actuator/prometheus > "$f" || true
  done
}

start_docker_stats() {
  (while true; do
     # Only this project's containers (the dev stack may be running too).
     docker stats --no-stream --format '{{.Name}},{{.CPUPerc}},{{.MemUsage}}' \
       $(docker ps -q --filter label=com.docker.compose.project=urlshortener-bench) \
       | sed "s/^/$(date +%s),/" >> "$BENCH_OUT/docker-stats.csv"
     sleep 5
   done) &
  BG_PIDS+=($!)
}

if [[ "$SAMPLE" == "1" ]]; then
  # One long-running loop per container (no docker exec per sample). Lines: "<epoch> <source> <metric> <value>".
  S="$ROOT/benchmarks/scripts/samplers"
  for i in $(seq 1 "$APP_REPLICAS"); do
    "${COMPOSE[@]}" exec -T --index="$i" -e INSTANCE="$i" app sh -c "$(cat "$S/app.sh")" >> "$BENCH_OUT/samples.txt" 2>/dev/null &
    BG_PIDS+=($!)
  done
  "${COMPOSE[@]}" exec -T postgres sh -c "$(cat "$S/postgres.sh")" >> "$BENCH_OUT/samples.txt" 2>/dev/null &
  BG_PIDS+=($!)
  "${COMPOSE[@]}" exec -T redis sh -c "$(cat "$S/redis.sh")" >> "$BENCH_OUT/samples.txt" 2>/dev/null &
  BG_PIDS+=($!)
fi
if [[ -n "$FLUSH_AT" ]]; then
  # The burst sampler reads the app's counters from "app:8080", i.e. one instance: single instance only.
  [[ "$APP_REPLICAS" == "1" ]] || { echo "FLUSH_AT needs APP_REPLICAS=1" >&2; exit 2; }
  "${COMPOSE[@]}" exec -T redis sh -c "$(cat "$ROOT/benchmarks/scripts/samplers/burst.sh")" >> "$BENCH_OUT/samples.txt" 2>/dev/null &
  BG_PIDS+=($!)
fi

# Cold-cache burst: flush Redis at FLUSH_AT seconds after the measurement starts. OFFSET is how long
# after this call the measurement begins (the warm-up length in continuous mode, else 0); k6 start-up
# adds a few seconds, so the flushes land slightly later than asked. The real epochs are logged.
schedule_flushes() {
  local offset=$1
  [[ -z "$FLUSH_AT" ]] && return 0
  (start=$(date +%s)
   for at in $FLUSH_AT; do
     wait_s=$(( start + offset + at - $(date +%s) ))
     (( wait_s > 0 )) && sleep "$wait_s"
     "${COMPOSE[@]}" exec -T redis redis-cli FLUSHDB > /dev/null && echo "$(date +%s) flush" >> "$BENCH_OUT/events.txt"
   done) &
  BG_PIDS+=($!)
}
# Redis failure test: start the fault REDIS_FAULT_AT seconds after the measurement starts (same OFFSET
# meaning as above) and clear it REDIS_FAULT_FOR seconds later. The real epochs are logged.
schedule_redis_fault() {
  local offset=$1
  [[ -z "$REDIS_FAULT" ]] && return 0
  (start=$(date +%s)
   wait_s=$(( start + offset + REDIS_FAULT_AT - $(date +%s) )); (( wait_s > 0 )) && sleep "$wait_s"
   if [[ "$REDIS_FAULT" == "refused" ]]; then "${TOXI[@]}" toggle redis > /dev/null
   else "${TOXI[@]}" toxic add -t timeout -a timeout=0 -n redis_hang redis > /dev/null; fi
   echo "$(date +%s) fault_start $REDIS_FAULT" >> "$BENCH_OUT/events.txt"
   { "${TOXI[@]}" list; "${TOXI[@]}" inspect redis; } > "$BENCH_OUT/toxiproxy-during-fault.txt" 2>&1
   sleep "$REDIS_FAULT_FOR"
   if [[ "$REDIS_FAULT" == "refused" ]]; then "${TOXI[@]}" toggle redis > /dev/null
   else "${TOXI[@]}" toxic remove -n redis_hang redis > /dev/null; fi
   echo "$(date +%s) fault_end $REDIS_FAULT" >> "$BENCH_OUT/events.txt"
   { "${TOXI[@]}" list; "${TOXI[@]}" inspect redis; } > "$BENCH_OUT/toxiproxy-after-fault.txt" 2>&1) &
  BG_PIDS+=($!)
}
secs() { local d=$1; if [[ "$d" == *m ]]; then echo $(( ${d%m} * 60 )); else echo "${d%s}"; fi; }

K6_STATUS=0
if [[ "$CONTINUOUS" == "1" ]]; then
  # Counters are reset before the warm-up; per-measurement deltas come from samples.txt.
  reset_counters
  start_docker_stats
  schedule_flushes $(( $(secs "$WARMUP_RAMP") + $(secs "$WARMUP_HOLD") ))
  schedule_redis_fault $(( $(secs "$WARMUP_RAMP") + $(secs "$WARMUP_HOLD") ))
  echo "== k6 phased: warm-up ($WARMUP_DESC) then measure ($RATE/s for $DURATION), one process"
  MODE=phased run_k6 run --summary-export /results/summary.json --out json=/results/raw.json.gz \
    /scripts/scenarios/redirect-read-heavy.js \
    2>&1 | tee "$BENCH_OUT/k6-stdout.log" || K6_STATUS=${PIPESTATUS[0]}
  python3 "$TIMESERIES" window "$BENCH_OUT/raw.json.gz" --phase measure > "$BENCH_OUT/measure-summary.json"
  python3 "$TIMESERIES" window "$BENCH_OUT/raw.json.gz" --phase warmup --last 30 > "$BENCH_OUT/warmup-tail.json"
else
  echo "== warm-up ($WARMUP_DESC, results discarded)"
  if [[ "$WARMUP_SHAPE" == "ramp" ]]; then WMODE=warmup; else WMODE=measure; fi
  MODE=$WMODE RATE=$WARMUP_RATE DURATION=$WARMUP_DURATION run_k6 run --out json=/results/warmup-raw.json.gz \
    /scripts/scenarios/redirect-read-heavy.js > "$BENCH_OUT/warmup.log" 2>&1 || true
  python3 "$TIMESERIES" window "$BENCH_OUT/warmup-raw.json.gz" --last 30 > "$BENCH_OUT/warmup-tail.json"

  reset_counters
  start_docker_stats
  schedule_flushes 0
  schedule_redis_fault 0
  echo "== k6 $MODE"
  run_k6 run --summary-export /results/summary.json --out json=/results/raw.json.gz \
    /scripts/scenarios/redirect-read-heavy.js \
    2>&1 | tee "$BENCH_OUT/k6-stdout.log" || K6_STATUS=${PIPESTATUS[0]}
  python3 "$TIMESERIES" window "$BENCH_OUT/raw.json.gz" > "$BENCH_OUT/measure-summary.json"
fi

for p in "${BG_PIDS[@]}"; do kill "$p" 2>/dev/null || true; done
BG_PIDS=()

# Latency over time (needed to find the saturation knee and to see bursts).
python3 "$TIMESERIES" "$BENCH_OUT/raw.json.gz" "$BENCH_OUT/timeseries.csv" "${BUCKET:-10}" \
  || echo "WARN: timeseries.csv not produced"

# Warm-up validity gate (see header).
WARMUP_VALID=$(python3 - "$BENCH_OUT/warmup-tail.json" <<'PY'
import json, sys
r = json.load(open(sys.argv[1]))["by_name"].get("redirect")
ok = bool(r) and r.get("p99_ms", 1e9) < 200 and r["dropped"] < 0.001 * (r["requests"] + r["dropped"])
print("yes" if ok else "no")
PY
)
{
  echo "warmup_valid=$WARMUP_VALID (last 30 s of warm-up: redirect p99 < 200 ms and dropped < 0.1%; see warmup-tail.json)"
  python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print(f\"measure_start={d['start']} measure_end={d['end']}\")" "$BENCH_OUT/measure-summary.json"
} >> "$BENCH_OUT/env.txt"

if [[ "${KEEP_RAW:-0}" != "1" ]]; then rm -f "$BENCH_OUT/raw.json.gz" "$BENCH_OUT/warmup-raw.json.gz"; fi

"${PSQL[@]}" -c "\\copy (SELECT calls, round(total_exec_time::numeric,1) AS total_ms, round(mean_exec_time::numeric,3) AS mean_ms, rows, left(query,120) AS query FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 15) TO STDOUT WITH CSV HEADER" \
  > "$BENCH_OUT/pg_stat_statements.csv"
snapshot_app_metrics
"${COMPOSE[@]}" exec -T redis redis-cli INFO > "$BENCH_OUT/redis-info.txt" 2>/dev/null || rm -f "$BENCH_OUT/redis-info.txt"
"${COMPOSE[@]}" logs --no-color postgres > "$BENCH_OUT/postgres.log" 2>&1 || true

echo "== done: $BENCH_OUT (k6 exit status $K6_STATUS, warmup_valid=$WARMUP_VALID)"
if [[ "$K6_STATUS" != "0" ]]; then exit "$K6_STATUS"; fi
if [[ "$WARMUP_VALID" != "yes" && "$GATE" == "1" ]]; then exit 3; fi
exit 0
