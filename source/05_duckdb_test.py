"""DuckDB.

DuckDB is a columnar SQL engine that runs inside your program. There is no
server and no port: duckdb.connect() opens a database in this Python process,
in memory, or in a file if you name one.

A query can name a file where a table would go: SELECT * FROM 'sales.csv'.
Parquet files carry their own schema. CSV files do not, so a sniffer reads a
sample, 20,480 rows by default, and guesses the delimiter, the header and each
column's type. sniff_csv shows the guess. A value after the sample can break
it. JSON files work the same way, nested lists included.

A glob reads many files as one table, and filename = true adds the file each
row came from. The first file sets the columns: later files are matched to it
by name. union_by_name = true builds the columns from every file instead.
DESCRIBE lists a result's columns and types. SUMMARIZE profiles each column.

The postgres extension attaches a live Postgres database. Its tables are read
from Postgres at query time, and they join with files in one query.

Each engine has its own keywords. at is unreserved in Postgres and reserved in
DuckDB, so DuckDB needs it quoted: "at". pg_duckdb hands a query from Postgres
to DuckDB, and drops quotes that Postgres thinks are not needed.

Read more:
https://duckdb.org/docs/2.0/data/csv/auto_detection.html#sample-size
https://duckdb.org/docs/2.0/core_extensions/postgres/overview.html#usage
https://duckdb.org/docs/2.0/sql/dialect/keywords_and_identifiers.html#identifiers
https://www.youtube.com/watch?v=Bn2W0z31gtI&t=328s
"""

import duckdb
import psycopg
import pytest

from conftest import __
from stack import CORE_DSN


def attach_postgres(duck):
    """Attach the course Postgres as pg. SCHEMA keeps it to this chapter's tables."""
    duck.execute("INSTALL postgres; LOAD postgres")
    duck.execute(f"ATTACH '{CORE_DSN}' AS pg (TYPE postgres, SCHEMA 'c05')")


def column_types(duck, source):
    described = duck.execute(f"DESCRIBE SELECT * FROM {source}").fetchall()
    return [(name, kind) for name, kind, *_ in described]


def test_duckdb_runs_in_your_process():
    """duckdb.connect() starts an in-memory database inside this Python process. A second
    connect() starts another one. How many tables does the second one see?"""
    first = duckdb.connect()
    second = duckdb.connect()
    first.execute("CREATE TABLE notes AS SELECT 'hello' AS word")
    (tables,) = second.execute("SELECT count(*) FROM duckdb_tables()").fetchone()
    assert tables == _a(0)


def test_a_file_can_stand_in_for_a_table(duck, tmp_path):
    """Write a Parquet file, then DESCRIBE it by name. Which columns and types does the file
    itself say it holds?"""
    path = tmp_path / "visits.parquet"
    duck.execute(
        "COPY (SELECT i AS id, DATE '2026-12-01' + i::int AS day FROM range(3) t(i)) "
        f"TO '{path}'"
    )
    assert column_types(duck, f"'{path}'") == _a([("id", "BIGINT"), ("day", "DATE")])


SALES = "id;city;amount;day\n1;Kisumu;10.50;2026-12-01\n2;Nairobi;7.25;2026-12-02\n"


def test_the_sniffer_guesses_a_csv(duck, tmp_path):
    """A CSV file says nothing about itself. sniff_csv shows what DuckDB guessed. Which
    delimiter, is there a header, and which type did each column get?"""
    path = tmp_path / "sales.csv"
    path.write_text(SALES)
    delimiter, header = duck.execute(
        f"SELECT Delimiter, HasHeader FROM sniff_csv('{path}')"
    ).fetchone()
    types = [kind for _, kind in column_types(duck, f"'{path}'")]
    assert (delimiter, header) == _a((";", True))
    assert types == _a(["BIGINT", "VARCHAR", "DOUBLE", "DATE"])


def late_surprise(tmp_path):
    """3,000 numbers, then one row that is not a number, at the very end."""
    path = tmp_path / "late.csv"
    rows = "".join(f"{i},{i}\n" for i in range(1, 3001))
    path.write_text(f"id,amount\n{rows}3001,n/a\n")
    return path


