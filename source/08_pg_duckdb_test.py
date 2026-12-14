"""pg_duckdb.

pg_duckdb puts DuckDB inside Postgres. Each connection that uses it starts its
own DuckDB instance in its backend process, capped by duckdb.memory_limit (1 GB
here). When a query calls a DuckDB function such as read_parquet, or copies to
s3://, pg_duckdb hands the whole query to DuckDB. EXPLAIN shows one Custom Scan
(DuckDBScan) node with DuckDB's plan inside it. SET duckdb.force_execution =
true sends queries on heap tables to DuckDB too. If DuckDB cannot run one,
Postgres runs it instead and says so in a WARNING.

DuckDB in Postgres needs its own S3 secret: a SERVER of the duckdb foreign data
wrapper, plus a USER MAPPING that holds the key and the secret. Postgres runs in
Docker, so its endpoint is s3:9000, not 127.0.0.1:59000.

read_parquet returns rows of type duckdb.row. Read a column as r['col']. Its
type is known only when DuckDB runs, so cast it where Postgres needs a type
first, as in a UNION. A foreign table on SERVER duckdb gives a file a name and
columns. iceberg_scan reads an Iceberg table from a metadata file.

DuckDB parses the query again, so a word DuckDB reserves, such as at, breaks a
COPY (SELECT ...). Without MotherDuck, a table USING duckdb must be TEMP. One
transaction cannot write both a Postgres table and a DuckDB table, and a file
copied to the bucket stays there when the transaction rolls back. So archiving
with pg_duckdb alone takes two steps: copy and check, then delete.

Read more:
https://github.com/duckdb/pg_duckdb/blob/v1.2.3/docs/gotchas_and_syntax.md#transactions
https://github.com/duckdb/pg_duckdb/blob/v1.2.3/docs/secrets.md#how-it-works
https://github.com/duckdb/pg_duckdb/blob/v1.2.3/docs/types.md#duckdbrow
https://github.com/duckdb/pg_duckdb/blob/v1.2.3/docs/settings.md#duckdbforce_execution
"""

import json
import re
from urllib.request import urlopen

import psycopg
import pytest

from conftest import __
from stack import CATALOG_URL, CORE_DSN, S3_ENDPOINT, S3_KEY, S3_SECRET, WAREHOUSE

SERVER = "c08_lake"


def forget_secret(conn):
    conn.execute(f"DROP SERVER IF EXISTS {SERVER} CASCADE")


@pytest.fixture(scope="module")
def lake_secret(_core):
    """Secrets live in the database, not in the chapter schema, so the chapter removes its own."""
    with psycopg.connect(CORE_DSN, autocommit=True) as conn:
        forget_secret(conn)
        conn.execute(
            f"CREATE SERVER {SERVER} TYPE 's3' FOREIGN DATA WRAPPER duckdb OPTIONS "
            "(endpoint 's3:9000', url_style 'path', use_ssl 'false', region 'us-east-1')"
        )
        conn.execute(
            f"CREATE USER MAPPING FOR CURRENT_USER SERVER {SERVER} "
            f"OPTIONS (key_id '{S3_KEY}', secret '{S3_SECRET}')"
        )
    yield SERVER
    with psycopg.connect(CORE_DSN, autocommit=True) as conn:
        forget_secret(conn)


@pytest.fixture
def pg(pg, lake_secret):
    """DuckDB loads the secrets when it starts in a connection. When the first statement that
    starts it fails, the connection carries on without them, so a harmless query starts it."""
    pg.execute("SELECT * FROM duckdb.query('SELECT 1')")
    return pg


def make_events(pg, table):
    """1,000 events, one a minute from midnight on 1 January 2026, over devices 0 to 9."""
    pg.execute(
        f"CREATE TABLE {table} (id bigint PRIMARY KEY, device int NOT NULL, "
        "happened_at timestamptz NOT NULL, value float8 NOT NULL)"
    )
    pg.execute(
        f"INSERT INTO {table} SELECT i, i % 10, "
        "timestamptz '2026-01-01 00:00+00' + (i - 1) * interval '1 minute', i / 10.0 "
        "FROM generate_series(1, 1000) i"
    )


def to_bucket(pg, table, path):
    return pg.execute(f"COPY (SELECT * FROM {table}) TO '{path}'").rowcount


def plan(pg, query):
    return [line for (line,) in pg.execute(f"EXPLAIN (COSTS OFF) {query}")]


def boxes(lines):
    """The names of the boxes in DuckDB's part of a plan, top to bottom."""
    found = (re.match(r"\s*╭─ (.+?) [─┴]", line) for line in lines)
    return [match.group(1) for match in found if match]


