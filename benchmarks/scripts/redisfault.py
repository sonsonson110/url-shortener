#!/usr/bin/env python3
"""Analyse Redis failure runs (run-bench.sh with REDIS_FAULT and KEEP_RAW=1). Standard library only.

Usage: redisfault.py RUN_DIR [RUN_DIR ...]
       redisfault.py --series RUN_DIR     per-second series around the fault, as CSV on stdout

Windows, from the fault_start/fault_end epochs in events.txt:
  before        the 60 s before fault_start (the in-run baseline: same stack, Redis through Toxiproxy)
  during        fault_start .. fault_end
  after_30s     the first 30 s after fault_end
  after_rest    the rest of the measurement
Per window: true redirect percentiles from the raw k6 output, failed and dropped requests, and from the
per-second app samples the increase of links_cache_total by result (hit, miss, error), Postgres redirect
queries, and the highest busy Tomcat threads and pending Hikari connections seen.
Recovery (after fault_end):
  first_hit_s   seconds until the first sample in which cache hits increased again (the app is using
                Redis again); the app samples once per second, so +-1 s
  p99_back_s    seconds until the per-second redirect p99 is at or under 2x the before-window median and
                stays there for 5 consecutive seconds (None = not within the rest of the run)
  served_back_s seconds until the app again serves at least 95% of the before-window rate with the
                per-second p50 at or under 2x the before-window median, for 5 consecutive seconds
"""
import os
import statistics
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import k6raw  # noqa: E402
import summarize  # noqa: E402


def events(d):
    ev = {}
    p = os.path.join(d, "events.txt")
    for line in open(p) if os.path.exists(p) else []:
        parts = line.split()
        if len(parts) >= 2 and parts[1] in ("fault_start", "fault_end"):
            ev[parts[1]] = int(parts[0])
    return ev


def redirect_points(d, lo, hi):
    """Per-second redirect durations, failures and drops over [lo, hi]."""
    dur, failed, dropped = defaultdict(list), defaultdict(int), defaultdict(int)
    for t, kind, name, phase, value in k6raw.points(os.path.join(d, "raw.json.gz")):
        if t < lo or t > hi or name != "redirect":
            continue
        if kind == "d":
            dur[t].append(value)
        elif kind == "f":
            failed[t] += int(value)
        elif kind == "x":
            dropped[t] += int(value)
    return dur, failed, dropped


def app_series(d):
    """Per-second app counters: {epoch: {"hit": c, "miss": c, "error": c, "busy": g, "pending": g}}."""
    rows = defaultdict(dict)
    for (src, metric), pts in summarize.samples(d).items():
        name = metric.split("{")[0]
        key = None
        if name == "links_cache_total":
            key = summarize.label(metric, "result")
        elif name == "tomcat_threads_busy_threads":
            key = "busy"
        elif name == "hikaricp_connections_pending":
            key = "pending"
        elif src == "pg" and name == "redirect_calls":
            key = "pg"
        if key:
            for t, v in pts:
                rows[t][key] = rows[t].get(key, 0) + v
    return rows


def delta(rows, key, lo, hi):
    """Counter increase between the last sample at or before lo and the last at or before hi."""
    def last(t):
        ts = [s for s in rows if s <= t and key in rows[s]]
        return rows[max(ts)][key] if ts else None
    a, b = last(lo), last(hi)
    if a is None and b is None and any(key in r for r in rows.values()):
        return 0  # registered later in the run: nothing counted up to hi
    if a is None and b is not None:
        a = 0  # Micrometer registers a counter on its first increment: absent before means 0
    return round(b - a) if a is not None and b is not None else None


