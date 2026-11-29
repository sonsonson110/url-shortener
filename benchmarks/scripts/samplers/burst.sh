# Runs inside the redis container for the cold-burst experiment (FLUSH_AT). Once per second, in ONE
# iteration: Redis DBSIZE, the app's cache/lock counters (fetched over the network from app:8080), and
# DBSIZE again. The counters are read at some moment between the two DBSIZE reads, so coldburst.py
# can bound the skew between keys and counters instead of assuming it is zero (with a slow database the
# app answers the scrape slowly, and a single DBSIZE read before it gave negative duplicate counts).
# scrape_ms is the time between the two DBSIZE reads (from /proc/uptime, 10 ms resolution; busybox date
# has no sub-second format).
# Lines: "<epoch> burst <metric> <value>"; metrics dbsize (before), dbsize_after, scrape_ms, counters.
up_ms() { awk '{printf "%d", $1 * 1000}' /proc/uptime; }
while :; do
  t=$(date +%s)
  a=$(up_ms)
  echo "$t burst dbsize $(redis-cli DBSIZE)"
  wget -qO- http://app:8080/actuator/prometheus 2>/dev/null \
    | grep -E '^(links_cache_total|links_cache_lock_total)' \
    | sed "s/^/$t burst /"
  echo "$t burst dbsize_after $(redis-cli DBSIZE)"
  echo "$t burst scrape_ms $(( $(up_ms) - a ))"
  sleep 1
done
