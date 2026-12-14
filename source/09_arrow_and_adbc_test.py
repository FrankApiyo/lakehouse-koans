"""Arrow and ADBC.

A classic driver hands rows over one at a time, and psycopg turns every value
into a Python object: a tuple per row, a Decimal per numeric. Apache Arrow
keeps a table in memory as columns. A column is an array of contiguous
buffers: a validity bitmap with one bit per value, then the values. A record
batch is equal-length columns under one schema. A slice shares the buffers.

ADBC is a database API that returns Arrow. Its Postgres driver reads a result
with COPY and builds the Arrow columns itself, so Python never touches a row.
fetch_arrow_table() returns a Table; fetch_record_batch() returns a
RecordBatchReader that streams batches. adbc_ingest() writes Arrow into a
table: mode "create" makes it from the schema, "append" adds rows. Types map by
rule: int4 is int32, text is string, timestamptz is a UTC timestamp, and
numeric is text, because no Arrow decimal holds every numeric without loss.

ADBC's Python API follows DB-API, so autocommit is off. A query opens a
transaction that stays open until you commit or close, and closing without a
commit rolls back. Open connections and cursors in with blocks.

DuckDB reads an Arrow table where it is: name the Python variable in SQL, or
register() it. In DuckDB 2.0, relation.arrow() returns a RecordBatchReader and
to_arrow_table() a Table. A reader can be read once. The video streams
Postgres into DuckDB the same way from 16:31.

Read more:
https://www.youtube.com/watch?v=qjK4mb6sZ2E&t=312s
https://arrow.apache.org/adbc/current/driver/postgresql.html#type-support
https://arrow.apache.org/docs/format/Columnar.html#physical-memory-layout
https://duckdb.org/docs/2.0/guides/python/sql_on_arrow.html
"""

from decimal import Decimal

import adbc_driver_postgresql.dbapi
import duckdb
import pyarrow as pa
import pytest

from conftest import __
from stack import CORE_DSN


def connect(autocommit=False):
    return adbc_driver_postgresql.dbapi.connect(CORE_DSN, autocommit=autocommit)


def make_orders(pg, table):
    """1,000 orders from four customers, one a minute from midnight on 1 January 2026."""
    pg.execute(
        f"CREATE TABLE {table} (id int PRIMARY KEY, customer text NOT NULL, "
        "amount numeric(10, 2) NOT NULL, placed_at timestamptz NOT NULL)"
    )
    pg.execute(
        f"INSERT INTO {table} SELECT i, (ARRAY['ada', 'bo', 'cy', 'dee'])[i % 4 + 1], i * 1.5, "
        "timestamptz '2026-01-01 00:00+00' + (i - 1) * interval '1 minute' "
        "FROM generate_series(1, 1000) i"
    )


def backend_of(cur):
    cur.execute("SELECT pg_backend_pid()")
    return cur.fetchone()[0]


def state_of(pg, pid):
    """What Postgres says a backend is doing, seen from another connection."""
    return pg.execute("SELECT state FROM pg_stat_activity WHERE pid = %s", [pid]).fetchone()[0]


def test_a_table_is_named_columns():
    """pyarrow infers a type for each column from the Python values. What are they?"""
    rain = pa.table(
        {"day": [1, 2, 3], "town": ["Kisumu", "Nairobi", "Mombasa"], "mm": [1.5, 0.0, 3.25]}
    )
    assert [str(field.type) for field in rain.schema] == _a(["int64", "string", "double"])
    assert (rain.num_rows, rain.num_columns) == _a((3, 3))


def test_a_column_is_a_few_buffers():
    """An int32 array of three values, one of them null. The first buffer is the validity
    bitmap: bit i is 1 when value i is present, read from the right. The second holds the values,
    4 bytes each, with a slot for the null too. What is the bitmap's first byte, and how many
    bytes of values?"""
    numbers = pa.array([1, None, 3], pa.int32())
    validity, values = numbers.buffers()
    assert numbers.null_count == _a(1)
    assert validity.to_pybytes()[0] == _a(0b101)
    assert values.size == _a(12)


def test_a_slice_copies_nothing():
    """Slice 10 rows from row 100. The slice points into the same values buffer and keeps an
    offset. Is the buffer at the same address, and what is the offset?"""
    ids = pa.table({"id": pa.array(range(1000), pa.int64())})
    part = ids.slice(100, 10)
    whole_column = ids.column("id").chunk(0)
    part_column = part.column("id").chunk(0)
    same = whole_column.buffers()[1].address == part_column.buffers()[1].address
    assert same is _a(True)
    assert part_column.offset == _a(100)
    assert part_column.to_pylist()[0] == 100