def test_postgres_has_its_own_secret(pg):
    """The fixture made a SERVER c08_lake and a USER MAPPING for it. Which endpoint does
    Postgres use, and is it the one your Python DuckDB uses? DuckDB inside Postgres lists the
    secret as pgduckdb_secret_ plus the server name."""
    (options,) = pg.execute(
        "SELECT srvoptions FROM pg_foreign_server WHERE srvname = 'c08_lake'"
    ).fetchone()
    endpoint = next(option for option in options if option.startswith("endpoint="))
    secrets = pg.execute("SELECT * FROM duckdb.query('SELECT name FROM duckdb_secrets()')")
    names = [name for (name,) in secrets]
    assert endpoint == _a("endpoint=s3:9000")
    assert (endpoint == f"endpoint={S3_ENDPOINT}") is _a(False)
    assert _a("pgduckdb_secret_c08_lake") in names


def test_create_simple_secret_writes_a_server_and_a_user_mapping(pg):
    """duckdb.create_simple_secret is a shortcut for the same two objects. It returns the server's
    name. What type does the server have, and which options go in the user mapping, away from the
    server that every role can read?"""
    (name,) = pg.execute(
        "SELECT duckdb.create_simple_secret(type := 'S3', key_id := 'koan', "
        "secret := 'koansecret', region := 'us-east-1', endpoint := 's3:9000', "
        "url_style := 'path', use_ssl := 'false')"
    ).fetchone()
    try:
        assert re.fullmatch(r"simple_s3_secret(_\d+)?", name)
        (kind,) = pg.execute(
            "SELECT srvtype FROM pg_foreign_server WHERE srvname = %s", [name]
        ).fetchone()
        (mapping,) = pg.execute(
            "SELECT umoptions FROM pg_user_mappings WHERE srvname = %s", [name]
        ).fetchone()
        assert kind == _a("S3")
        assert sorted(option.split("=")[0] for option in mapping) == _a(["key_id", "secret"])
    finally:
        pg.execute(f"DROP SERVER {name} CASCADE")


def test_copy_to_writes_parquet_from_postgres(pg, duck, lake):
    """COPY (SELECT ...) TO 's3://...' runs in DuckDB inside Postgres and writes Parquet. How
    many rows does COPY report? Your own DuckDB reads the file back: what type is happened_at?"""
    make_events(pg, "shipped")
    copied = to_bucket(pg, "shipped", f"{lake}/shipped.parquet")
    (rows, kind) = duck.execute(
        f"SELECT count(*), any_value(typeof(happened_at)) FROM '{lake}/shipped.parquet'"
    ).fetchone()
    assert copied == _a(1000)
    assert rows == copied
    assert kind == _a("TIMESTAMP WITH TIME ZONE")


def test_read_parquet_returns_rows_you_index(pg, lake):
    """read_parquet returns duckdb.row values. SELECT * spreads them into columns; r['device']
    picks one. What are the columns, and how many events does device 3 have?"""
    make_events(pg, "indexed")
    to_bucket(pg, "indexed", f"{lake}/indexed.parquet")
    star = pg.execute(f"SELECT * FROM read_parquet('{lake}/indexed.parquet') LIMIT 1")
    columns = [column.name for column in star.description]
    per_device = pg.execute(
        f"SELECT r['device'], count(*) FROM read_parquet('{lake}/indexed.parquet') r "
        "GROUP BY r['device'] ORDER BY 1"
    ).fetchall()
    assert columns == _a(["id", "device", "happened_at", "value"])
    assert per_device[3] == _a((3, 100))


def test_explain_shows_duckdb_reading_the_file(pg, lake):
    """EXPLAIN a count over the file with a filter. Which node is the whole plan in Postgres's
    eyes? Inside it, DuckDB's plan: which box reads the file, and does the filter run there?"""
    make_events(pg, "explained")
    to_bucket(pg, "explained", f"{lake}/explained.parquet")
    lines = plan(
        pg,
        f"SELECT count(*) FROM read_parquet('{lake}/explained.parquet') r WHERE r['device'] = 3",
    )
    assert lines[0] == _a("Custom Scan (DuckDBScan)")
    assert boxes(lines) == _a(["Ungrouped Aggregate", "Read Parquet"])
    assert any(_a("Filters: device = 3") in line for line in lines)


def test_force_execution_hands_a_heap_query_to_duckdb(pg):
    """A GROUP BY on a heap table runs in Postgres. With duckdb.force_execution on, DuckDB runs
    it and reads the heap itself. What is the top node before and after, and what does DuckDB
    call the box that reads the heap?"""
    make_events(pg, "forced")
    query = "SELECT device, count(*) FROM forced GROUP BY device"
    before = plan(pg, query)
    pg.execute("SET duckdb.force_execution = true")
    after = plan(pg, query)
    assert before[0] == _a("HashAggregate")
    assert after[0] == _a("Custom Scan (DuckDBScan)")
    assert boxes(after)[-1] == _a("Pgduckdb Postgres Scan")


