"""Words people use.

People name a data setup by where the bytes live and who keeps them in order.

A database (OLTP) is Postgres here: many small transactions, each all or
nothing, and each row stored whole. A warehouse (OLAP) is an engine with its
own storage, kept column by column, built to scan many rows of a few columns.
Snowflake and BigQuery are hosted ones. DuckDB is the one on your laptop.

A lake is plain files, often Parquet, in object storage such as S3. Any
engine can read them. Nothing checks a schema, and nothing makes two writes
one transaction. A swamp is a lake nobody governs: no one can say which files
are current, what they hold, or who owns them. "Pond" and "puddle" are slang
for a small lake that one team owns. They are not standard terms.

A lakehouse is a lake plus a table format: Iceberg, Delta Lake, Hudi or
DuckLake. Metadata lists the files that make up the table, so every commit is
a snapshot: all or nothing, with a schema that changes by rule. A catalog
says which metadata is the table now. In Iceberg it stores the location of
the current metadata file, and swapping that location is the commit.

Medallion layers name the steps of a pipeline. Bronze is raw data as it came
in, silver is cleaned and typed, gold answers business questions. A mart is a
set of gold tables made for one team.

Read more:
https://www.youtube.com/watch?v=4eKnmAlzOuw&t=197s
https://www.youtube.com/watch?v=4eKnmAlzOuw&t=1159s
https://www.youtube.com/watch?v=XKrQMLUkPHM&t=672s
https://iceberg.apache.org/spec/#overview
"""

import json
from dataclasses import dataclass, replace
from urllib.request import urlopen

from conftest import __
from stack import CATALOG_URL, WAREHOUSE


def test_a_database_keeps_its_promises(pg):
    """A database runs transactions. This one inserts three rows, then changes its mind. How many
    rows are left?"""
    pg.execute("CREATE TABLE payments (id int PRIMARY KEY, amount numeric)")
    pg.execute("BEGIN")
    pg.execute("INSERT INTO payments VALUES (1, 10), (2, 20), (3, 30)")
    pg.execute("ROLLBACK")
    (rows,) = pg.execute("SELECT count(*) FROM payments").fetchone()
    assert rows == _a(0)


def test_a_row_store_keeps_each_row_whole(pg):
    """Postgres stores a row whole, at one address: (page, slot). Its hidden ctid column shows it.
    Rows go in one after another. Where is the second row?"""
    pg.execute("CREATE TABLE people (id int, name text, city text)")
    pg.execute("INSERT INTO people VALUES (1, 'Ada', 'Kisumu'), (2, 'Bo', 'Nairobi')")
    (address,) = pg.execute("SELECT ctid::text FROM people WHERE id = 2").fetchone()
    assert address == _a("(0,2)")


def test_a_column_store_keeps_each_column_apart(duck, lake):
    """Parquet splits a file into row groups, and each row group into one chunk per column. This
    file has 4,096 rows in row groups of 2,048. Which chunks does it hold, as (row group,
    column)?"""
    path = f"{lake}/sales.parquet"
    duck.execute(
        "COPY (SELECT i AS id, ['north', 'south'][i % 2 + 1] AS region, i * 1.5 AS amount "
        f"FROM range(4096) t(i)) TO '{path}' (ROW_GROUP_SIZE 2048)"
    )
    chunks = duck.execute(
        f"SELECT row_group_id, path_in_schema FROM parquet_metadata('{path}') "
        "ORDER BY row_group_id, column_id"
    ).fetchall()
    assert chunks == (
        _a([(0, "id"), (0, "region"), (0, "amount"), (1, "id"), (1, "region"), (1, "amount")])
    )


def test_a_warehouse_keeps_its_own_copy(duck, lake):
    """A warehouse loads data into storage it owns. DuckDB stands in for one here. After the load,
    someone empties the file in the bucket. How many rows does each still hold?"""
    path = f"{lake}/orders.parquet"
    duck.execute(f"COPY (SELECT i AS id FROM range(3000) t(i)) TO '{path}'")
    duck.execute(f"CREATE TABLE orders AS SELECT * FROM '{path}'")
    duck.execute(f"COPY (SELECT * FROM orders LIMIT 0) TO '{path}'")
    (in_file,) = duck.execute(f"SELECT count(*) FROM '{path}'").fetchone()
    (in_warehouse,) = duck.execute("SELECT count(*) FROM orders").fetchone()
    assert (in_file, in_warehouse) == _a((0, 3000))


