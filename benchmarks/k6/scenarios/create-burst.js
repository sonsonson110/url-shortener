/**
 * k6 scenario: create-burst (multi-instance collision test)
 *
 * Sends creates round robin to several app instances at once (BASE_URLS), and resolves each new code
 * on the NEXT instance: create on instance i, GET /{code} on instance i+1. Proves, together with the
 * SQL checks in benchmarks/scripts/multi-instance-collision.sh, that
 *   - concurrent creates on different instances never produce the same short code (ADR 0002), and
 *   - a link created on one instance resolves to the same URL on another (shared Postgres/Redis).
 *
 * Env: BASE_URLS (comma-separated, required for the multi-instance case), CREATE_RATE (creates/s,
 * default 300), DURATION (default 60s).
 * Run via: make test-multi-instance
 */

import http from "k6/http";
import { check } from "k6";
import { Counter } from "k6/metrics";

const BASES = (__ENV.BASE_URLS || "http://localhost:8080").split(",").map((s) => s.trim()).filter((s) => s);
const CREATE_RATE = parseInt(__ENV.CREATE_RATE || "300", 10);
const DURATION = __ENV.DURATION || "60s";

const createdOk = new Counter("created_ok");
const crossOk = new Counter("cross_resolve_ok");
const crossBad = new Counter("cross_resolve_bad");

export const options = {
  scenarios: {
    creates: {
      executor: "constant-arrival-rate",
      rate: CREATE_RATE,
      timeUnit: "1s",
      duration: DURATION,
      preAllocatedVUs: 50,
      maxVUs: 300,
      exec: "createAndResolve",
    },
  },
  summaryTrendStats: ["avg", "min", "med", "p(95)", "p(99)", "max", "count"],
  thresholds: {
    // Gates the exit code: any failed create or wrong cross-instance resolve fails the test.
    "http_req_failed{name:create}": ["rate==0"],
    "http_req_failed{name:resolve_cross}": ["rate==0"],
    cross_resolve_bad: ["count==0"],
    // Per-instance sub-metrics in the summary (one entry per instance, up to 3).
    "created_ok{instance:1}": ["count>=0"],
    "created_ok{instance:2}": ["count>=0"],
    "created_ok{instance:3}": ["count>=0"],
  },
};

let rr = 0;

export function createAndResolve() {
  const i = (rr++ + __VU) % BASES.length;
  const j = (i + 1) % BASES.length;
  const longUrl = `https://example.com/multi/${__VU}-${__ITER}-${Date.now()}`;
  const res = http.post(`${BASES[i]}/api/v1/links`, JSON.stringify({ longUrl }), {
    headers: { "Content-Type": "application/json" },
    tags: { name: "create", instance: String(i + 1) },
    responseCallback: http.expectedStatuses(201),
  });
  if (!check(res, { "create is 201": (r) => r.status === 201 })) return;
  createdOk.add(1, { instance: String(i + 1) });

  const code = res.json("shortCode");
  const r2 = http.get(`${BASES[j]}/${code}`, {
    redirects: 0,
    tags: { name: "resolve_cross", instance: String(j + 1) },
    responseCallback: http.expectedStatuses(302),
  });
  const ok = r2.status === 302 && r2.headers["Location"] === longUrl;
  (ok ? crossOk : crossBad).add(1);
  check(r2, { "resolves to the same URL on the next instance": () => ok });
}
