# Runs inside the postgres container: once per second, the cumulative call count of the redirect
# lookup ("select l1_0... where short_code = ?") from pg_stat_statements, as "<epoch> pg redirect_calls <n>".
while :; do
  t=$(date +%s)
  n=$(psql -U urlshortener -d urlshortener -Atc "SELECT coalesce(sum(calls),0) FROM pg_stat_statements WHERE query LIKE 'select l1_0%'" 2>/dev/null)
  echo "$t pg redirect_calls ${n:-NaN}"
  sleep 1
done
