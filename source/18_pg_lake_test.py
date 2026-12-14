"""pg_lake.

pg_lake makes Iceberg a kind of Postgres table. CREATE TABLE ... USING iceberg
makes a foreign table on the server pg_lake_iceberg. Its rows are Parquet files
under s3://lake/pg_lake/postgres/<schema>/<table>/<oid>/, and Postgres keeps no
heap pages for it.

DuckDB does not run inside Postgres here, as it did in chapter 08. Postgres
runs one process per connection; DuckDB runs many threads in one process. So
pg_lake hands work to pgduck_server, its own process, which speaks the Postgres
wire protocol on a Unix socket (pg_lake_engine.host) and holds the S3 secret.
EXPLAIN shows Custom Scan (Query Pushdown), Engine: DuckDB when DuckDB runs the
whole query. If the query also reads a heap table, Postgres runs it and DuckDB
only scans the lake table.

Postgres is the catalog (chapter 11). A write puts Parquet in the bucket at
once. At COMMIT, pg_lake writes a new metadata file and moves the pointer in
iceberg_tables, in the same Postgres transaction. So one transaction can change
a heap table and an Iceberg table, and a ROLLBACK undoes both. A rolled-back
write's Parquet stays in the bucket, in no snapshot, listed in
lake_engine.in_progress_files until VACUUM or flush_in_progress_queue() deletes
it. Other engines read the table from its metadata file; only pg_lake writes it.

Each write adds files (chapter 13). Outside a transaction block, VACUUM
compacts small files once a group has five, and expires old snapshots.

Read more:
https://github.com/Snowflake-Labs/pg_lake/blob/v3.7.4/README.md#architecture
https://github.com/Snowflake-Labs/pg_lake/blob/v3.7.4/docs/iceberg-catalogs.md#the-postgresql-catalog
https://github.com/Snowflake-Labs/pg_lake/blob/v3.7.4/docs/iceberg-maintenance.md#the-deletion-queue
"""

import re
import subprocess

import psycopg
import pytest

from conftest import __
from stack import LAKE_DSN, ROOT
from stack.fixtures import duckdb_connection

PGDUCK_SOCKET = "/home/postgres/pgduck_socket_dir"


def pgduck(sql):
    """Run SQL on pgduck_server itself, with psql inside its container."""
    result = subprocess.run(
        [
            "docker", "compose", "exec", "-T", "lake-pgduck",
            "psql", "-X", "-A", "-t", "-p", "5332", "-h", PGDUCK_SOCKET, "-c", sql,
        ],
        cwd=ROOT, capture_output=True, text=True, check=True,
    )
    return result.stdout.strip().splitlines()


def make_events(conn, table, using="iceberg", rows=1000):
    """rows events, one a minute from 1 January 2026, with ids from 1. Autovacuum is off, so
    the files stay as the koan wrote them."""
    options = " WITH (autovacuum_enabled = 'false')" if using == "iceberg" else ""
    method = f" USING {using}" if using else ""
    conn.execute(
        f"CREATE TABLE {table} (id bigint, happened_at timestamptz, device int)"
        f"{method}{options}"
    )
    conn.execute(
        f"INSERT INTO {table} SELECT i, timestamptz '2026-01-01 00:00+00' + i * interval "
        f"'1 minute', i % 10 FROM generate_series(1, {rows}) i"
    )


def location(conn, table):
    (where,) = conn.execute(
        "SELECT option_value FROM pg_foreign_table t, pg_options_to_table(t.ftoptions) "
        "WHERE t.ftrelid = %s::regclass AND option_name = 'location'",
        [table],
    ).fetchone()
    return where


def files(conn, table):
    """Every object under the table's folder, relative to it, sorted."""
    folder = location(conn, table)
    return [
        path[len(folder) + 1:]
        for (path,) in conn.execute(
            "SELECT path FROM lake_file.list(%s) ORDER BY path", [f"{folder}/**"]
        )
    ]


def kinds(paths):
    """How many files of each kind: parquet, metadata.json, avro."""
    found = {}
    for path in paths:
        kind = "metadata.json" if path.endswith(".metadata.json") else path.rsplit(".", 1)[-1]
        found = {**found, kind: found.get(kind, 0) + 1}
    return found


def pointer(conn, table):
    (where,) = conn.execute(
        "SELECT metadata_location FROM iceberg_tables "
        "WHERE table_namespace = 'c18' AND table_name = %s",
        [table],
    ).fetchone()
    return where


def plan(conn, query, verbose=False):
    options = "VERBOSE, COSTS OFF" if verbose else "COSTS OFF"
    return [line for (line,) in conn.execute(f"EXPLAIN ({options}) {query}")]


