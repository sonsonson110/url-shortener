"""Shared reader for k6 `--out json` output (plain or .gz). Standard library only.

Yields one tuple per data point we care about:
    (epoch_s, kind, name, phase, value)
kind:  "d" = http_req_duration (ms), "f" = http_req_failed (0/1), "x" = dropped_iterations (count)
name:  the request's `name` tag ("redirect", "create", ...); for dropped iterations, which carry no
       request tags, it is derived from the scenario name ("redirects" / "warmup_redirects" -> "redirect")
phase: the `phase` tag if the scenario set one ("warmup" / "measure"), else None
epoch_s: real Unix seconds (int). k6 writes local time with an offset ("...+07:00"); the offset is
       applied so these line up with `date +%s` samples taken by run-bench.sh.
"""
import calendar
import gzip
import json
import time

_cache = {}


def epoch(ts):
    # "2026-11-24T10:33:05.123456789+07:00" -> Unix seconds. Seconds resolution is enough.
    key = ts[:19] + ts[-6:]
    v = _cache.get(key)
    if v is None:
        local = calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))
        off = ts[-6:]
        if off[0] in "+-" and off[3] == ":":
            sign = 1 if off[0] == "+" else -1
            local -= sign * (int(off[1:3]) * 3600 + int(off[4:6]) * 60)
        elif ts.endswith("Z"):
            pass
        v = _cache[key] = local
    return v


def _name_from_scenario(scenario):
    if not scenario:
        return "?"
    s = scenario.split("_")[-1]  # "warmup_redirects" -> "redirects"
    return {"redirects": "redirect", "creates": "create"}.get(s, s)


def points(path):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt") as f:
        for line in f:
            # Cheap pre-filter: skip json parsing for metrics we do not need.
            if '"type":"Point"' not in line:
                continue
            if '"http_req_duration"' in line:
                kind = "d"
            elif '"http_req_failed"' in line:
                kind = "f"
            elif '"dropped_iterations"' in line:
                kind = "x"
            else:
                continue
            p = json.loads(line)
            data = p["data"]
            tags = data.get("tags") or {}
            name = tags.get("name") or _name_from_scenario(tags.get("scenario"))
            phase = tags.get("phase")
            if phase is None and (tags.get("scenario") or "").startswith("warmup"):
                phase = "warmup"
            yield epoch(data["time"]), kind, name, phase, data["value"]


def pct(sorted_vals, q):
    """Nearest-rank percentile of an already sorted list."""
    return sorted_vals[min(len(sorted_vals) - 1, int(q * len(sorted_vals)))]


def summarize(durations, failed, dropped, seconds):
    vals = sorted(durations)
    out = {"requests": len(vals), "failed": failed, "dropped": dropped,
           "seconds": seconds, "req_per_s": round(len(vals) / seconds, 1) if seconds else None}
    if vals:
        out.update({"p50_ms": round(pct(vals, 0.5), 3), "p95_ms": round(pct(vals, 0.95), 3),
                    "p99_ms": round(pct(vals, 0.99), 3), "max_ms": round(vals[-1], 3)})
    return out
