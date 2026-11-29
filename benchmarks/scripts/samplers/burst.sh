# Runs inside the redis container for the cold-burst experiment (FLUSH_AT). Once per second, in ONE
# iteration: Redis DBSIZE and the app's cache/lock counters (fetched over the network from app:8080),
# so the two can be subtracted without the up-to-1 s skew between separate sampler loops.
# Lines: "<epoch> burst <metric> <value>".
while :; do
  t=$(date +%s)
  echo "$t burst dbsize $(redis-cli DBSIZE)"
  wget -qO- http://app:8080/actuator/prometheus 2>/dev/null \
    | grep -E '^(links_cache_total|links_cache_lock_total)' \
    | sed "s/^/$t burst /"
  sleep 1
done