def data_files(conn, table):
    (count,) = conn.execute(
        "SELECT count(*) FROM iceberg_tables, lake_iceberg.files(metadata_location) "
        "WHERE table_namespace = 'c18' AND table_name = %s AND content = 'DATA'",
        [table],
    ).fetchone()
    return count


def test_an_iceberg_table_is_a_foreign_table(lake_pg):
    """USING iceberg asks pg_lake for the table. What kind of relation does pg_class record
    (r is a heap table, f a foreign table), on which server, and how many bytes of heap does
    it take after 1,000 rows?"""
    make_events(lake_pg, "kind")
    (relkind, server) = lake_pg.execute(
        "SELECT c.relkind::text, s.srvname::text FROM pg_class c "
        "JOIN pg_foreign_table t ON t.ftrelid = c.oid "
        "JOIN pg_foreign_server s ON s.oid = t.ftserver WHERE c.oid = 'kind'::regclass"
    ).fetchone()
    (heap_bytes,) = lake_pg.execute("SELECT pg_total_relation_size('kind')").fetchone()
    assert relkind == _a("f")
    assert server == _a("pg_lake_iceberg")
    assert heap_bytes == _a(0)


def test_the_files_land_under_the_prefix(lake_pg):
    """The table's folder is the prefix, then the database, schema, table name and the
    table's oid. CREATE writes one metadata file, the INSERT a data file, a manifest, a
    manifest list and a second metadata file. Count them by kind."""
    make_events(lake_pg, "landed")
    (oid,) = lake_pg.execute("SELECT 'landed'::regclass::oid").fetchone()
    assert location(lake_pg, "landed") == _a(f"s3://lake/pg_lake/postgres/c18/landed/{oid}")
    assert kinds(files(lake_pg, "landed")) == _a({"parquet": 1, "metadata.json": 2, "avro": 2})


def test_duckdb_runs_in_its_own_process(lake_pg):
    """Postgres reaches DuckDB through pg_lake_engine.host: a Unix socket and port 5332. Ask
    pgduck_server for its version, as a learner with psql would. Two Postgres connections are
    two processes; check their pids."""
    (host,) = lake_pg.execute("SELECT current_setting('pg_lake_engine.host')").fetchone()
    (duckdb_version,) = pgduck("SELECT version()")
    (mine,) = lake_pg.execute("SELECT pg_backend_pid()").fetchone()
    with psycopg.connect(LAKE_DSN) as other:
        (theirs,) = other.execute("SELECT pg_backend_pid()").fetchone()
    assert host == _a("host=/home/postgres/pgduck_socket_dir port=5332")
    assert duckdb_version == _a("v1.5.6")
    assert (mine == theirs) is _a(False)


def test_pgduck_server_holds_the_secret(lake_pg):
    """In chapter 08 Postgres kept the S3 secret as a SERVER and a USER MAPPING. Here DuckDB
    keeps it: pgduck_server reads an init file with CREATE SECRET when it starts. Which secret
    covers the bucket? Postgres itself has no S3 server."""
    secrets = pgduck(
        "SELECT name FROM duckdb_secrets() WHERE scope::text LIKE '%s3://lake%' ORDER BY name"
    )
    (s3_servers,) = lake_pg.execute(
        "SELECT count(*) FROM pg_foreign_server WHERE srvtype = 's3'"
    ).fetchone()
    assert secrets == _a(["lake"])
    assert s3_servers == _a(0)


def test_explain_shows_query_pushdown(lake_pg):
    """The same count on an Iceberg table and on a heap table with the same rows. What is
    the top node of each plan, which engine runs the first, and where does its filter go?"""
    make_events(lake_pg, "pushed")
    make_events(lake_pg, "heaped", using=None)
    query = "SELECT count(*) FROM {} WHERE device = 3"
    lake_plan = plan(lake_pg, query.format("pushed"))
    heap_plan = plan(lake_pg, query.format("heaped"))
    assert lake_plan[0] == _a("Custom Scan (Query Pushdown)")
    assert lake_plan[1].strip() == _a("Engine: DuckDB")
    assert any(line.strip() == _a("Filters: device=3") for line in lake_plan)
    assert heap_plan[0] == _a("Aggregate")