def test_the_sniffer_reads_a_sample(duck, tmp_path):
    """The bad value sits on the last line. Which type does amount get from a sample of 1,000
    rows, and which from the default sample, which here covers the whole file?"""
    path = late_surprise(tmp_path)
    small = column_types(duck, f"read_csv('{path}', sample_size = 1000)")
    default = column_types(duck, f"'{path}'")
    assert (small[1][1], default[1][1]) == _a(("BIGINT", "VARCHAR"))


def test_a_wrong_guess_fails_late(duck, tmp_path):
    """With the small sample, reading amount fails at the last line. Telling the reader that
    n/a means NULL fixes it. How many amounts are NULL then?"""
    path = late_surprise(tmp_path)
    with pytest.raises(duckdb.ConversionException):
        duck.execute(f"SELECT sum(amount) FROM read_csv('{path}', sample_size = 1000)").fetchall()
    (missing,) = duck.execute(
        f"SELECT count(*) FILTER (amount IS NULL) "
        f"FROM read_csv('{path}', sample_size = 1000, nullstr = 'n/a')"
    ).fetchone()
    assert missing == _a(1)


def test_json_keeps_its_nesting(duck, tmp_path):
    """One JSON object per line, each with a list of tags. Which type does tags get, and who has
    no tags?"""
    path = tmp_path / "people.json"
    path.write_text(
        '{"id": 1, "name": "Ada", "tags": ["admin", "ops"]}\n'
        '{"id": 2, "name": "Bo", "tags": []}\n'
    )
    tags_type = dict(column_types(duck, f"'{path}'"))["tags"]
    untagged = duck.execute(f"SELECT name FROM '{path}' WHERE len(tags) = 0").fetchall()
    assert tags_type == _a("VARCHAR[]")
    assert untagged == _a([("Bo",)])


def test_a_glob_reads_many_files(duck, tmp_path):
    """Three days of clicks, one file a day. filename = true adds the path each row came from.
    How many rows does each file give?"""
    for day, clicks in (("day-1", 2), ("day-2", 5), ("day-3", 1)):
        rows = "".join(f"{i}\n" for i in range(clicks))
        (tmp_path / f"{day}.csv").write_text(f"click\n{rows}")
    per_file = duck.execute(
        "SELECT parse_filename(filename), count(*) "
        f"FROM read_csv('{tmp_path}/*.csv', filename = true) GROUP BY ALL ORDER BY ALL"
    ).fetchall()
    assert per_file == _a([("day-1.csv", 2), ("day-2.csv", 5), ("day-3.csv", 1)])


def test_the_first_file_sets_the_columns(duck, tmp_path):
    """A second file adds a coupon column. Read with it last, then with it first, then with
    union_by_name. Which columns come back each time that DuckDB does not refuse?"""
    plain = tmp_path / "a.csv"
    plain.write_text("name,city\nAda,Kisumu\n")
    coupons = tmp_path / "b.csv"
    coupons.write_text("city,name,coupon\nNakuru,Di,XMAS\n")
    last = column_types(duck, f"read_csv(['{plain}', '{coupons}'])")
    with pytest.raises(duckdb.InvalidInputException):
        duck.execute(f"SELECT * FROM read_csv(['{coupons}', '{plain}'])").fetchall()
    merged = column_types(duck, f"read_csv(['{coupons}', '{plain}'], union_by_name = true)")
    assert [name for name, _ in last] == _a(["name", "city"])
    assert sorted(name for name, _ in merged) == _a(["city", "coupon", "name"])


def test_summarize_profiles_every_column(duck, tmp_path):
    """SUMMARIZE runs over a query and returns one row per column. What are amount's min and
    max, and what percentage of its values is NULL?"""
    path = tmp_path / "orders.csv"
    path.write_text("id,amount\n1,10.0\n2,\n3,2.5\n4,6.0\n")
    profile = {
        name: (low, high, float(nulls))
        for name, _, low, high, *_, nulls in duck.execute(
            f"SUMMARIZE SELECT * FROM '{path}'"
        ).fetchall()
    }
    assert profile["amount"] == _a(("2.5", "10.0", 25.0))


