#!/bin/bash
set -euo pipefail
trap "exit 0" SIGINT SIGTERM

DATA=${PGBASEDIR:-/home/postgres}/pgsql-${PG_MAJOR:-18}/data
SOCKETS=${PGBASEDIR:-/home/postgres}/pgduck_socket_dir

mkdir -p "$DATA/base/pgsql_tmp"
sudo chown -R postgres:postgres "$DATA/base/pgsql_tmp"
sudo chmod 700 "$DATA/base/pgsql_tmp"

# Trust auth on every address: a local learning stack, never production.
printf '%s\n' "local all all trust" "host all all 0.0.0.0/0 trust" "host all all ::/0 trust" > "$DATA/pg_hba.conf"
cat >> "$DATA/postgresql.conf" <<CONF
listen_addresses = '*'
port = 5432
shared_preload_libraries = 'pg_extension_base,pg_cron'
cron.database_name = 'postgres'
pg_lake_iceberg.default_location_prefix = 's3://lake/pg_lake/'
pg_lake_engine.host = 'host=$SOCKETS port=5332'
CONF

pg_ctl -D "$DATA" start -l "$DATA/logfile"
psql -U postgres -v ON_ERROR_STOP=1 -c "CREATE EXTENSION IF NOT EXISTS pg_lake CASCADE"
sleep infinity