def test_a_mixed_query_hands_duckdb_only_the_scan(lake_pg):
    """Join the Iceberg table to a heap table. Postgres now runs the join, and DuckDB only
    reads the lake table. What does EXPLAIN call DuckDB's node now?"""
    make_events(lake_pg, "scanned")
    lake_pg.execute("CREATE TABLE names (device int PRIMARY KEY, name text)")
    lake_pg.execute("INSERT INTO names VALUES (3, 'pump')")
    lines = plan(
        lake_pg, "SELECT n.name, count(*) FROM scanned s JOIN names n USING (device) GROUP BY 1"
    )
    duck_nodes = [line.strip().removeprefix("->  ") for line in lines if "Engine: DuckDB" in line]
    scans = [line.strip().removeprefix("->  ") for line in lines if " on scanned" in line]
    assert lines[0].startswith("Custom Scan") is _a(False)
    assert duck_nodes == ["Engine: DuckDB"]
    assert scans == [_a("Foreign Scan on scanned s")]


def test_bounds_let_duckdb_skip_files(lake_pg):
    """Two inserts make two data files: ids 1 to 1,000, then 1,001 to 2,000. The manifest
    keeps each file's bounds (chapter 10). EXPLAIN VERBOSE counts the files a query opens."""
    make_events(lake_pg, "bounded")
    lake_pg.execute(
        "INSERT INTO bounded SELECT i, timestamptz '2026-02-01 00:00+00', 0 "
        "FROM generate_series(1001, 2000) i"
    )
    scanned = [
        line.strip()
        for line in plan(lake_pg, "SELECT count(*) FROM bounded WHERE id < 100", verbose=True)
        if line.strip().startswith("Data Files Scanned")
    ]
    assert data_files(lake_pg, "bounded") == _a(2)
    assert scanned == [_a("Data Files Scanned: 1")]


def test_a_commit_moves_the_pointer(lake_pg):
    """Two inserts in one transaction. Inside it, the view still names the old metadata file.
    At COMMIT pg_lake writes one new one. How many snapshots, and which metadata file number?"""
    make_events(lake_pg, "pointed", rows=10)
    before = pointer(lake_pg, "pointed")
    with lake_pg.transaction():
        lake_pg.execute("INSERT INTO pointed VALUES (11, '2026-03-01', 1)")
        lake_pg.execute("INSERT INTO pointed VALUES (12, '2026-03-01', 2)")
        during = pointer(lake_pg, "pointed")
    after = pointer(lake_pg, "pointed")
    (snapshots,) = lake_pg.execute(
        "SELECT count(*) FROM lake_iceberg.snapshots(%s)", [after]
    ).fetchone()
    (previous,) = lake_pg.execute(
        "SELECT previous_metadata_location FROM iceberg_tables WHERE table_name = 'pointed'"
    ).fetchone()
    assert (during == before) is _a(True)
    assert previous == before
    assert after.rsplit("/", 1)[1][:5] == _a("00002")
    assert snapshots == _a(2)


class ChangedMind(Exception):
    pass


def test_a_rollback_leaves_the_pointer_and_a_file(lake_pg):
    """Chapter 08 again: one transaction writes 500 rows, then fails. The pointer does not
    move and the rows are gone. Is the Parquet file gone too? lake_engine.in_progress_files
    knows about it, and flush_in_progress_queue() deletes it."""
    make_events(lake_pg, "undone")
    before = pointer(lake_pg, "undone")
    with pytest.raises(ChangedMind):
        with lake_pg.transaction():
            lake_pg.execute(
                "INSERT INTO undone SELECT i, '2026-04-01', 0 FROM generate_series(1, 500) i"
            )
            raise ChangedMind
    (rows,) = lake_pg.execute("SELECT count(*) FROM undone").fetchone()
    parquet = kinds(files(lake_pg, "undone"))["parquet"]
    (tracked,) = lake_pg.execute(
        "SELECT count(*) FROM lake_engine.in_progress_files WHERE path LIKE %s",
        [location(lake_pg, "undone") + "/%"],
    ).fetchone()
    assert pointer(lake_pg, "undone") == before
    assert rows == _a(1000)
    assert parquet == _a(2)
    assert tracked == _a(1)

    lake_pg.execute("SELECT lake_engine.flush_in_progress_queue()")
    assert kinds(files(lake_pg, "undone"))["parquet"] == _a(1)


def move(conn, source, target, cutoff):
    # >>> answer
    with conn.transaction():
        moved = conn.execute(
            f"INSERT INTO {target} SELECT * FROM {source} WHERE happened_at < %s", [cutoff]
        ).rowcount
        conn.execute(f"DELETE FROM {source} WHERE happened_at < %s", [cutoff])
    return moved
    # <<<