def test_duckdb_reserves_at(pg, lake):
    """Postgres accepts a column called at; DuckDB reserves the word. With force_execution, a
    query on it falls back to Postgres with a WARNING. COPY (SELECT ...) to the bucket has no
    fallback, so it fails. COPY of the whole table names no columns, so it works."""
    pg.execute("CREATE TABLE stamped (id int, at timestamptz)")
    pg.execute("INSERT INTO stamped VALUES (1, '2026-01-01 00:00+00')")
    warnings = []
    pg.add_notice_handler(lambda notice: warnings.append(notice.message_primary))
    pg.execute("SET duckdb.force_execution = true")
    lines = plan(pg, "SELECT id, at FROM stamped")
    assert lines[0] == _a("Seq Scan on stamped")
    assert _a("syntax error") in warnings[0]

    with pytest.raises(psycopg.errors.InternalError) as refused:
        pg.execute(f"COPY (SELECT id, at FROM stamped) TO '{lake}/stamped.parquet'")
    assert "syntax error" in str(refused.value)
    copied = pg.execute(f"COPY stamped TO '{lake}/stamped.parquet'").rowcount
    assert copied == _a(1)


def test_a_query_joins_heap_and_parquet(pg, lake):
    """Device names live in a heap table; events live in Parquet. One query joins them. How many
    events does the pump have, and what is its highest value?"""
    make_events(pg, "joined")
    to_bucket(pg, "joined", f"{lake}/joined.parquet")
    pg.execute("CREATE TABLE devices (id int PRIMARY KEY, name text)")
    pg.execute("INSERT INTO devices VALUES (3, 'pump'), (7, 'fan')")
    rows = pg.execute(
        "SELECT d.name, count(*), max(r['value']) "
        f"FROM devices d JOIN read_parquet('{lake}/joined.parquet') r ON r['device'] = d.id "
        "GROUP BY d.name ORDER BY d.name"
    ).fetchall()
    assert rows[1] == _a(("pump", 100, 99.3))


def test_a_foreign_table_names_the_file(pg, lake):
    """CREATE FOREIGN TABLE with no columns reads them from the file. What columns and types does
    Postgres record? The table reads like any other, and refuses writes."""
    make_events(pg, "source")
    to_bucket(pg, "source", f"{lake}/named.parquet")
    pg.execute(
        f"CREATE FOREIGN TABLE named () SERVER duckdb OPTIONS (location '{lake}/named.parquet')"
    )
    columns = pg.execute(
        "SELECT attname::text, format_type(atttypid, atttypmod) FROM pg_attribute "
        "WHERE attrelid = 'named'::regclass AND attnum > 0 ORDER BY attnum"
    ).fetchall()
    (rows,) = pg.execute("SELECT count(*) FROM named WHERE device = 3").fetchone()
    assert columns[2] == _a(("happened_at", "timestamp with time zone"))
    assert rows == _a(100)
    with pytest.raises(psycopg.errors.InternalError) as refused:
        pg.execute("INSERT INTO named VALUES (0, 0, now(), 0)")
    assert _a("read-only") in str(refused.value)


def metadata_location(table):
    """The catalog stores where the current metadata file is. Chapter 11 is about that."""
    with urlopen(f"{CATALOG_URL}/v1/config?warehouse={WAREHOUSE}") as response:
        prefix = json.load(response)["defaults"]["prefix"]
    with urlopen(f"{CATALOG_URL}/v1/{prefix}/namespaces/c08/tables/{table}") as response:
        return json.load(response)["metadata-location"]


def test_iceberg_scan_reads_the_snapshot_a_file_names(pg, catalog):
    """Your DuckDB writes an Iceberg table through the catalog: 600 rows, then 400 more. Postgres
    reads it with iceberg_scan and a metadata file's path. Each commit writes a new metadata file
    and leaves the old one. How many rows does each path show, and how many snapshots?"""
    catalog.execute("CREATE TABLE cat.c08.cold AS SELECT range AS id FROM range(600)")
    first = metadata_location("cold")
    catalog.execute("INSERT INTO cat.c08.cold SELECT range FROM range(600, 1000)")
    second = metadata_location("cold")
    (old,) = pg.execute(f"SELECT count(*) FROM iceberg_scan('{first}')").fetchone()
    (new,) = pg.execute(f"SELECT count(*) FROM iceberg_scan('{second}')").fetchone()
    (snapshots,) = pg.execute(f"SELECT count(*) FROM iceberg_snapshots('{second}')").fetchone()
    assert (old, new) == _a((600, 1000))
    assert snapshots == _a(2)