def test_join_postgres_with_a_file(pg, duck, tmp_path):
    """Customers live in Postgres. Orders arrive as a CSV file. One DuckDB query joins them.
    What does each city spend?"""
    pg.execute("CREATE TABLE customers (id int PRIMARY KEY, city text)")
    pg.execute("INSERT INTO customers VALUES (1, 'Kisumu'), (2, 'Nairobi'), (3, 'Kisumu')")
    orders = tmp_path / "orders.csv"
    orders.write_text("customer,amount\n1,10\n2,4\n3,5\n2,1\n")
    attach_postgres(duck)
    totals = duck.execute(
        f"SELECT c.city, sum(o.amount) FROM '{orders}' o JOIN pg.customers c ON c.id = o.customer "
        "GROUP BY ALL ORDER BY ALL"
    ).fetchall()
    assert totals == _a([("Kisumu", 15), ("Nairobi", 5)])


def test_each_engine_has_its_own_keywords(pg, duck):
    """Both engines list their keywords. In which category does each put at?"""
    (in_duckdb,) = duck.execute(
        "SELECT keyword_category FROM duckdb_keywords() WHERE keyword_name = 'at'"
    ).fetchone()
    (in_postgres,) = pg.execute(
        "SELECT catdesc FROM pg_get_keywords() WHERE word = 'at'"
    ).fetchone()
    assert (in_duckdb, in_postgres) == _a(("type_function", "unreserved"))


def make_events(pg, table):
    pg.execute(f"CREATE TABLE {table} (id int, at timestamp)")
    pg.execute(
        f"INSERT INTO {table} SELECT i, TIMESTAMP '2026-12-01' + i * INTERVAL '1 hour' "
        "FROM generate_series(1, 3) i"
    )


def test_quotes_turn_a_keyword_into_a_name(pg, duck):
    """Postgres happily makes a column called at. DuckDB reads the table through ATTACH. Bare,
    at is a syntax error. Quoted, it is a column name. How many rows does the quoted query
    count?"""
    make_events(pg, "events")
    attach_postgres(duck)
    with pytest.raises(duckdb.ParserException):
        duck.execute("SELECT at FROM pg.events").fetchall()
    (rows,) = duck.execute("SELECT count(\"at\") FROM pg.events").fetchone()
    assert rows == _a(3)


def test_pg_duckdb_drops_the_quotes(pg):
    """In Postgres, pg_duckdb sends a COPY to Parquet to DuckDB. It writes the query out again
    and quotes only Postgres keywords, so "at" reaches DuckDB bare, and the COPY fails. Renaming
    the column works. What does Postgres report after the rename? See
    https://github.com/duckdb/pg_duckdb/issues/1097"""
    make_events(pg, "exports")
    with pytest.raises(psycopg.errors.InternalError):
        pg.execute("COPY (SELECT id, \"at\" FROM exports) TO '/tmp/c05_exports.parquet'")
    pg.execute("ALTER TABLE exports RENAME COLUMN at TO happened_at")
    status = pg.execute(
        "COPY (SELECT id, happened_at FROM exports) TO '/tmp/c05_exports.parquet'"
    ).statusmessage
    assert status == _a("COPY 3")


def keyword_columns(duck, table):
    # >>> answer
    return [
        column
        for (column,) in duck.execute(
            "SELECT column_name FROM duckdb_columns() "
            "JOIN duckdb_keywords() ON column_name = keyword_name "
            "WHERE database_name = 'pg' AND table_name = ? "
            "AND keyword_category IN ('reserved', 'type_function') ORDER BY column_name",
            [table],
        ).fetchall()
    ]
    # <<<


def test_find_columns_duckdb_will_trip_on(pg, duck):
    """Implement keyword_columns above. Before you move a Postgres table through DuckDB, list
    its risky columns. Join duckdb_columns() to duckdb_keywords() on the column name. Keep
    database_name 'pg', the table you are given, and the categories reserved and type_function.
    Return the column names in order. A column_name keyword such as time is fine as a column."""
    pg.execute("CREATE TABLE trips (id int, at timestamp, time int, pivot text, city text)")
    attach_postgres(duck)
    assert keyword_columns(duck, "trips") == ["at", "pivot"]
