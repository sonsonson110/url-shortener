#!/usr/bin/env bash
# Multi-instance collision test (roadmap Phase 1, ADR 0002): N app instances share one Postgres and
# one Redis; k6 creates links on all of them at once (create-burst.js) and resolves each new code on
# the next instance. Then SQL checks prove that no two creates got the same short code.
#
# Usage: benchmarks/scripts/multi-instance-collision.sh      (normally via: make test-multi-instance)
# Env:   APP_REPLICAS=3  APP_CPU_QUOTA=66667 (per instance)  CREATE_RATE=100  RAMP=30s  DURATION=120s (held after the ramp)
# Writes benchmarks/results/multi-instance-collision/<timestamp>/ and exits 1 if any check fails.
set -euo pipefail

APP_REPLICAS=${APP_REPLICAS:-3}
export APP_CPU_QUOTA=${APP_CPU_QUOTA:-66667}
# 100 creates/s (+100 cross resolves/s): 300/s saturated the three 0.67-CPU instances (each at its
# quota, Postgres ~14%; 2026-11-29 runs 174506, 174748, 175037), and an overloaded instance answers
# 500s (Hikari timeouts), which this correctness test would count as failures. It is not a capacity test.
CREATE_RATE=${CREATE_RATE:-100}
DURATION=${DURATION:-120s}
RAMP=${RAMP:-30s}

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
export BENCH_OUT="$ROOT/benchmarks/results/multi-instance-collision/$(date +%Y%m%dT%H%M%S)"
BENCH_UID=$(id -u); BENCH_GID=$(id -g)
export BENCH_UID BENCH_GID
mkdir -p "$BENCH_OUT"

COMPOSE=(docker compose -f "$ROOT/deploy/docker-compose.bench.yml")
PSQL=("${COMPOSE[@]}" exec -T postgres psql -U urlshortener -d urlshortener -v ON_ERROR_STOP=1 -At)

cleanup() { "${COMPOSE[@]}" --profile load down -v --remove-orphans >/dev/null 2>&1 || true; }
trap cleanup EXIT
cleanup

echo "== starting $APP_REPLICAS app instances (CPU quota $APP_CPU_QUOTA each), one Postgres, one Redis"
"${COMPOSE[@]}" up -d --build --wait --scale app="$APP_REPLICAS" postgres app
BASE_URLS=$(docker ps --filter label=com.docker.compose.project=urlshortener-bench \
  --filter label=com.docker.compose.service=app --format '{{.Names}}' | sort | sed 's|.*|http://&:8080|' | paste -sd, -)
[[ $(tr ',' '\n' <<< "$BASE_URLS" | wc -l) == "$APP_REPLICAS" ]] || { echo "expected $APP_REPLICAS app containers, got: $BASE_URLS" >&2; exit 1; }

BEFORE_MAX_ID=$("${PSQL[@]}" -c "SELECT coalesce(max(id), 0) FROM links")
{
  echo "test=multi-instance-collision"
  echo "app_replicas=$APP_REPLICAS app_cpu_quota=$APP_CPU_QUOTA create_rate=$CREATE_RATE ramp=$RAMP duration=$DURATION"
  echo "base_urls=$BASE_URLS"
  echo "before_max_id=$BEFORE_MAX_ID"
  echo "git_commit=$(git -C "$ROOT" rev-parse HEAD)"
  echo "git_dirty=$([[ -n "$(git -C "$ROOT" status --porcelain -- . ':!benchmarks/results')" ]] && echo yes || echo no)"
  echo "date=$(date -Is)"
  echo "kernel=$(uname -sr)"
  echo "docker=$(docker version --format '{{.Server.Version}}')"
} > "$BENCH_OUT/env.txt"

