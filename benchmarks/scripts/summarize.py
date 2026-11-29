#!/usr/bin/env python3
"""Summarize bench result folders written by run-bench.sh. Standard library only.

Usage:
  summarize.py RUN_DIR [RUN_DIR ...]          one line per run, then the median per group
  summarize.py --json RUN_DIR                 everything for one run as JSON

Per run, over the measured window only (measure_start..measure_end in env.txt):
  - redirect p50/p95/p99/max, requests, dropped, failed: true percentiles from measure-summary.json
    (older runs without it fall back to k6's summary.json)
  - counter deltas from samples.txt (per-second samples): cache hits/misses, lock outcomes, Postgres
    redirect queries; a counter that goes down was reset, and the new value counts as the increment
  - CPU averages per container from docker-stats.csv (samples inside the window)
  - burst: seconds from the start of the measurement until the first 10 s window whose redirect p50
    is under 2 ms (0 = no burst), and the number of 10 s windows with p99 > 100 ms
Groups are (version, cache_lock_enabled, warmup_shape, continuous).
"""
import csv
import json
import os
import re
import statistics
import sys
from collections import defaultdict


def env(d):
    out = {}
    for line in open(os.path.join(d, "env.txt")):
        for m in re.finditer(r'(\w+)=("[^"]*"|\S+)', line):
            out.setdefault(m.group(1), m.group(2).strip('"'))
    return out


def latency(d):
    p = os.path.join(d, "measure-summary.json")
    if os.path.exists(p):
        r = json.load(open(p))["by_name"].get("redirect", {})
        return {k: r.get(k) for k in ("requests", "dropped", "failed", "p50_ms", "p95_ms", "p99_ms", "max_ms")}
    m = json.load(open(os.path.join(d, "summary.json")))["metrics"]
    r = m["http_req_duration{name:redirect}"]
    return {"requests": r["count"], "dropped": m["dropped_iterations"]["count"], "failed": None,
            "p50_ms": r["med"], "p95_ms": r["p(95)"], "p99_ms": r["p(99)"], "max_ms": r["max"]}


def samples(d):
    """{(source, metric): [(t, value), ...]} sorted by time."""
    p = os.path.join(d, "samples.txt")
    series = defaultdict(list)
    if not os.path.exists(p):
        return series
    for line in open(p):
        parts = line.rstrip("\n").split(" ")
        if len(parts) < 4:
            continue
        t, src, value = parts[0], parts[1], parts[-1]
        metric = " ".join(parts[2:-1])
        try:
            series[(src, metric)].append((int(t), float(value)))
        except ValueError:
            continue
    for v in series.values():
        v.sort()
    return series


def increase(points, start, end):
    """Counter increase over (start, end], tolerant of resets."""
    total, prev = 0.0, None
    for t, v in points:
        if t > end:
            break
        if prev is not None and t > start:
            total += v - prev if v >= prev else v
        prev = v
    return total


def label(metric, key):
    m = re.search(key + r'="([^"]*)"', metric)
    return m.group(1) if m else None


def counters(series, start, end):
    out = defaultdict(float)
    for (src, metric), pts in series.items():
        name = metric.split("{")[0]
        if name == "links_cache_total":
            out["cache_" + (label(metric, "result") or "?")] += increase(pts, start, end)
        elif name == "links_cache_lock_total":
            out["lock_" + (label(metric, "outcome") or "?")] += increase(pts, start, end)
        elif src == "pg" and name == "redirect_calls":
            out["pg_redirect_queries"] += increase(pts, start, end)
    hit, miss = out.get("cache_hit", 0), out.get("cache_miss", 0)
    if hit + miss:
        out["hit_rate"] = round(hit / (hit + miss), 4)
    return {k: (round(v) if k != "hit_rate" else v) for k, v in out.items()}


