#!/usr/bin/env python3
"""Analyse cold-cache burst runs (run-bench.sh with FLUSH_AT and KEEP_RAW=1). Standard library only.

Usage: coldburst.py RUN_DIR [RUN_DIR ...]
       coldburst.py --series RUN_DIR      per-second series around each flush, as CSV on stdout

For each flush in events.txt, over [flush - 30 s, flush + 30 s]:
  pre_p99_ms     median of the per-second redirect p99 in the 30 s before the flush (the baseline)
  peak_p99_ms    highest per-second redirect p99 in the 30 s after the flush
  recovery_s     seconds after the flush until the per-second p99 is back at or under 2x the baseline
                 and stays there for 5 consecutive seconds (None = not within 30 s)
  dropped_30s    dropped redirect iterations in the 30 s after the flush
  loads_Ns       Postgres loads by the cache in the first N s (N = 10, 30): cache misses when the lock
                 is off; lock winners + waiters that timed out + lock-gone-empty when it is on
  keys_Ns        distinct keys stored in the first N s = growth of Redis DBSIZE (no key stored after the
                 flush can expire within 30 s, the TTL is 60 s)
  dup_Ns         duplicate loads = loads_Ns - keys_Ns (loads of a key that another request was already
                 loading or had just stored)
  dup_Ns_lo/_hi  bounds on dup_Ns from the DBSIZE reads before and after the counter scrape (samples
                 taken since the 2026-11-29 sampler change; older runs have only dup_Ns). The scrape can
                 take hundreds of ms when the app is slow, which made dup_Ns alone go negative
  scrape_ms_Ns   the longer of the two boundary samples' DBSIZE-to-DBSIZE times
  waited_hit_Ns, wait_timeout_Ns   lock outcomes in the first N s
loads/keys come from samplers/burst.sh, which reads both in the same iteration, so they share a
timestamp. Accuracy: one sample per second; a boundary sample can be up to ~0.1 s apart from the
moment it is labelled with, so dup_Ns carries an error of roughly (load rate x 0.1 s) at each end.
"""
import csv
import json
import os
import re
import statistics
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import k6raw  # noqa: E402
import summarize  # noqa: E402

LOAD_OUTCOMES = ("won", "wait_timeout", "lock_gone_empty", "interrupted", "error")


def per_second(raw, lo, hi):
    d = defaultdict(list)
    dropped = defaultdict(int)
    for t, kind, name, phase, value in k6raw.points(raw):
        if t < lo or t > hi or name != "redirect":
            continue
        if kind == "d":
            d[t].append(value)
        elif kind == "x":
            dropped[t] += int(value)
    out = {}
    for t in range(lo, hi + 1):
        vals = sorted(d.get(t, []))
        out[t] = {"n": len(vals), "dropped": dropped.get(t, 0),
                  "p50": k6raw.pct(vals, 0.5) if vals else None,
                  "p99": k6raw.pct(vals, 0.99) if vals else None}
    return out


def burst_series(d):
    """{epoch: {"dbsize": n, "miss": c, "hit": c, "won": c, ...}} from the burst sampler (cumulative)."""
    rows = defaultdict(dict)
    for line in open(os.path.join(d, "samples.txt")):
        parts = line.rstrip("\n").split(" ")
        if len(parts) < 4 or parts[1] != "burst":
            continue
        t, metric, value = int(parts[0]), " ".join(parts[2:-1]), parts[-1]
        try:
            v = float(value)
        except ValueError:
            continue
        if metric in ("dbsize", "dbsize_after", "scrape_ms"):
            rows[t][metric] = v
        else:
            key = summarize.label(metric, "result") or summarize.label(metric, "outcome")
            if key:
                rows[t][key] = rows[t].get(key, 0) + v
    return rows


def at(series, t):
    """Latest complete sample at or before t."""
    best = None
    for s in sorted(series):
        if s <= t and "dbsize" in series[s]:
            best = s
    return series.get(best, {}) if best is not None else {}


def first_after_flush(series, f):
    """(epoch, sample) of the first sample taken after the flush: DBSIZE has dropped below half of
    what it was just before. Loads and keys are both counted from this sample, so loads that happened
    between the flush and this sample are left out of both sides."""
    before = [series[t]["dbsize"] for t in sorted(series) if f - 5 <= t < f and "dbsize" in series[t]]
    ref = max(before) if before else None
    for t in sorted(series):
        if t >= f - 1 and "dbsize" in series[t] and ref and series[t]["dbsize"] < ref / 2:
            return t, series[t]
    return None, {}


def loads(sample, lock_on):
    if lock_on:
        return sum(sample.get(k, 0) for k in LOAD_OUTCOMES)
    return sample.get("miss", 0)