def test_one_transaction_moves_rows(lake_pg):
    """Implement move above. In one transaction (with conn.transaction():):
    1. INSERT INTO {target} SELECT * FROM {source} WHERE happened_at < cutoff, and keep its
       .rowcount. Pass cutoff as a parameter: conn.execute(sql, [cutoff]).
    2. DELETE FROM {source} with the same WHERE.
    Return the number of rows moved. Chapter 08 refused a heap write and a DuckDB write in one
    transaction; here both commit together, or neither does."""
    make_events(lake_pg, "hot", using=None)
    lake_pg.execute("CREATE TABLE cold (LIKE hot) USING iceberg")
    moved = move(lake_pg, "hot", "cold", "2026-01-01 10:00+00")
    (hot,) = lake_pg.execute("SELECT count(*) FROM hot").fetchone()
    (cold,) = lake_pg.execute("SELECT count(*) FROM cold").fetchone()
    assert (moved, hot, cold) == (599, 401, 599)


def test_other_engines_read_from_the_metadata_file(lake_pg):
    """The iceberg_tables view is the catalog. Your own DuckDB, outside Docker, reads the
    table from the metadata file the view names, and sees each commit only once you ask the
    view again. Which catalog name does the view give, and how many rows does each file show?"""
    make_events(lake_pg, "shared", rows=300)
    (catalog_name,) = lake_pg.execute(
        "SELECT catalog_name FROM iceberg_tables WHERE table_name = 'shared'"
    ).fetchone()
    first = pointer(lake_pg, "shared")
    lake_pg.execute("INSERT INTO shared SELECT i, '2026-05-01', 0 FROM generate_series(1, 200) i")
    second = pointer(lake_pg, "shared")
    duck = duckdb_connection()
    try:
        duck.execute("INSTALL iceberg; LOAD iceberg")
        (old,) = duck.execute(f"SELECT count(*) FROM iceberg_scan('{first}')").fetchone()
        (new,) = duck.execute(f"SELECT count(*) FROM iceberg_scan('{second}')").fetchone()
    finally:
        duck.close()
    assert catalog_name == _a("postgres")
    assert (old, new) == _a((300, 500))


def test_plain_files_are_tables_too(lake_pg):
    """COPY ... TO 's3://...' writes Parquet from any query. A foreign table on SERVER pg_lake
    reads files in place and takes its columns from them. COPY ... FROM loads them into a heap
    table. The foreign table refuses writes."""
    make_events(lake_pg, "exported", rows=50)
    folder = "s3://lake/pg_lake/postgres/c18/files"
    lake_pg.execute(f"COPY (SELECT id, device FROM exported) TO '{folder}/fifty.parquet'")
    lake_pg.execute(
        f"CREATE FOREIGN TABLE fifty () SERVER pg_lake OPTIONS (path '{folder}/fifty.parquet')"
    )
    columns = lake_pg.execute(
        "SELECT attname::text, format_type(atttypid, atttypmod) FROM pg_attribute "
        "WHERE attrelid = 'fifty'::regclass AND attnum > 0 ORDER BY attnum"
    ).fetchall()
    lake_pg.execute("CREATE TABLE loaded (id bigint, device int)")
    loaded = lake_pg.execute(f"COPY loaded FROM '{folder}/fifty.parquet'").rowcount
    assert columns == _a([("id", "bigint"), ("device", "integer")])
    assert loaded == _a(50)
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState) as refused:
        lake_pg.execute("INSERT INTO fifty VALUES (1, 1)")
    assert _a("does not allow inserts") in str(refused.value)


def test_vacuum_compacts_small_files(lake_pg):
    """Single-row inserts leave one small file each. VACUUM refuses to run in a transaction
    block. Outside one, it compacts only when a group has at least five small files. How many
    data files are there after VACUUM with four, and with five?"""
    lake_pg.execute(
        "CREATE TABLE trickle (id int) USING iceberg WITH (autovacuum_enabled = 'false')"
    )
    for i in range(1, 5):
        lake_pg.execute(f"INSERT INTO trickle VALUES ({i})")
    with pytest.raises(psycopg.errors.ActiveSqlTransaction) as refused:
        with lake_pg.transaction():
            lake_pg.execute("VACUUM trickle")
    assert _a("cannot run inside a transaction block") in str(refused.value)

    lake_pg.execute("VACUUM trickle")
    assert data_files(lake_pg, "trickle") == _a(4)

    lake_pg.execute("INSERT INTO trickle VALUES (5)")
    lake_pg.execute("VACUUM trickle")
    (rows,) = lake_pg.execute("SELECT count(*) FROM trickle").fetchone()
    assert data_files(lake_pg, "trickle") == _a(1)
    assert rows == 5