def cpu(d, start, end):
    p = os.path.join(d, "docker-stats.csv")
    acc = defaultdict(list)
    if not os.path.exists(p):
        return {}
    for row in csv.reader(open(p)):
        t = int(row[0])
        if start <= t <= end:
            name = re.sub(r"_run_.*", "", row[1]).replace("urlshortener-bench", "").strip("-_")
            acc[name].append(float(row[2].rstrip("%")))
    out = {}
    for k, v in acc.items():
        m = re.fullmatch(r"(\w+)-(\d+)", k)
        if m and m.group(1) == "app":
            out[f"app{m.group(2)}"] = round(statistics.mean(v))  # one entry per instance
        else:
            out[m.group(1) if m else k] = round(statistics.mean(v))
    instances = [v for k, v in out.items() if re.fullmatch(r"app\d+", k)]
    if instances:
        out["app"] = sum(instances)  # all instances together, in % of one CPU
    return out


def burst(d, start):
    p = os.path.join(d, "timeseries.csv")
    rows = [r for r in csv.DictReader(open(p)) if r["name"] == "redirect" and r["p50_ms"]]
    if rows and "epoch_start" in rows[0] and start is not None:
        rows = [r for r in rows if int(r["epoch_start"]) >= start - 5]
        t0 = int(rows[0]["epoch_start"]) if rows else 0
        when = lambda r: int(r["epoch_start"]) - t0  # noqa: E731
    else:
        when = lambda r: int(r["t_start_s"])  # noqa: E731
    first_ok = next((when(r) for r in rows if float(r["p50_ms"]) < 2), None)
    slow = sum(float(r["p99_ms"]) > 100 for r in rows)
    return {"burst_s": first_ok, "windows": len(rows), "windows_p99_over_100ms": slow}


def run(d):
    e = env(d)
    start = int(e["measure_start"]) if e.get("measure_start", "None") != "None" else None
    end = int(e["measure_end"]) if e.get("measure_end", "None") != "None" else None
    out = {"dir": d.rstrip("/"), "version": e.get("version"), "lock": e.get("cache_lock_enabled"),
           "warmup_shape": e.get("warmup_shape", "step"), "continuous": e.get("continuous", "0"),
           "warmup_valid": e.get("warmup_valid"), "git_commit": e.get("git_commit", "")[:7],
           "git_dirty": e.get("git_dirty"), "tooling_dirty": e.get("tooling_dirty"), "rate": e.get("rate"),
           "latency": latency(d)}
    if start and end:
        out["counters"] = counters(samples(d), start, end)
        out["cpu"] = cpu(d, start, end)
    out.update(burst(d, start))
    return out


def fmt(x, nd=2):
    return "-" if x is None else (f"{x:.{nd}f}" if isinstance(x, float) else str(x))


def main(argv):
    if argv and argv[0] == "--json":
        print(json.dumps(run(argv[1]), indent=1))
        return
    runs = [run(d) for d in argv]
    print("run                         lock  warmup  cont valid   p50    p95     p99   dropped  hit   pg_q    burst_s  cpu(app/pg/redis)")
    groups = defaultdict(list)
    for r in runs:
        lat, c, u = r["latency"], r.get("counters", {}), r.get("cpu", {})
        print(f"{os.path.basename(r['dir']):27} {fmt(r['lock']):5} {r['warmup_shape']:7} {r['continuous']:4} "
              f"{fmt(r['warmup_valid']):5} {fmt(lat['p50_ms']):>6} {fmt(lat['p95_ms']):>6} {fmt(lat['p99_ms']):>7} "
              f"{fmt(lat['dropped']):>7} {fmt(c.get('hit_rate'),3):>5} {fmt(c.get('pg_redirect_queries')):>7} "
              f"{fmt(r['burst_s']):>7}  {u.get('app','-')}/{u.get('postgres','-')}/{u.get('redis','-')}")
        groups[(r["version"], r["lock"], r["warmup_shape"], r["continuous"])].append(r)
    print("\nmedian per group (range):")
    for g, rs in groups.items():
        def m(key):
            vals = [r["latency"][key] for r in rs if r["latency"].get(key) is not None]
            if not vals:
                return "-"
            return f"{statistics.median(vals):.2f} ({min(vals):.2f}-{max(vals):.2f})"
        print(f"  {g}: n={len(rs)} p50 {m('p50_ms')} p95 {m('p95_ms')} p99 {m('p99_ms')} dropped {m('dropped')}")


if __name__ == "__main__":
    main(sys.argv[1:])
