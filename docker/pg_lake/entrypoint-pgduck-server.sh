#!/bin/bash
set -euo pipefail
trap "exit 0" SIGINT SIGTERM

BASE=${PGBASEDIR:-/home/postgres}
TMP=$BASE/pgsql-${PG_MAJOR:-18}/data/base/pgsql_tmp

mkdir -p "$BASE/pgduck_socket_dir" "$TMP"
sudo chown -R postgres:postgres "$BASE/pgduck_socket_dir" "$TMP"
sudo chmod 700 "$BASE/pgduck_socket_dir" "$TMP"

exec pgduck_server \
  --cache_dir "$BASE/cache" \
  --unix_socket_directory "$BASE/pgduck_socket_dir" \
  --unix_socket_group postgres \
  --port 5332 \
  --memory_limit "${PGDUCK_MEMORY_LIMIT:-2GB}" \
  --init_file_path /init-pgduck-server.sql