def test_a_lake_is_files_in_a_bucket(duck, lake):
    """A lake is files under a prefix. Two jobs each drop one day of clicks. How many files are
    there, and how many rows does a reader of the whole prefix see?"""
    duck.execute(f"COPY (SELECT i AS id FROM range(100) t(i)) TO '{lake}/clicks/day-1.parquet'")
    duck.execute(f"COPY (SELECT i AS id FROM range(250) t(i)) TO '{lake}/clicks/day-2.parquet'")
    (files,) = duck.execute(f"SELECT count(*) FROM glob('{lake}/clicks/*.parquet')").fetchone()
    (rows,) = duck.execute(f"SELECT count(*) FROM '{lake}/clicks/*.parquet'").fetchone()
    assert files == _a(2)
    assert rows == _a(350)


def test_a_lake_checks_no_schema(duck, lake):
    """A second team adds a coupon column to its files. Nothing refuses them. Read with
    union_by_name, which columns come back, and how many rows have no coupon?"""
    duck.execute(f"COPY (SELECT 1 AS id, 9.5 AS amount) TO '{lake}/carts/team-a.parquet'")
    duck.execute(
        f"COPY (SELECT 2 AS id, 4.0 AS amount, 'XMAS' AS coupon) TO '{lake}/carts/team-b.parquet'"
    )
    pattern = f"{lake}/carts/*.parquet"
    columns = [
        name
        for (name, *_) in duck.execute(
            f"DESCRIBE SELECT * FROM read_parquet('{pattern}', union_by_name = true)"
        ).fetchall()
    ]
    (no_coupon,) = duck.execute(
        f"SELECT count(*) FROM read_parquet('{pattern}', union_by_name = true) WHERE coupon IS NULL"
    ).fetchone()
    assert columns == _a(["id", "amount", "coupon"])
    assert no_coupon == _a(1)


def test_a_lake_has_no_transactions(duck, lake):
    """A job means to write 1,000 rows in two files, as one batch. A reader looks after the first
    file lands. Nothing marks the batch as unfinished. How many rows does the reader see?"""
    duck.execute(f"COPY (SELECT i AS id FROM range(0, 500) t(i)) TO '{lake}/batch/part-1.parquet'")
    (seen,) = duck.execute(f"SELECT count(*) FROM '{lake}/batch/*.parquet'").fetchone()
    duck.execute(
        f"COPY (SELECT i AS id FROM range(500, 1000) t(i)) TO '{lake}/batch/part-2.parquet'"
    )
    assert seen == _a(500)


def test_a_swamp_cannot_say_which_file_is_current(duck, lake):
    """Three teams fix customer 1's email, each in a new file with a name it likes. No catalog,
    no table format. How many emails does a reader find for customer 1?"""
    for name, email in (
        ("customers-2026-12-01", "ada@old.example"),
        ("customers-final", "ada@new.example"),
        ("customers-final-v2", "ada@typo.example"),
    ):
        duck.execute(f"COPY (SELECT 1 AS id, '{email}' AS email) TO '{lake}/crm/{name}.parquet'")
    (emails,) = duck.execute(
        f"SELECT count(DISTINCT email) FROM '{lake}/crm/*.parquet' WHERE id = 1"
    ).fetchone()
    assert emails == _a(3)


def test_a_lakehouse_commits_each_change(catalog):
    """The same three fixes, now to an Iceberg table. Each change is a commit and makes a
    snapshot. Which email does a reader see, and how many snapshots are there?"""
    table = "cat.c01.customers"
    catalog.execute(f"CREATE TABLE {table} (id int, email varchar)")
    catalog.execute(f"INSERT INTO {table} VALUES (1, 'ada@old.example')")
    catalog.execute(f"UPDATE {table} SET email = 'ada@new.example' WHERE id = 1")
    catalog.execute(f"UPDATE {table} SET email = 'ada@typo.example' WHERE id = 1")
    emails = catalog.execute(f"SELECT email FROM {table}").fetchall()
    (snapshots,) = catalog.execute(f"SELECT count(*) FROM iceberg_snapshots({table})").fetchone()
    assert emails == _a([("ada@typo.example",)])
    assert snapshots == _a(3)


def catalog_entry(table):
    with urlopen(f"{CATALOG_URL}/v1/config?warehouse={WAREHOUSE}") as response:
        prefix = json.load(response)["defaults"]["prefix"]
    with urlopen(f"{CATALOG_URL}/v1/{prefix}/namespaces/c01/tables/{table}") as response:
        return json.load(response)


