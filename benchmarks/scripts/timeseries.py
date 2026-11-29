#!/usr/bin/env python3
"""Per-bucket latency rows and true-percentile window summaries from k6 `--out json` output.

Usage:
  timeseries.py RAW.json.gz OUT.csv [BUCKET_SECONDS=10]
      One row per (bucket, endpoint): requests, req/s, p50/p95/p99/max latency (ms), failed,
      dropped, plus the bucket's start as Unix seconds (epoch_start). t_start_s counts from the
      first point. In a saturation ramp the knee is where p99 jumps or dropped starts climbing.

  timeseries.py window RAW.json.gz [--phase P] [--from EPOCH] [--to EPOCH] [--last SECONDS]
      Prints JSON with true (nearest-rank) percentiles per endpoint over the selected points:
      only points tagged phase=P, between --from and --to (Unix seconds, inclusive start,
      exclusive end), or only the last N seconds of the selection. Used for the measured window
      of a phased run and for the warm-up validity gate.

Only the standard library is used.
"""
import argparse
import csv
import json
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import k6raw  # noqa: E402


def timeseries(raw, out, bucket_s):
    durations = defaultdict(list)   # (bucket, name) -> [ms]
    failed = defaultdict(int)
    dropped = defaultdict(int)
    t0 = None
    for t, kind, name, _phase, value in k6raw.points(raw):
        if t0 is None:
            t0 = t
        b = ((t - t0) // bucket_s) * bucket_s
        if kind == "d":
            durations[(b, name)].append(value)
        elif kind == "f":
            failed[(b, name)] += int(value)
        else:
            dropped[(b, name)] += int(value)

    keys = sorted(set(durations) | set(dropped))
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t_start_s", "name", "requests", "req_per_s", "p50_ms", "p95_ms", "p99_ms",
                    "max_ms", "failed", "dropped", "epoch_start"])
        for k in keys:
            vals = sorted(durations.get(k, []))
            if vals:
                row = [len(vals), round(len(vals) / bucket_s, 1),
                       *(round(k6raw.pct(vals, q), 2) for q in (0.5, 0.95, 0.99)), round(vals[-1], 2)]
            else:
                row = [0, 0, "", "", "", ""]
            w.writerow([k[0], k[1], *row, failed.get(k, 0), dropped.get(k, 0), (t0 or 0) + k[0]])
    print(f"timeseries: {len(keys)} rows -> {out}")


def window(raw, phase=None, t_from=None, t_to=None, last=None):
    pts = []
    for t, kind, name, ph, value in k6raw.points(raw):
        if phase is not None and kind != "x" and ph != phase:
            continue
        if t_from is not None and t < t_from:
            continue
        if t_to is not None and t >= t_to:
            continue
        pts.append((t, kind, name, ph, value))
    if phase is not None:
        # Dropped iterations carry no phase tag in a single-scenario run; keep the ones inside the
        # time span of the phase's own request points.
        req_t = [p[0] for p in pts if p[1] != "x"]
        if req_t:
            lo, hi = min(req_t), max(req_t)
            pts = [p for p in pts if p[1] != "x" or (lo <= p[0] <= hi and (p[3] in (None, phase)))]
    if last is not None and pts:
        end = max(p[0] for p in pts)
        pts = [p for p in pts if p[0] > end - last]
    if not pts:
        return {"start": None, "end": None, "by_name": {}}
    start, end = min(p[0] for p in pts), max(p[0] for p in pts)
    seconds = end - start + 1
    by = defaultdict(lambda: {"d": [], "f": 0, "x": 0})
    for _t, kind, name, _ph, value in pts:
        if kind == "d":
            by[name]["d"].append(value)
        elif kind == "f":
            by[name]["f"] += int(value)
        else:
            by[name]["x"] += int(value)
    return {"start": start, "end": end,
            "by_name": {n: k6raw.summarize(v["d"], v["f"], v["x"], seconds) for n, v in by.items()}}


def main(argv):
    if argv and argv[0] == "window":
        ap = argparse.ArgumentParser(prog="timeseries.py window")
        ap.add_argument("raw")
        ap.add_argument("--phase")
        ap.add_argument("--from", dest="t_from", type=int)
        ap.add_argument("--to", dest="t_to", type=int)
        ap.add_argument("--last", type=int)
        a = ap.parse_args(argv[1:])
        print(json.dumps(window(a.raw, a.phase, a.t_from, a.t_to, a.last), indent=1))
        return
    if len(argv) < 2:
        print(__doc__)
        sys.exit(2)
    timeseries(argv[0], argv[1], int(argv[2]) if len(argv) > 2 else 10)


if __name__ == "__main__":
    main(sys.argv[1:])
