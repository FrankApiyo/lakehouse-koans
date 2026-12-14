"""DuckLake.

DuckLake is a table format like Iceberg, with one change: the metadata lives in
a SQL database, not in files. Here that database is the core Postgres. Each
koan attaches a fresh lake, with its tables in schema c14 and its Parquet in
s3://lake/c14/:
  ATTACH 'ducklake:postgres:dbname=postgres host=127.0.0.1 ...' AS lake
    (DATA_PATH 's3://lake/c14/', METADATA_SCHEMA 'c14')

The catalog is a set of Postgres tables named ducklake_*. A commit adds a row
to ducklake_snapshot, with ids counting up from 0, and rows for new files to
ducklake_data_file. A row a commit replaces gets an end_snapshot. The bucket
holds only Parquet. AT (VERSION => n) reads the table as snapshot n saw it.
Two writers that take the same next id collide on the primary key; if their
changes do not conflict, DuckLake retries the commit.

An insert of at most 10 rows is inlined: the rows go into a Postgres table and
no file is written. Small deletes are inlined too. ducklake_flush_inlined_data
writes them to Parquet. Many small inserts still make many small files:
ducklake_merge_adjacent_files joins them, ducklake_expire_snapshots forgets old
snapshots, ducklake_cleanup_old_files deletes files no snapshot needs, and
ducklake_delete_orphaned_files deletes files the catalog never knew. CHECKPOINT
runs them all. ALTER TABLE ... SET SORTED BY sorts what writers write.

Read more:
https://www.youtube.com/watch?v=qZEnyb3jHD8&t=184s
https://www.youtube.com/watch?v=4eKnmAlzOuw&t=884s
https://www.youtube.com/watch?v=8jHSGdk_Iqg&t=310s
https://ducklake.select/docs/stable/duckdb/advanced_features/conflict_resolution
"""

import psycopg
import pytest

from conftest import __
from stack import CORE_DSN, empty_prefix
from stack.fixtures import duckdb_connection

DATA_PATH = "s3://lake/c14/"
CATALOG = "ducklake:postgres:dbname=postgres host=127.0.0.1 port=55432 user=postgres password=koan"


def attach_lake(data_path=True):
    """A DuckDB with the lake attached as lake. Only the first attach needs DATA_PATH: the
    catalog keeps it in ducklake_metadata."""
    conn = duckdb_connection()
    options = f"DATA_PATH '{DATA_PATH}', " if data_path else ""
    options = f"{options}METADATA_SCHEMA 'c14'"
    conn.execute(f"ATTACH '{CATALOG}' AS lake ({options})")
    return conn


@pytest.fixture
def ducklake(_core):
    """A fresh lake for every koan: schema c14 and s3://lake/c14/ emptied, then attached."""
    with psycopg.connect(CORE_DSN, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS c14 CASCADE")
        conn.execute("CREATE SCHEMA c14")
    empty_prefix("c14")
    conn = attach_lake()
    yield conn
    conn.close()


def bucket(conn):
    """The file names under s3://lake/c14/, sorted."""
    rows = conn.execute(f"SELECT file FROM glob('{DATA_PATH}**') ORDER BY file").fetchall()
    return [path.rsplit("/", 1)[-1] for (path,) in rows]


def inlined(pg, kind):
    """How many rows sit in Postgres tables named ducklake_inlined_<kind>_*: data or delete."""
    tables = pg.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'c14' AND table_name ~ %s",
        [f"^ducklake_inlined_{kind}_[0-9]"],
    ).fetchall()
    return sum(pg.execute(f"SELECT count(*) FROM {name}").fetchone()[0] for (name,) in tables)


def test_the_catalog_is_tables_in_postgres(pg, ducklake):
    """ATTACH created the catalog. How many tables named ducklake_% are in schema c14, and how
    many in any other schema?"""
    (here,) = pg.execute(
        "SELECT count(*) FROM information_schema.tables "
        "WHERE table_schema = 'c14' AND table_name LIKE 'ducklake%'"
    ).fetchone()
    (elsewhere,) = pg.execute(
        "SELECT count(*) FROM information_schema.tables "
        "WHERE table_schema <> 'c14' AND table_name LIKE 'ducklake%'"
    ).fetchone()
    assert here == _a(29)
    assert elsewhere == _a(0)


def test_the_bucket_holds_only_data(ducklake):
    """Create a table and insert 100 rows twice. Chapter 10's Iceberg table had metadata JSON,
    manifest lists and manifests besides its Parquet. How many files are in the bucket now, and
    which file endings?"""
    ducklake.execute("CREATE TABLE lake.trips (id int, city varchar)")
    ducklake.execute("INSERT INTO lake.trips SELECT range, 'Kisumu' FROM range(100)")
    ducklake.execute("INSERT INTO lake.trips SELECT range, 'Nairobi' FROM range(100, 200)")
    files = bucket(ducklake)
    assert len(files) == _a(2)
    assert {name.rsplit(".", 1)[-1] for name in files} == _a({"parquet"})