def test_a_duckdb_table_is_temporary_here(pg):
    """USING duckdb stores a table in DuckDB. Without MotherDuck it must be TEMP, and it goes
    when the connection closes. Which access method does Postgres record for it?"""
    with pytest.raises(psycopg.errors.InternalError) as refused:
        pg.execute("CREATE TABLE kept (id int) USING duckdb")
    assert _a("Only TEMP tables") in str(refused.value)

    pg.execute("CREATE TEMP TABLE scratch (id int) USING duckdb")
    pg.execute("INSERT INTO scratch VALUES (1), (2)")
    (method,) = pg.execute(
        "SELECT amname::text FROM pg_class c JOIN pg_am a ON a.oid = c.relam "
        "WHERE c.oid = 'scratch'::regclass"
    ).fetchone()
    assert method == _a("duckdb")


def test_one_transaction_writes_one_side(pg):
    """In one transaction, insert into a heap table, then into a DuckDB table: refused. The same
    two inserts in two transactions work. How many rows does each table hold at the end?"""
    pg.execute("CREATE TABLE hot (id int)")
    pg.execute("CREATE TEMP TABLE warm (id int) USING duckdb")
    with pytest.raises(psycopg.errors.InternalError) as refused:
        with pg.transaction():
            pg.execute("INSERT INTO hot VALUES (1)")
            pg.execute("INSERT INTO warm VALUES (1)")
    assert _a("Writing to DuckDB and Postgres tables") in str(refused.value)

    with pg.transaction():
        pg.execute("INSERT INTO hot VALUES (2)")
    with pg.transaction():
        pg.execute("INSERT INTO warm VALUES (2)")
    (hot,) = pg.execute("SELECT count(*) FROM hot").fetchone()
    (warm,) = pg.execute("SELECT count(*) FROM warm").fetchone()
    assert (hot, warm) == _a((1, 1))


class ChangedMind(Exception):
    pass


def test_a_rollback_leaves_the_file_in_the_bucket(pg, lake):
    """One transaction copies the first 600 events to the bucket, deletes them, then fails.
    Postgres undoes the DELETE. Does anything undo the file?"""
    make_events(pg, "undone")
    old = "happened_at < '2026-01-01 10:00+00'"
    with pytest.raises(ChangedMind):
        with pg.transaction():
            pg.execute(f"COPY (SELECT * FROM undone WHERE {old}) TO '{lake}/undone.parquet'")
            pg.execute(f"DELETE FROM undone WHERE {old}")
            raise ChangedMind
    (in_heap,) = pg.execute("SELECT count(*) FROM undone").fetchone()
    (in_file,) = pg.execute(
        f"SELECT count(*) FROM read_parquet('{lake}/undone.parquet')"
    ).fetchone()
    assert in_heap == _a(1000)
    assert in_file == _a(600)


def archive(pg, table, cutoff, path):
    # >>> answer
    where = f"happened_at < '{cutoff}'"
    copied = pg.execute(f"COPY (SELECT * FROM {table} WHERE {where}) TO '{path}'").rowcount
    (in_file,) = pg.execute(f"SELECT count(*) FROM read_parquet('{path}')").fetchone()
    if in_file != copied:
        raise RuntimeError(f"{path} holds {in_file} rows, expected {copied}")
    pg.execute(f"DELETE FROM {table} WHERE {where}")
    return copied
    # <<<


def test_archive_in_two_steps(pg, lake):
    """Implement archive above. pg is in autocommit, so each statement is its own transaction.
    1. COPY (SELECT * FROM {table} WHERE happened_at < '{cutoff}') TO '{path}', and keep its
       .rowcount.
    2. Count the rows in the file with read_parquet. If the counts differ, raise RuntimeError.
    3. DELETE FROM {table} with the same WHERE, and return the number copied.
    A row with an old time that arrives between steps 1 and 3 is deleted without being copied.
    Chapter 19 closes that gap with pg_lake."""
    make_events(pg, "tiered")
    path = f"{lake}/tiered.parquet"
    archived = archive(pg, "tiered", "2026-01-01 10:00+00", path)
    (hot,) = pg.execute("SELECT count(*) FROM tiered").fetchone()
    (everything,) = pg.execute(
        "SELECT count(DISTINCT id) FROM (SELECT id FROM tiered UNION ALL "
        f"SELECT r['id']::bigint FROM read_parquet('{path}') r) AS hot_and_cold"
    ).fetchone()
    assert (archived, hot, everything) == (600, 400, 1000)
