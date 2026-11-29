# Runs inside an app container (busybox sh): once per second, the metrics run-bench.sh needs as
# "<epoch> app<N> <metric{labels}> <value>". Fed via stdin by run-bench.sh; INSTANCE is set there.
while :; do
  t=$(date +%s)
  wget -qO- http://localhost:8080/actuator/prometheus 2>/dev/null \
    | grep -E '^(links_cache_total|links_cache_lock_total|links_redirects_total|links_total|jvm_gc_pause_seconds_(count|sum)|hikaricp_connections_(active|pending)|process_cpu_usage|system_cpu_usage|jvm_threads_live_threads|tomcat_threads_(busy|current)_threads|tomcat_connections_current_connections)' \
    | sed "s/^/$t app${INSTANCE:-1} /"
  sleep 1
done
