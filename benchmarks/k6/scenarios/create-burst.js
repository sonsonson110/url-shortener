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
 * default 300), RAMP (default 30s: from 1% of CREATE_RATE up to it), DURATION (default 60s, held after
 * the ramp). The ramp exists because three cold JVMs hit with 300 creates/s from the first second ran
 * out of Hikari connections (HTTP 500 after 3 s, 2026-11-29 runs 174506 and 174748), the same cold-start
 * overload as the old bench warm-up. Every request, ramp included, is checked.
 * Run via: make test-multi-instance
 */

import http from "k6/http";
import { check } from "k6";
import { Counter } from "k6/metrics";

const BASES = (__ENV.BASE_URLS || "http://localhost:8080").split(",").map((s) => s.trim()).filter((s) => s);
const CREATE_RATE = parseInt(__ENV.CREATE_RATE || "300", 10);
const DURATION = __ENV.DURATION || "60s";
const RAMP = __ENV.RAMP || "30s";

const createdOk = new Counter("created_ok");
const crossOk = new Counter("cross_resolve_ok");
const crossBad = new Counter("cross_resolve_bad");
const createBad = new Counter("create_bad"); // tagged with the HTTP status, to tell overload (5xx, 0) from logic errors
let logged = 0;
function logBad(what, r, extra) {
  if (logged++ < 20) console.warn(`${what}: status=${r.status} ${extra || ""} body=${String(r.body).slice(0, 200)}`);
}

export const options = {
  scenarios: {
    creates: {
      executor: "ramping-arrival-rate",
      startRate: Math.max(1, Math.round(CREATE_RATE * 0.01)),
      timeUnit: "1s",
      stages: [
        { target: CREATE_RATE, duration: RAMP },
        { target: CREATE_RATE, duration: DURATION },
      ],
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
  if (!check(res, { "create is 201": (r) => r.status === 201 })) {
    createBad.add(1, { status: String(res.status) });
    logBad("create failed", res, `instance=${i + 1}`);
    return;
  }
  createdOk.add(1, { instance: String(i + 1) });

  const code = res.json("shortCode");
  const r2 = http.get(`${BASES[j]}/${code}`, {
    redirects: 0,
    tags: { name: "resolve_cross", instance: String(j + 1) },
    responseCallback: http.expectedStatuses(302),
  });
  const ok = r2.status === 302 && r2.headers["Location"] === longUrl;
  if (ok) crossOk.add(1);
  else {
    crossBad.add(1, { status: String(r2.status) });
    logBad("cross resolve wrong", r2, `code=${code} created_on=${i + 1} resolved_on=${j + 1} location=${r2.headers["Location"]}`);
  }
  check(r2, { "resolves to the same URL on the next instance": () => ok });
}
