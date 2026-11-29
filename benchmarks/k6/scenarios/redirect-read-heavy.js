/**
 * k6 scenario: redirect-read-heavy
 *
 * Workload: ~100:1 redirects to creates, Zipf(s=1) key popularity over SEED_ROWS seeded links,
 * open-model load (arrival-rate executors) so slow responses cannot throttle the offered load
 * (avoids coordinated omission).
 *
 * MODE (env):
 *   measure    constant rate for DURATION (default)
 *   saturation ramps the rate up to find the knee; pick the measure RATE at ~70% of it
 *   warmup     ramp from RATE*WARMUP_START (default 1%) to RATE over WARMUP_RAMP, then hold RATE for
 *              WARMUP_HOLD (a warm-up a just-started JVM can follow; the old one started at the full rate)
 *   phased     warm-up (as `warmup`) and measurement (RATE for DURATION) in ONE k6 process, with no
 *              pause and the same VUs/connections in between. Requests are tagged phase=warmup or
 *              phase=measure by elapsed time; analysis uses only phase=measure.
 *
 * Other env: BASE_URL, RATE (redirects/s), DURATION (measure only), SEED_ROWS (must match
 * benchmarks/scripts/seed.sql), WARMUP_RAMP / WARMUP_HOLD (warmup and phased modes).
 * run-bench.sh runs this file for the warm-up and the measurement (see WARMUP_SHAPE, CONTINUOUS there).
 * Run via: make bench VERSION=v0-naive  (see benchmarks/scripts/run-bench.sh)
 */

import http from "k6/http";
import { check } from "k6";
import exec from "k6/execution";

const BASE_URL = __ENV.BASE_URL || "http://localhost:8080";
// Several app instances: BASE_URLS="http://a:8080,http://b:8080". Each request goes to the next one
// (client-side round robin per VU, no load balancer). Requests are tagged with the instance index.
const BASES = (__ENV.BASE_URLS || BASE_URL).split(",").map((s) => s.trim()).filter((s) => s);
let rr = 0;
function nextBase() {
  const i = (rr++ + __VU) % BASES.length;
  return [BASES[i], String(i + 1)];
}
const MODE = __ENV.MODE || "measure";
const RATE = parseInt(__ENV.RATE || "500", 10);
const SEED_ROWS = parseInt(__ENV.SEED_ROWS || "10000000", 10);
const DURATION = __ENV.DURATION || "5m";
const WARMUP_RAMP = __ENV.WARMUP_RAMP || "60s";
const WARMUP_HOLD = __ENV.WARMUP_HOLD || "60s";
// Warm-up start rate as a fraction of RATE. A just-started JVM cannot serve even RATE/10 = 250 req/s
// (diagnosis runs of 2026-11-29: CPU at its cap and 1 s latency from the first second), so start low.
const WARMUP_START = parseFloat(__ENV.WARMUP_START || "0.01");
const WRITE_DIVISOR = 100; // 100:1 read:write

function seconds(d) {
  const m = /^(\d+)(s|m)$/.exec(d);
  if (!m) throw new Error(`duration must look like 90s or 2m, got ${d}`);
  return parseInt(m[1], 10) * (m[2] === "m" ? 60 : 1);
}
// phased mode: requests sent after this many ms from the scenario start belong to the measurement.
const WARMUP_MS = (seconds(WARMUP_RAMP) + seconds(WARMUP_HOLD)) * 1000;

// ─── Key distribution ─────────────────────────────────────────────────────────
// Zipf with s=1: P(rank=k) ~ 1/k, so CDF ~ ln(k)/ln(N) and rank = floor(N^u) for u~U(0,1).
// Ranks are then scattered over ids with a bijection (multiplier coprime with SEED_ROWS) so
// the hot keys are not physically adjacent rows, which would flatter the database.
const SCATTER = 1000003;
function gcd(a, b) {
  return b === 0 ? a : gcd(b, a % b);
}
if (gcd(SCATTER, SEED_ROWS) !== 1) {
  throw new Error(`SEED_ROWS=${SEED_ROWS} must be coprime with ${SCATTER} (1000003 is prime, so avoid multiples of it)`);
}

const ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ";
function base62(n) {
  if (n === 0) return "0";
  let s = "";
  while (n > 0) {
    s = ALPHABET[n % 62] + s;
    n = Math.floor(n / 62);
  }
  return s;
}