def test_batches_make_a_table():
    """Cut 1,000 rows into record batches of at most 400. How many rows in each? Every batch
    carries the table's schema, and the batches build the same table back."""
    ids = pa.table({"id": pa.array(range(1000), pa.int64())})
    batches = ids.to_batches(max_chunksize=400)
    assert [batch.num_rows for batch in batches] == _a([400, 400, 200])
    assert all(batch.schema == ids.schema for batch in batches)
    assert pa.Table.from_batches(batches).equals(ids)


def test_adbc_returns_arrow(pg):
    """fetch_arrow_table() returns the whole result as a pyarrow Table. Which Arrow type does
    each Postgres type become?"""
    make_orders(pg, "orders")
    with connect(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT id, customer, placed_at FROM c09.orders")
        orders = cur.fetch_arrow_table()
    assert orders.num_rows == _a(1000)
    assert orders.schema.field("id").type == _a(pa.int32())
    assert orders.schema.field("customer").type == _a(pa.string())
    assert orders.schema.field("placed_at").type == _a(pa.timestamp("us", tz="UTC"))


def test_numeric_arrives_as_text(pg, duck):
    """numeric(10, 2) has no exact Arrow type, so the driver sends the digits as text. What is
    the first amount? DuckDB sees text too: what type, and what sum once you cast it?"""
    make_orders(pg, "priced")
    with connect(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT amount FROM c09.priced ORDER BY id")
        priced = cur.fetch_arrow_table()
    (kind, total) = duck.execute(
        "SELECT any_value(typeof(amount)), sum(amount::decimal(10, 2)) FROM priced"
    ).fetchone()
    assert priced.column("amount").to_pylist()[0] == _a("1.50")
    assert kind == _a("VARCHAR")
    assert total == _a(Decimal("750750.00"))


def test_psycopg_makes_an_object_per_value(pg):
    """The same four columns, fetched both ways. psycopg returns a tuple per row with a Python
    object per value; ADBC returns one array per column. How many Python values does psycopg
    build, what is an amount, and how many chunks has each Arrow column?"""
    make_orders(pg, "both_ways")
    query = "SELECT id, customer, amount, placed_at FROM c09.both_ways ORDER BY id"
    rows = pg.execute(query).fetchall()
    with connect(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(query)
        columns = cur.fetch_arrow_table()
    assert len(rows) * len(rows[0]) == _a(4000)
    assert type(rows[0][2]) is _a(Decimal)
    assert [column.num_chunks for column in columns.columns] == _a([1, 1, 1, 1])
    assert [Decimal(text) for text in columns.column("amount").to_pylist()] == [
        amount for (_, _, amount, _) in rows
    ]


def test_autocommit_off_leaves_a_transaction_open(pg):
    """With autocommit off, the first query opens a transaction, and it stays open between
    queries. What does pg_stat_activity say about the backend after a query, and after commit?
    And with autocommit on?"""
    with connect() as conn, conn.cursor() as cur:
        pid = backend_of(cur)
        after_query = state_of(pg, pid)
        conn.commit()
        after_commit = state_of(pg, pid)
    with connect(autocommit=True) as conn, conn.cursor() as cur:
        with_autocommit = state_of(pg, backend_of(cur))
    assert after_query == _a("idle in transaction")
    assert after_commit == _a("idle")
    assert with_autocommit == _a("idle")


def test_closing_without_commit_rolls_back(pg):
    """Ingest three rows into a new table and close the connection without commit. Then do it
    again with commit. Which tables exist afterwards?"""
    rows = pa.table({"id": pa.array([1, 2, 3], pa.int32())})
    with connect() as conn, conn.cursor() as cur:
        cur.adbc_ingest("forgotten", rows, mode="create", db_schema_name="c09")
    with connect() as conn, conn.cursor() as cur:
        cur.adbc_ingest("kept", rows, mode="create", db_schema_name="c09")
        conn.commit()
    (forgotten, kept) = pg.execute(
        "SELECT to_regclass('c09.forgotten')::text, to_regclass('c09.kept')::text"
    ).fetchone()
    assert forgotten is _a(None)
    assert kept == _a("kept")


def test_ingest_creates_then_appends(pg):
    """mode="create" makes the table from the Arrow schema and refuses a table that exists.
    mode="append" adds to it. Which Postgres types did the columns get, and how many rows?"""
    readings = pa.table(
        {
            "id": pa.array([1, 2, 3], pa.int32()),
            "town": ["Kisumu", "Nairobi", "Mombasa"],
            "taken_at": pa.array([0, 60_000_000, 120_000_000], pa.timestamp("us", tz="UTC")),
            "mm": [1.5, 0.0, 3.25],
        }
    )
    with connect(autocommit=True) as conn, conn.cursor() as cur:
        created = cur.adbc_ingest("readings", readings, mode="create", db_schema_name="c09")
        with pytest.raises(adbc_driver_postgresql.dbapi.ProgrammingError) as refused:
            cur.adbc_ingest("readings", readings, mode="create", db_schema_name="c09")
        cur.adbc_ingest("readings", readings, mode="append", db_schema_name="c09")
    types = pg.execute(
        "SELECT data_type FROM information_schema.columns "
        "WHERE table_schema = 'c09' AND table_name = 'readings' ORDER BY ordinal_position"
    ).fetchall()
    (rows,) = pg.execute("SELECT count(*) FROM readings").fetchone()
    assert created == 3
    assert _a("already exists") in str(refused.value)
    assert [kind for (kind,) in types][2:] == _a(["timestamp with time zone", "double precision"])
    assert [kind for (kind,) in types][:2] == _a(["integer", "text"])
    assert rows == _a(6)


def test_duckdb_reads_an_arrow_table_where_it_is(duck):
    """DuckDB finds a Python variable by its name in the SQL. It makes no DuckDB table for it.
    register() gives an Arrow table a name of your choice. What does DuckDB list as a table?"""
    rain = pa.table({"town": ["Kisumu", "Nairobi", "Kisumu"], "mm": [1.5, 0.0, 3.25]})
    wettest = duck.execute(
        "SELECT town, sum(mm) FROM rain GROUP BY town ORDER BY 2 DESC"
    ).fetchone()
    tables_before = duck.execute("SHOW TABLES").fetchall()
    duck.register("showers", rain)
    tables_after = duck.execute(
        "SELECT table_name, table_type FROM information_schema.tables"
    ).fetchall()
    assert wettest == _a(("Kisumu", 4.75))
    assert tables_before == _a([])
    assert tables_after == _a([("showers", "VIEW")])


def test_duckdb_answers_in_arrow(duck):
    """A DuckDB relation hands its result over as Arrow. Which class does .arrow() return in
    DuckDB 2.0? to_arrow_reader(batch_size=1000) streams 2,500 rows in batches of how many?"""
    ids = pa.table({"id": pa.array(range(2500), pa.int64())})
    relation = duck.sql("SELECT id * 2 AS doubled FROM ids")
    assert type(relation.arrow()) is _a(pa.RecordBatchReader)
    assert type(relation.to_arrow_table()) is _a(pa.Table)
    with relation.to_arrow_reader(batch_size=1000) as reader:
        sizes = [batch.num_rows for batch in reader]
    assert sizes == _a([1000, 1000, 500])


def test_a_reader_streams_once(pg, duck):
    """fetch_record_batch() streams the result, and DuckDB reads the stream as it comes. A
    stream is used up once read: the second query is refused. Read it into a table to query it
    twice. How many orders has ada?"""
    make_orders(pg, "streamed")
    with connect(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT customer, amount FROM c09.streamed")
        stream = cur.fetch_record_batch()
        (ada,) = duck.execute("SELECT count(*) FROM stream WHERE customer = 'ada'").fetchone()
        with pytest.raises(duckdb.InvalidInputException) as refused:
            duck.execute("SELECT count(*) FROM stream").fetchone()

        cur.execute("SELECT customer, amount FROM c09.streamed")
        kept = cur.fetch_record_batch().read_all()
        first = duck.execute("SELECT count(*) FROM kept").fetchone()
        second = duck.execute("SELECT count(*) FROM kept").fetchone()
    assert ada == _a(250)
    assert _a("already been consumed") in str(refused.value)
    assert first == second == (1000,)


def totals_by_customer(cur, duck):
    # >>> answer
    cur.execute("SELECT customer, amount FROM c09.sales")
    sales = cur.fetch_record_batch()
    totals = duck.sql(
        "SELECT customer, sum(amount::decimal(10, 2))::double AS total, count(*) AS orders "
        "FROM sales GROUP BY customer"
    ).to_arrow_reader()
    cur.adbc_ingest("totals", totals, mode="create", db_schema_name="c09")
    cur.connection.commit()
    # <<<


def test_postgres_to_duckdb_and_back(pg, duck):
    """Implement totals_by_customer above. Arrow all the way:
    1. cur.execute("SELECT customer, amount FROM c09.sales"), then stream it with
       cur.fetch_record_batch() into a variable.
    2. In DuckDB, group that variable by customer: sum(amount::decimal(10, 2))::double AS total
       and count(*) AS orders. ADBC cannot ingest a decimal, hence the double. Take the result
       with .to_arrow_reader().
    3. cur.adbc_ingest("totals", <the reader>, mode="create", db_schema_name="c09").
    4. Autocommit is off: cur.connection.commit().
    Postgres then checks DuckDB's totals against its own."""
    make_orders(pg, "sales")
    with connect() as conn, conn.cursor() as cur:
        totals_by_customer(cur, duck)
    from_duckdb = pg.execute("SELECT customer, total, orders FROM totals ORDER BY customer")
    from_postgres = pg.execute(
        "SELECT customer, sum(amount)::float8, count(*) FROM sales GROUP BY customer ORDER BY 1"
    )
    assert from_duckdb.fetchall() == from_postgres.fetchall()