def analyse(d):
    e = summarize.env(d)
    lock_on = e.get("cache_lock_enabled") == "true"
    raw = os.path.join(d, "raw.json.gz")
    flushes = [int(l.split()[0]) for l in open(os.path.join(d, "events.txt")) if "flush" in l]
    end = int(e["measure_end"]) if e.get("measure_end", "None").isdigit() else None
    bs = burst_series(d)
    events = []
    for i, f in enumerate(flushes):
        nxt = flushes[i + 1] if i + 1 < len(flushes) else None
        sec = per_second(raw, f - 30, f + 30)
        pre = [sec[t]["p99"] for t in range(f - 30, f) if sec[t]["p99"] is not None]
        base = statistics.median(pre) if pre else None
        post = [(t - f, sec[t]["p99"]) for t in range(f, f + 31)]
        peak = max((p for _, p in post if p is not None), default=None)
        recovery = None
        if base:
            ok = [(dt, p is not None and p <= 2 * base) for dt, p in post]
            for i in range(len(ok) - 4):
                if all(x for _, x in ok[i:i + 5]):
                    recovery = ok[i][0]
                    break
        ev = {"run": os.path.basename(d.rstrip("/")), "lock": lock_on, "flush_epoch": f,
              "pre_p99_ms": round(base, 2) if base else None, "peak_p99_ms": round(peak, 1) if peak else None,
              "recovery_s": recovery, "dropped_30s": sum(sec[t]["dropped"] for t in range(f, f + 31))}
        t0, s0 = first_after_flush(bs, f)
        ev["first_sample_after_flush_s"] = (t0 - f) if t0 is not None else None
        for n in (10, 30):
            s1 = at(bs, f + n) if s0 else {}
            if not s0 or not s1 or (nxt is not None and nxt <= f + n) or (end and f + n > end):
                # the window must end before the next flush and inside the measurement
                ev[f"loads_{n}s"] = ev[f"keys_{n}s"] = ev[f"dup_{n}s"] = None
                continue
            ld = loads(s1, lock_on) - loads(s0, lock_on)
            keys = s1["dbsize"] - s0["dbsize"]
            ev[f"loads_{n}s"] = round(ld)
            ev[f"keys_{n}s"] = round(keys)
            ev[f"dup_{n}s"] = round(ld - keys)
            if "dbsize_after" in s0 and "dbsize_after" in s1:
                # The counters were read between the two DBSIZE reads of a sample, and the key count only
                # grows after a flush, so the keys at the counter reads lie in [before, after].
                ev[f"dup_{n}s_lo"] = round(ld - (s1["dbsize_after"] - s0["dbsize"]))
                ev[f"dup_{n}s_hi"] = round(ld - (s1["dbsize"] - s0["dbsize_after"]))
                ev[f"scrape_ms_{n}s"] = round(max(s0.get("scrape_ms", 0), s1.get("scrape_ms", 0)))
            ev[f"waited_hit_{n}s"] = round(s1.get("waited_hit", 0) - s0.get("waited_hit", 0))
            ev[f"wait_timeout_{n}s"] = round(s1.get("wait_timeout", 0) - s0.get("wait_timeout", 0))
        events.append(ev)
    return events


def series(d):
    raw = os.path.join(d, "raw.json.gz")
    flushes = [int(l.split()[0]) for l in open(os.path.join(d, "events.txt")) if "flush" in l]
    bs = burst_series(d)
    w = csv.writer(sys.stdout)
    w.writerow(["flush_epoch", "dt_s", "requests", "dropped", "p50_ms", "p99_ms", "dbsize", "miss", "hit",
                "won", "waited_hit", "wait_timeout"])
    for f in flushes:
        sec = per_second(raw, f - 10, f + 30)
        for t in range(f - 10, f + 31):
            s = bs.get(t, {})
            w.writerow([f, t - f, sec[t]["n"], sec[t]["dropped"], sec[t]["p50"], sec[t]["p99"], s.get("dbsize"),
                        s.get("miss"), s.get("hit"), s.get("won"), s.get("waited_hit"), s.get("wait_timeout")])


def main(argv):
    if argv and argv[0] == "--series":
        series(argv[1])
        return
    allev = []
    for d in argv:
        allev += analyse(d)
    cols = ["run", "lock", "pre_p99_ms", "peak_p99_ms", "recovery_s", "dropped_30s", "loads_10s", "keys_10s",
            "dup_10s", "dup_10s_lo", "dup_10s_hi", "scrape_ms_10s", "waited_hit_10s", "wait_timeout_10s", "loads_30s", "keys_30s", "dup_30s"]
    print(",".join(cols))
    for ev in allev:
        print(",".join(str(ev.get(c)) for c in cols))
    print()
    for lock in (False, True):
        evs = [e for e in allev if e["lock"] == lock]
        if not evs:
            continue
        def med(k):
            v = [e[k] for e in evs if e.get(k) is not None]
            return f"{statistics.median(v):g} ({min(v):g}-{max(v):g})" if v else "-"
        print(f"lock={'on' if lock else 'off'} events={len(evs)}: peak_p99 {med('peak_p99_ms')} ms, "
              f"recovery {med('recovery_s')} s, dropped {med('dropped_30s')}, loads_10s {med('loads_10s')}, "
              f"keys_10s {med('keys_10s')}, dup_10s {med('dup_10s')} [lo {med('dup_10s_lo')}, hi {med('dup_10s_hi')}], dup_30s {med('dup_30s')}")


if __name__ == "__main__":
    main(sys.argv[1:])