// mulberry32: small seedable PRNG, one stream per VU (k6's Math.random cannot be seeded).
// Streams are deterministic per VU; which VU serves which request is not.
let rng = null;
function rand() {
  if (rng === null) {
    let a = (0x9e3779b9 ^ (__VU * 2654435761)) >>> 0;
    rng = () => {
      a = (a + 0x6d2b79f5) >>> 0;
      let t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  return rng();
}

function zipfCode() {
  const rank = Math.min(SEED_ROWS, Math.floor(Math.pow(SEED_ROWS, rand()))); // 1..N
  const id = ((rank * SCATTER) % SEED_ROWS) + 1; // 1..N, bijective
  return base62(id);
}

// ─── Load shape ───────────────────────────────────────────────────────────────
function constant(rate, duration, exec, vus, maxVus) {
  return {
    executor: "constant-arrival-rate",
    rate,
    timeUnit: "1s",
    duration,
    preAllocatedVUs: vus,
    maxVUs: maxVus,
    exec,
  };
}

function ramp(peak, exec, vus, maxVus) {
  const steps = 10; // linear ramp to peak, 30s per step
  const stages = [];
  for (let i = 1; i <= steps; i++) {
    stages.push({ target: Math.max(1, Math.round((peak * i) / steps)), duration: "30s" });
  }
  return { executor: "ramping-arrival-rate", startRate: 1, timeUnit: "1s", stages, preAllocatedVUs: vus, maxVUs: maxVus, exec };
}

// Ramp from a tenth of the rate to the full rate, hold it, and in phased mode keep holding for the
// measurement. One scenario per endpoint, so the VUs and their connections carry over unchanged.
function warm(rate, exec, vus, maxVus, measureDuration) {
  const stages = [
    { target: rate, duration: WARMUP_RAMP },
    { target: rate, duration: WARMUP_HOLD },
  ];
  if (measureDuration) stages.push({ target: rate, duration: measureDuration });
  return {
    executor: "ramping-arrival-rate",
    startRate: Math.max(1, Math.round(rate * WARMUP_START)),
    timeUnit: "1s",
    stages,
    preAllocatedVUs: vus,
    maxVUs: maxVus,
    exec,
  };
}

function scenarios() {
  const createRate = Math.max(1, Math.round(RATE / WRITE_DIVISOR));
  if (MODE === "saturation") {
    // RATE is the peak of the ramp here.
    return { redirects: ramp(RATE, "redirect", 100, 1000), creates: ramp(createRate, "create", 10, 100) };
  }
  if (MODE === "warmup") {
    return { redirects: warm(RATE, "redirect", 100, 1000), creates: warm(createRate, "create", 10, 100) };
  }
  if (MODE === "phased") {
    return {
      redirects: warm(RATE, "redirect", 100, 1000, DURATION),
      creates: warm(createRate, "create", 10, 100, DURATION),
    };
  }
  return {
    redirects: constant(RATE, DURATION, "redirect", 100, 1000),
    creates: constant(createRate, DURATION, "create", 10, 100),
  };
}

export const options = {
  scenarios: scenarios(),
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max", "count"],
  thresholds: {
    // Thresholds only gate the exit code; the baseline just records what it gets. The empty-ish
    // bounds exist so k6 reports per-endpoint sub-metrics in the summary.
    "http_req_duration{name:redirect}": ["p(99)<60000"],
    "http_req_duration{name:create}": ["p(99)<60000"],
    "http_req_failed{name:redirect}": ["rate<1"],
    "http_req_failed{name:create}": ["rate<1"],
    dropped_iterations: ["count>=0"],
    // phased mode: the same sub-metrics for the measured part only.
    ...(MODE === "phased"
      ? {
          "http_req_duration{name:redirect,phase:measure}": ["p(99)<60000"],
          "http_req_duration{name:create,phase:measure}": ["p(99)<60000"],
          "http_req_failed{name:redirect,phase:measure}": ["rate<1"],
          "http_req_failed{name:create,phase:measure}": ["rate<1"],
        }
      : {}),
  },
};

// Tags for one request: its endpoint name, plus its phase in phased mode.
function tagsFor(name, instance) {
  const tags = { name };
  if (BASES.length > 1) tags.instance = instance;
  if (MODE === "phased") {
    const elapsed = Date.now() - exec.scenario.startTime;
    tags.phase = elapsed >= WARMUP_MS ? "measure" : "warmup";
  }
  return tags;
}

// ─── Scenarios ────────────────────────────────────────────────────────────────
export function redirect() {
  const [base, instance] = nextBase();
  const res = http.get(`${base}/${zipfCode()}`, {
    redirects: 0, // measure the redirect response, not the destination
    tags: tagsFor("redirect", instance),
    responseCallback: http.expectedStatuses(302),
  });
  check(res, { "redirect is 302": (r) => r.status === 302 });
}

export function create() {
  const [base, instance] = nextBase();
  const res = http.post(
    `${base}/api/v1/links`,
    JSON.stringify({ longUrl: `https://example.com/article/${__VU}-${__ITER}-${Date.now()}` }),
    {
      headers: { "Content-Type": "application/json" },
      tags: tagsFor("create", instance),
      responseCallback: http.expectedStatuses(201),
    }
  );
  check(res, { "create is 201": (r) => r.status === 201 });
}