def test_every_commit_is_a_row(pg, ducklake):
    """lake.snapshots() lists the commits, and changes says what each did. List (snapshot_id,
    the one key of changes). What is the highest snapshot_id in Postgres's ducklake_snapshot?"""
    ducklake.execute("CREATE TABLE lake.trips (id int)")
    ducklake.execute("INSERT INTO lake.trips SELECT range FROM range(100)")
    ducklake.execute("INSERT INTO lake.trips SELECT range FROM range(100, 150)")
    commits = [
        (snapshot, next(iter(changes)))
        for snapshot, changes in ducklake.execute(
            "SELECT snapshot_id, changes FROM lake.snapshots() ORDER BY snapshot_id"
        ).fetchall()
    ]
    (newest,) = pg.execute("SELECT max(snapshot_id) FROM ducklake_snapshot").fetchone()
    assert commits[:2] == [(0, "schemas_created"), (1, "tables_created")]
    assert commits[2:] == _a([(2, "tables_inserted_into"), (3, "tables_inserted_into")])
    assert newest == _a(3)


def live_files(pg, table):
    # >>> answer
    rows = pg.execute(
        "SELECT f.record_count FROM ducklake_data_file f "
        "JOIN ducklake_table t ON t.table_id = f.table_id "
        "WHERE t.table_name = %s AND t.end_snapshot IS NULL AND f.end_snapshot IS NULL "
        "ORDER BY f.data_file_id",
        [table],
    ).fetchall()
    return [count for (count,) in rows]
    # <<<


def test_the_files_of_a_table_are_rows(pg, ducklake):
    """Implement live_files above, in SQL on pg. Join ducklake_data_file to ducklake_table on
    table_id. Keep the rows whose table_name is table and whose end_snapshot is NULL, in both
    tables. Return the files' record_count as a list of ints, ordered by data_file_id."""
    ducklake.execute("CREATE TABLE lake.trips (id int)")
    ducklake.execute("INSERT INTO lake.trips SELECT range FROM range(100)")
    ducklake.execute("INSERT INTO lake.trips SELECT range FROM range(100, 150)")
    ducklake.execute("CREATE TABLE lake.other (id int)")
    ducklake.execute("INSERT INTO lake.other SELECT range FROM range(30)")
    assert live_files(pg, "trips") == [100, 50]
    assert live_files(pg, "other") == [30]


def test_time_travel_reads_an_older_snapshot(ducklake):
    """Same three commits as before: create at 1, 100 rows at 2, 50 more at 3. How many rows
    does each version show?"""
    ducklake.execute("CREATE TABLE lake.trips (id int)")
    ducklake.execute("INSERT INTO lake.trips SELECT range FROM range(100)")
    ducklake.execute("INSERT INTO lake.trips SELECT range FROM range(100, 150)")
    counts = [
        ducklake.execute(f"SELECT count(*) FROM lake.trips AT (VERSION => {v})").fetchone()[0]
        for v in (1, 2, 3)
    ]
    assert counts == _a([0, 100, 150])


def test_ten_rows_stay_in_postgres(pg, ducklake):
    """Insert 10 rows, then 11. After each, how many files are in the bucket, and how many rows
    are inlined in Postgres?"""
    ducklake.execute("CREATE TABLE lake.pings (id int)")
    ducklake.execute("INSERT INTO lake.pings SELECT range FROM range(10)")
    after_ten = (len(bucket(ducklake)), inlined(pg, "data"))
    ducklake.execute("INSERT INTO lake.pings SELECT range FROM range(11)")
    after_eleven = (len(bucket(ducklake)), inlined(pg, "data"))
    assert after_ten == _a((0, 10))
    assert after_eleven == _a((1, 10))


def test_flush_writes_inlined_rows_to_parquet(pg, ducklake):
    """Three inserts of 2 rows are inlined. Flush. How many files and inlined rows are there
    now? What key does the newest snapshot's changes have? How many rows does version 3 show?"""
    ducklake.execute("CREATE TABLE lake.pings (id int)")
    for start in (0, 2, 4):
        ducklake.execute(f"INSERT INTO lake.pings VALUES ({start}), ({start + 1})")
    assert (len(bucket(ducklake)), inlined(pg, "data")) == (0, 6)
    ducklake.execute("CALL ducklake_flush_inlined_data('lake')")
    (changes,) = ducklake.execute(
        "SELECT changes FROM lake.snapshots() ORDER BY snapshot_id DESC LIMIT 1"
    ).fetchone()
    (at_three,) = ducklake.execute("SELECT count(*) FROM lake.pings AT (VERSION => 3)").fetchone()
    assert (len(bucket(ducklake)), inlined(pg, "data")) == _a((1, 0))
    assert list(changes) == _a(["flushed_inlined"])
    assert at_three == _a(4)