def analyse(d):
    e = summarize.env(d)
    ev = events(d)
    if "fault_start" not in ev or "fault_end" not in ev:
        return None
    fs, fe = ev["fault_start"], ev["fault_end"]
    end = int(e["measure_end"]) if str(e.get("measure_end", "")).isdigit() else fe + 120
    dur, failed, dropped = redirect_points(d, fs - 60, end)
    rows = app_series(d)
    windows = {"before": (fs - 60, fs - 1), "during": (fs, fe - 1), "after_30s": (fe, fe + 29),
               "after_rest": (fe + 30, end)}
    out = {"run": os.path.basename(d.rstrip("/")), "fault": e.get("redis_fault", "?").split()[0],
           "fault_s": fe - fs, "windows": {}}
    for w, (lo, hi) in windows.items():
        vals = [v for t in range(lo, hi + 1) for v in dur.get(t, [])]
        s = k6raw.summarize(vals, sum(failed.get(t, 0) for t in range(lo, hi + 1)),
                            sum(dropped.get(t, 0) for t in range(lo, hi + 1)), hi - lo + 1)
        for k in ("hit", "miss", "error", "pg"):
            s["cache_" + k if k != "pg" else "pg_queries"] = delta(rows, k, lo - 1, hi)
        s["max_busy_threads"] = max((rows[t].get("busy", 0) for t in rows if lo <= t <= hi), default=None)
        s["max_hikari_pending"] = max((rows[t].get("pending", 0) for t in rows if lo <= t <= hi), default=None)
        out["windows"][w] = s
    # recovery
    hit_ts = sorted(t for t in rows if "hit" in rows[t])
    out["first_hit_s"] = None
    for a, b in zip(hit_ts, hit_ts[1:]):
        if b >= fe and rows[b]["hit"] > rows[a]["hit"]:
            out["first_hit_s"] = b - fe
            break
    base = [k6raw.pct(sorted(dur[t]), 0.99) for t in range(fs - 60, fs) if dur.get(t)]
    out["p99_back_s"] = None
    if base:
        limit = 2 * statistics.median(base)
        ok = [(t, bool(dur.get(t)) and k6raw.pct(sorted(dur[t]), 0.99) <= limit) for t in range(fe, end + 1)]
        for i in range(len(ok) - 4):
            if all(x for _, x in ok[i:i + 5]):
                out["p99_back_s"] = ok[i][0] - fe
                break
    out["served_back_s"] = None
    p50s = [k6raw.pct(sorted(dur[t]), 0.5) for t in range(fs - 60, fs) if dur.get(t)]
    if p50s:
        rate = len([v for t in range(fs - 60, fs) for v in dur.get(t, [])]) / 60
        lim50 = 2 * statistics.median(p50s)
        ok = [len(dur.get(t, [])) >= 0.95 * rate and k6raw.pct(sorted(dur[t]), 0.5) <= lim50
              for t in range(fe, end + 1)]
        for i in range(len(ok) - 4):
            if all(ok[i:i + 5]):
                out["served_back_s"] = i
                break
    return out


def series(d):
    ev = events(d)
    fs, fe = ev["fault_start"], ev["fault_end"]
    dur, failed, dropped = redirect_points(d, fs - 30, fe + 60)
    rows = app_series(d)
    print("dt_from_fault_start_s,phase,requests,failed,dropped,p50_ms,p99_ms,max_ms,hit,miss,error,pg,busy,pending")
    prev = rows.get(fs - 31, {})
    for t in range(fs - 30, fe + 61):
        vals = sorted(dur.get(t, []))
        r = rows.get(t, {})
        def inc(k):
            return round(r[k] - prev[k]) if k in r and k in prev else ""
        phase = "before" if t < fs else ("during" if t < fe else "after")
        print(",".join(str(x) for x in [
            t - fs, phase, len(vals), failed.get(t, 0), dropped.get(t, 0),
            round(k6raw.pct(vals, 0.5), 2) if vals else "", round(k6raw.pct(vals, 0.99), 2) if vals else "",
            round(vals[-1], 1) if vals else "", inc("hit"), inc("miss"), inc("error"), inc("pg"),
            r.get("busy", ""), r.get("pending", "")]))
        if r:
            prev = r


def main(argv):
    if argv and argv[0] == "--series":
        series(argv[1])
        return
    cols = ["requests", "failed", "dropped", "req_per_s", "p50_ms", "p95_ms", "p99_ms", "max_ms",
            "cache_hit", "cache_miss", "cache_error", "pg_queries", "max_busy_threads", "max_hikari_pending"]
    print("run,fault,window," + ",".join(cols))
    rec = []
    for d in argv:
        r = analyse(d)
        if r is None:
            print(f"{d}: no fault_start/fault_end in events.txt", file=sys.stderr)
            continue
        for w, s in r["windows"].items():
            print(",".join([r["run"], r["fault"], w] + [str(s.get(c)) for c in cols]))
        rec.append(r)
    print()
    for r in rec:
        print(f"{r['run']} {r['fault']}: fault lasted {r['fault_s']} s; after it ended: first cache hit "
              f"after {r['first_hit_s']} s, full rate at baseline p50 after {r['served_back_s']} s, "
              f"p99 back within 2x baseline after {r['p99_back_s']} s")


if __name__ == "__main__":
    main(sys.argv[1:])
