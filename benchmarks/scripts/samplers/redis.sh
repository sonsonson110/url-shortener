# Runs inside the redis container: once per second, the number of keys and Redis's hit/miss
# counters, as "<epoch> redis <metric> <value>".
while :; do
  t=$(date +%s)
  echo "$t redis dbsize $(redis-cli DBSIZE)"
  redis-cli INFO stats | tr -d '\r' | grep -E '^keyspace_(hits|misses):' | sed "s/^/$t redis /; s/:/ /"
  sleep 1
done