echo "== k6 create-burst: $CREATE_RATE creates/s for $DURATION across $APP_REPLICAS instances"
K6_STATUS=0
"${COMPOSE[@]}" --profile load run --rm --no-deps -T -e BASE_URLS="$BASE_URLS" -e CREATE_RATE="$CREATE_RATE" -e DURATION="$DURATION" -e RAMP="$RAMP" \
  k6 run --summary-export /results/summary.json /scripts/scenarios/create-burst.js \
  2>&1 | tee "$BENCH_OUT/k6-stdout.log" || K6_STATUS=${PIPESTATUS[0]}

for i in $(seq 1 "$APP_REPLICAS"); do
  "${COMPOSE[@]}" exec -T --index="$i" app wget -qO- http://localhost:8080/actuator/prometheus > "$BENCH_OUT/app-metrics-$i.prom" || true
done
"${COMPOSE[@]}" logs --no-color app > "$BENCH_OUT/app.log" 2>&1 || true; gzip -9 "$BENCH_OUT/app.log"
"${PSQL[@]}" -c "SELECT count(*), count(DISTINCT short_code) FROM links WHERE id > $BEFORE_MAX_ID" > "$BENCH_OUT/sql-counts.txt"
"${PSQL[@]}" -c "SELECT short_code, count(*) FROM links WHERE id > $BEFORE_MAX_ID GROUP BY short_code HAVING count(*) > 1 LIMIT 20" > "$BENCH_OUT/sql-duplicates.txt"

# Checks. Each line: PASS|FAIL <check> <detail>.
python3 - "$BENCH_OUT" "$APP_REPLICAS" "$K6_STATUS" <<'PY' | tee "$BENCH_OUT/checks.txt"
import glob, json, os, re, sys
out, n, k6_status = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
m = json.load(open(os.path.join(out, "summary.json")))["metrics"]
def count(name):
    return int(m.get(name, {}).get("count", 0))
rows, distinct = (int(x) for x in open(os.path.join(out, "sql-counts.txt")).read().strip().split("|"))
dups = open(os.path.join(out, "sql-duplicates.txt")).read().strip()
created = count("created_ok")
per_instance = [count(f"created_ok{{instance:{i}}}") for i in range(1, n + 1)]
app_created = []
for i in range(1, n + 1):
    txt = open(os.path.join(out, f"app-metrics-{i}.prom")).read()
    hit = re.search(r"^links_total\{[^}]*\} ([0-9.eE+]+)", txt, re.M)
    app_created.append(int(float(hit.group(1))) if hit else 0)
create_failed = m.get("http_req_failed{name:create}", {}).get("value", 1)
cross_failed = m.get("http_req_failed{name:resolve_cross}", {}).get("value", 1)
checks = [
    ("k6 finished and its thresholds passed", k6_status == 0, f"exit {k6_status}"),
    ("no failed creates", create_failed == 0, f"failed rate {create_failed}"),
    ("every create was answered 201 and counted", created > 0, f"{created} creates"),
    ("rows inserted == successful creates", rows == created, f"{rows} rows vs {created} creates"),
    ("all short codes distinct", distinct == rows and not dups, f"{distinct} distinct of {rows}; duplicates: {dups or 'none'}"),
    ("every instance created links", all(c > 0 for c in per_instance), f"per instance (k6): {per_instance}"),
    ("app counters agree with the database", sum(app_created) == rows, f"links.created per instance: {app_created}, sum {sum(app_created)}"),
    ("cross-instance resolves all correct", count("cross_resolve_bad") == 0 and cross_failed == 0,
     f"{count('cross_resolve_ok')} correct, {count('cross_resolve_bad')} wrong, failed rate {cross_failed}"),
]
for name, ok, detail in checks:
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}")
sys.exit(0 if all(ok for _, ok, _ in checks) else 1)
PY
RESULT=${PIPESTATUS[0]}
echo "== done: $BENCH_OUT ($( [[ $RESULT == 0 ]] && echo 'all checks passed' || echo 'CHECKS FAILED'))"
exit "$RESULT"