def test_a_small_delete_is_a_row_a_big_one_a_file(pg, ducklake):
    """100 rows sit in one file. Delete 3 rows, then 50. After each, how many files are in the
    bucket and how many deletes are inlined? Does the data file still count 100 rows?"""
    ducklake.execute("CREATE TABLE lake.trips (id int)")
    ducklake.execute("INSERT INTO lake.trips SELECT range FROM range(100)")
    ducklake.execute("DELETE FROM lake.trips WHERE id < 3")
    small = (len(bucket(ducklake)), inlined(pg, "delete"))
    ducklake.execute("DELETE FROM lake.trips WHERE id BETWEEN 10 AND 59")
    big = (len(bucket(ducklake)), inlined(pg, "delete"))
    (rows,) = ducklake.execute("SELECT count(*) FROM lake.trips").fetchone()
    assert small == _a((1, 3))
    assert big == _a((2, 3))
    assert [name.endswith("-delete.parquet") for name in bucket(ducklake)].count(True) == _a(1)
    assert live_files(pg, "trips") == _a([100])
    assert rows == 47


def test_merge_then_clean_up(pg, ducklake):
    """Four inserts of 50 rows make four files. Merge them. How many rows does the live file hold,
    and how many files are in the bucket? Clean up old files. How many are left? Does version 3
    still show 100 rows?"""
    ducklake.execute("CREATE TABLE lake.trips (id int)")
    for start in range(0, 200, 50):
        ducklake.execute(f"INSERT INTO lake.trips SELECT range FROM range({start}, {start + 50})")
    assert live_files(pg, "trips") == [50, 50, 50, 50]
    ducklake.execute("CALL ducklake_merge_adjacent_files('lake', 'trips')")
    merged = (live_files(pg, "trips"), len(bucket(ducklake)))
    ducklake.execute("CALL ducklake_cleanup_old_files('lake', cleanup_all => true)")
    (at_three,) = ducklake.execute("SELECT count(*) FROM lake.trips AT (VERSION => 3)").fetchone()
    assert merged == _a(([200], 5))
    assert len(bucket(ducklake)) == _a(1)
    assert at_three == _a(100)


def test_an_expired_snapshot_is_gone(ducklake):
    """Expire snapshot 2 by its version. Reading version 2 is refused: what does DuckDB say? And
    how many rows does version 3 still show?"""
    ducklake.execute("CREATE TABLE lake.trips (id int)")
    ducklake.execute("INSERT INTO lake.trips SELECT range FROM range(100)")
    ducklake.execute("INSERT INTO lake.trips SELECT range FROM range(100, 150)")
    ducklake.execute("CALL ducklake_expire_snapshots('lake', versions => [2])")
    with pytest.raises(Exception) as refused:
        ducklake.execute("SELECT count(*) FROM lake.trips AT (VERSION => 2)")
    (at_three,) = ducklake.execute("SELECT count(*) FROM lake.trips AT (VERSION => 3)").fetchone()
    assert _a("No snapshot found at version 2") in str(refused.value)
    assert at_three == _a(150)


def test_checkpoint_runs_the_maintenance(pg, ducklake):
    """Four inserts of 20 rows, three inlined inserts of 1, and a stray file nobody committed.
    Docker's clock can run ahead of yours, so the koan sets both ages to -1 minute: older than a
    minute from now, which is everything. CHECKPOINT flushes, expires, merges, cleans up and
    deletes orphans. Which snapshots are left, by what they did? How many files, inlined rows,
    and rows?"""
    ducklake.execute("CREATE TABLE lake.trips (id int)")
    for start in range(0, 80, 20):
        ducklake.execute(f"INSERT INTO lake.trips SELECT range FROM range({start}, {start + 20})")
    for one in (100, 101, 102):
        ducklake.execute(f"INSERT INTO lake.trips VALUES ({one})")
    ducklake.execute(f"COPY (SELECT 1 AS id) TO '{DATA_PATH}main/trips/stray.parquet'")
    assert (len(bucket(ducklake)), inlined(pg, "data")) == (5, 3)
    ducklake.execute("CALL lake.set_option('expire_older_than', '-1 minute')")
    ducklake.execute("CALL lake.set_option('delete_older_than', '-1 minute')")
    ducklake.execute("CHECKPOINT lake")
    left = [
        next(iter(changes))
        for (changes,) in ducklake.execute(
            "SELECT changes FROM lake.snapshots() ORDER BY snapshot_id"
        ).fetchall()
    ]
    (rows,) = ducklake.execute("SELECT count(*) FROM lake.trips").fetchone()
    assert left == _a(["flushed_inlined", "merge_adjacent"])
    assert (len(bucket(ducklake)), inlined(pg, "data")) == _a((1, 0))
    assert rows == _a(83)