def test_the_catalog_names_the_current_metadata_file(catalog):
    """Create, insert, update: each step writes a new metadata file, numbered from 00000. The
    catalog stores one location. How many metadata files are in the bucket, and which number does
    the catalog name?"""
    catalog.execute("CREATE TABLE cat.c01.accounts (id int, email varchar)")
    catalog.execute("INSERT INTO cat.c01.accounts VALUES (1, 'ada@old.example')")
    catalog.execute("UPDATE cat.c01.accounts SET email = 'ada@new.example' WHERE id = 1")
    entry = catalog_entry("accounts")
    table_folder = entry["metadata"]["location"]
    (files,) = catalog.execute(
        f"SELECT count(*) FROM glob('{table_folder}/metadata/*.metadata.json')"
    ).fetchone()
    current = entry["metadata-location"].rsplit("/", 1)[-1]
    assert files == _a(3)
    assert current[:5] == _a("00002")


def test_medallion_layers_refine_the_data(duck):
    """Bronze keeps rows as they came, duplicates and bad amounts too. Silver drops duplicates and
    rows whose amount is not a number. Gold sums per region; the sales team's mart reads it. How
    many rows in each layer?"""
    duck.execute(
        "CREATE TABLE bronze AS SELECT * FROM (VALUES "
        "('1', 'north', '10.00'), ('1', 'north', '10.00'), ('2', 'south', '5.50'), "
        "('3', 'south', 'oops'), ('4', 'north', '2.50')) t(id, region, amount)"
    )
    duck.execute(
        "CREATE TABLE silver AS SELECT DISTINCT id::int AS id, region, "
        "try_cast(amount AS decimal(9, 2)) AS amount FROM bronze "
        "WHERE try_cast(amount AS decimal(9, 2)) IS NOT NULL"
    )
    duck.execute(
        "CREATE TABLE gold_sales_by_region AS "
        "SELECT region, sum(amount) AS total FROM silver GROUP BY region"
    )
    counts = {
        layer: duck.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        for layer, table in (
            ("bronze", "bronze"), ("silver", "silver"), ("gold", "gold_sales_by_region")
        )
    }
    assert counts == _a({"bronze": 5, "silver": 3, "gold": 2})


@dataclass(frozen=True)
class Setup:
    storage: str  # "postgres", "warehouse" or "object storage"
    table_format: str | None = None  # "iceberg", "delta", "hudi", "ducklake" or None
    governed: bool = True  # someone can say which files are current and who owns them


def word_for(setup):
    # >>> answer
    if setup.storage == "postgres":
        return "database"
    if setup.storage == "warehouse":
        return "warehouse"
    if setup.table_format:
        return "lakehouse"
    if not setup.governed:
        return "swamp"
    return "lake"
    # <<<


def test_name_the_setup():
    """Implement word_for above. Return "database" for postgres storage and "warehouse" for
    warehouse storage. For object storage: with a table format it is a "lakehouse"; without one,
    it is a "swamp" when nobody governs it, and a "lake" when someone does."""
    assert word_for(Setup("postgres")) == "database"
    assert word_for(Setup("warehouse")) == "warehouse"
    assert word_for(Setup("object storage")) == "lake"
    assert word_for(Setup("object storage", governed=False)) == "swamp"
    assert word_for(Setup("object storage", table_format="iceberg", governed=False)) == "lakehouse"


def test_what_is_missing():
    """Parquet files in S3, three teams writing, nobody in charge. Which field, set to what, turns
    it into a lake? And which into a lakehouse, the way the earlier Iceberg koan did? Answer each
    as a dict of Setup fields."""
    three_teams = Setup("object storage", governed=False)
    to_lake = _a({"governed": True})
    to_lakehouse = _a({"table_format": "iceberg"})
    assert word_for(three_teams) == "swamp"
    assert word_for(replace(three_teams, **to_lake)) == "lake"
    assert word_for(replace(three_teams, **to_lakehouse)) == "lakehouse"


def test_a_pond_is_a_small_lake():
    """One analyst keeps a few Parquet files in her own bucket and knows every one. Some people
    call that a data pond. It is slang, not a standard term. Which standard word fits?"""
    pond = Setup("object storage", governed=True)
    assert word_for(pond) == _a("lake")