def files_holding(pg, table, column, value):
    # >>> answer
    rows = pg.execute(
        "SELECT s.min_value, s.max_value FROM ducklake_file_column_stats s "
        "JOIN ducklake_data_file f ON f.data_file_id = s.data_file_id "
        "JOIN ducklake_table t ON t.table_id = f.table_id "
        "JOIN ducklake_column c ON c.table_id = t.table_id AND c.column_id = s.column_id "
        "WHERE t.table_name = %s AND c.column_name = %s "
        "AND t.end_snapshot IS NULL AND f.end_snapshot IS NULL AND c.end_snapshot IS NULL",
        [table, column],
    ).fetchall()
    return sum(1 for low, high in rows if int(low) <= value <= int(high))
    # <<<


def write_events(conn, table, sort):
    """20,000 shuffled ids. Small row groups and a small target size make about five files."""
    conn.execute("SET threads = 1")
    conn.execute(f"CREATE TABLE lake.{table} (id int, pad varchar)")
    for option, value in (("target_file_size", "100KB"), ("parquet_row_group_size", "2000")):
        conn.execute(f"CALL lake.set_option('{option}', '{value}', table_name => '{table}')")
    if sort:
        conn.execute(f"ALTER TABLE lake.{table} SET SORTED BY (id)")
    conn.execute(
        f"INSERT INTO lake.{table} SELECT (range * 7919) % 20000, md5(range::varchar) "
        "FROM range(20000)"
    )


def test_sorted_files_skip_more(pg, ducklake):
    """Implement files_holding above, in SQL on pg. ducklake_file_column_stats has one row per
    file and column, with min_value and max_value as text. Join it to ducklake_data_file on
    data_file_id, to ducklake_table on table_id, and to ducklake_column on table_id and column_id.
    Select min_value and max_value of the live rows (end_snapshot IS NULL in each table) for this
    table and column. Then, in Python, count the files with int(min_value) <= value <=
    int(max_value). A reader must open each one."""
    write_events(ducklake, "shuffled", sort=False)
    write_events(ducklake, "sorted", sort=True)
    shuffled_files = len(live_files(pg, "shuffled"))
    assert shuffled_files > 1
    assert files_holding(pg, "shuffled", "id", 10000) == shuffled_files
    assert files_holding(pg, "sorted", "id", 10000) == 1


def test_a_second_client_sees_the_same_lake(ducklake):
    """A second DuckDB attaches the same Postgres schema, without DATA_PATH. How many rows does
    it see? It inserts 5 more. How many does the first one see now?"""
    ducklake.execute("CREATE TABLE lake.trips (id int)")
    ducklake.execute("INSERT INTO lake.trips SELECT range FROM range(100)")
    other = attach_lake(data_path=False)
    try:
        (seen,) = other.execute("SELECT count(*) FROM lake.trips").fetchone()
        other.execute("INSERT INTO lake.trips SELECT range FROM range(5)")
    finally:
        other.close()
    (now,) = ducklake.execute("SELECT count(*) FROM lake.trips").fetchone()
    assert seen == _a(100)
    assert now == _a(105)


def test_appends_retry_and_alters_conflict(ducklake):
    """Two writers each insert one row, the first inside a transaction that commits last. Both
    take the next snapshot id; DuckLake retries the second. How many rows land? Then both add
    the same column the same way. What does the first commit say?"""
    ducklake.execute("CREATE TABLE lake.trips (id int)")
    other = attach_lake(data_path=False)
    try:
        ducklake.execute("BEGIN")
        ducklake.execute("INSERT INTO lake.trips VALUES (1)")
        other.execute("INSERT INTO lake.trips VALUES (2)")
        ducklake.execute("COMMIT")
        (rows,) = ducklake.execute("SELECT count(*) FROM lake.trips").fetchone()
        ducklake.execute("BEGIN")
        ducklake.execute("ALTER TABLE lake.trips ADD COLUMN note varchar")
        other.execute("ALTER TABLE lake.trips ADD COLUMN note varchar")
        with pytest.raises(Exception) as refused:
            ducklake.execute("COMMIT")
    finally:
        other.close()
    assert rows == _a(2)
    assert _a("Transaction conflict") in str(refused.value)
