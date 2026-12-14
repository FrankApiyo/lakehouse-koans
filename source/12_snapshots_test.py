"""Snapshots.

Every commit to an Iceberg table makes a snapshot: an id, a parent id, a
timestamp, a sequence number, and a manifest list that names the table's files
at that moment. Creating a table makes none. Old snapshots stay in the metadata,
so a reader can ask for the table as it was. In DuckDB that is time travel:
AT (VERSION => snapshot id) or AT (TIMESTAMP => t), which picks the last
snapshot at or before t.

Columns are tracked by field id, not by name. A data file stores the id with
each column. Adding, renaming or dropping a column changes only the schema in
the metadata: no snapshot, no data file rewritten. A renamed column keeps its id.
A column dropped and added again gets a new id, so the old values do not come
back. An old snapshot is read with the schema it was written with.

A partition spec turns a column into a partition value with a transform:
month(day) is the number of months since 1970-01. The spec can change. Old files
keep the spec they were written with, new files use the new one, and a query
reads both.

The table's current snapshot is a pointer, the main branch. A rollback moves
that pointer back and deletes nothing, so the newest snapshot by sequence
number is not always the current one. In the video, DuckDB read the newest
snapshot after Trino rolled back. Here, DuckDB 2.0.1 reads the current one.

Read more:
https://iceberg.apache.org/spec/#schema-evolution
https://duckdb.org/docs/2.0/core_extensions/iceberg/overview.html#time-travel-1
https://duckdb.org/docs/2.0/core_extensions/iceberg/iceberg_functions.html#iceberg_rollback_to_snapshot
https://www.youtube.com/watch?v=a-yQ_-xKaKQ&t=628s
"""

from datetime import timedelta

import duckdb
import pytest

from conftest import __


def snapshots(catalog, table):
    """(sequence_number, snapshot_id, parent_id, timestamp_ms, operation), oldest first."""
    return catalog.execute(
        "SELECT sequence_number, snapshot_id, parent_id, timestamp_ms, operation "
        f"FROM iceberg_snapshots(cat.c12.{table}) ORDER BY sequence_number"
    ).fetchall()


def data_files(catalog, table):
    return sorted(
        path
        for (path,) in catalog.execute(
            f"SELECT file_path FROM iceberg_files(cat.c12.{table}) WHERE content = 0"
        ).fetchall()
    )


def rows(catalog, sql):
    return catalog.execute(sql).fetchall()


TRIPS = ((1, "Nairobi"), (2, "Kisumu"), (3, "Mombasa"))


def make_trips(catalog, table):
    """A table with one trip per commit: three inserts, three snapshots."""
    catalog.execute(f"CREATE TABLE cat.c12.{table} (id int, city varchar)")
    for trip_id, city in TRIPS:
        catalog.execute(f"INSERT INTO cat.c12.{table} VALUES ({trip_id}, '{city}')")


def test_snapshots_form_a_chain(catalog):
    """Three inserts, one row each, make three snapshots. Is each one's parent the snapshot
    before it? Each summary also keeps running totals: what does total-records say in each?"""
    make_trips(catalog, "commits")
    found = snapshots(catalog, "commits")
    ids = [snapshot_id for _, snapshot_id, *_ in found]
    parents = [parent_id for _, _, parent_id, *_ in found]
    totals = [
        total
        for (total,) in catalog.execute(
            "SELECT summary['total-records'] FROM iceberg_snapshots(cat.c12.commits) "
            "ORDER BY sequence_number"
        ).fetchall()
    ]
    assert len(found) == 3
    assert (parents == [None, *ids[:-1]]) is _a(True)
    assert totals == _a(["1", "2", "3"])


def test_time_travel_by_snapshot_id(catalog):
    """AT (VERSION => id) reads the table as the first snapshot left it. Which rows are there?"""
    make_trips(catalog, "by_version")
    (_, first, *_), *_ = snapshots(catalog, "by_version")
    old = rows(catalog, f"SELECT * FROM cat.c12.by_version AT (VERSION => {first}) ORDER BY id")
    assert old == _a([(1, "Nairobi")])


def ids_as_of(catalog, table, moment):
    return [
        trip_id
        for (trip_id,) in rows(
            catalog,
            f"SELECT id FROM cat.c12.{table} AT (TIMESTAMP => TIMESTAMP '{moment}') ORDER BY id",
        )
    ]


def test_time_travel_by_timestamp(catalog):
    """AT (TIMESTAMP => t) picks the last snapshot at or before t. The koan reads the snapshot
    timestamps back instead of trusting a clock. Which ids are there at the second snapshot's
    time, and one millisecond before it? Before the first snapshot there is no table to read."""
    make_trips(catalog, "by_time")
    first, second, third = (timestamp for _, _, _, timestamp, _ in snapshots(catalog, "by_time"))
    assert first < second < third
    assert ids_as_of(catalog, "by_time", second) == _a([1, 2])
    assert ids_as_of(catalog, "by_time", second - timedelta(milliseconds=1)) == _a([1])
    with pytest.raises(duckdb.Error, match="Could not find snapshot at or before"):
        ids_as_of(catalog, "by_time", first - timedelta(milliseconds=1))


def schemas(catalog, table):
    """(schema_id, column name, field id) for every schema the table has had."""
    return catalog.execute(
        f"SELECT schema_id, name, field_id FROM iceberg_schemas(cat.c12.{table}) "
        "ORDER BY schema_id, field_id"
    ).fetchall()


def metadata_files(catalog, table):
    (folder,) = catalog.execute(
        f"SELECT metadata.location FROM iceberg_load_table_response(cat.c12.{table})"
    ).fetchone()
    return len(rows(catalog, f"SELECT file FROM glob('{folder}/metadata/*.metadata.json')"))


def test_a_schema_change_is_not_a_snapshot(catalog):
    """Add a column. How many snapshots does the table have now, which schema ids does it list,
    and how many new metadata files did the change write?"""
    make_trips(catalog, "add_fare")
    before = metadata_files(catalog, "add_fare")
    catalog.execute("ALTER TABLE cat.c12.add_fare ADD COLUMN fare int")
    schema_ids = sorted({schema_id for schema_id, _, _ in schemas(catalog, "add_fare")})
    assert len(snapshots(catalog, "add_fare")) == _a(3)
    assert schema_ids == _a([0, 1])
    assert metadata_files(catalog, "add_fare") - before == _a(1)


def test_adding_a_column_rewrites_no_data(catalog):
    """Add a column to a table with three data files. Are the data files the same paths as
    before? What does the new column hold for the old rows?"""
    make_trips(catalog, "no_rewrite")
    before = data_files(catalog, "no_rewrite")
    catalog.execute("ALTER TABLE cat.c12.no_rewrite ADD COLUMN fare int")
    fares = [fare for (fare,) in rows(catalog, "SELECT fare FROM cat.c12.no_rewrite ORDER BY id")]
    assert (data_files(catalog, "no_rewrite") == before) is _a(True)
    assert fares == _a([None, None, None])


def test_a_rename_keeps_the_field_id(catalog):
    """Rename city to town. Which field id does town have in the newest schema? Then read the
    first snapshot: which column names does it come back with?"""
    make_trips(catalog, "rename")
    (_, first, *_), *_ = snapshots(catalog, "rename")
    catalog.execute("ALTER TABLE cat.c12.rename RENAME COLUMN city TO town")
    newest = max(schema_id for schema_id, _, _ in schemas(catalog, "rename"))
    town = next(
        field for schema_id, name, field in schemas(catalog, "rename")
        if schema_id == newest and name == "town"
    )
    old = catalog.execute(f"SELECT * FROM cat.c12.rename AT (VERSION => {first})")
    assert town == _a(2)
    assert [column for column, *_ in old.description] == _a(["id", "city"])


def test_drop_and_add_is_a_new_column(catalog):
    """Drop city, then add a column called city again. Which field id does it get, and what does
    it hold for the three old rows? The data files still hold the old cities under field id 2."""
    make_trips(catalog, "readd")
    catalog.execute("ALTER TABLE cat.c12.readd DROP COLUMN city")
    catalog.execute("ALTER TABLE cat.c12.readd ADD COLUMN city varchar")
    (field,) = {f for _, name, f in schemas(catalog, "readd") if name == "city" and f != 2}
    cities = [city for (city,) in rows(catalog, "SELECT city FROM cat.c12.readd ORDER BY id")]
    assert field == _a(3)
    assert cities == _a([None, None, None])


def make_rides(catalog, table):
    catalog.execute(
        f"CREATE TABLE cat.c12.{table} (id int, day date, vendor varchar) "
        "PARTITIONED BY (month(day))"
    )
    catalog.execute(
        f"INSERT INTO cat.c12.{table} VALUES (1, DATE '2026-01-05', 'a'), "
        "(2, DATE '2026-01-20', 'b'), (3, DATE '2026-02-03', 'a')"
    )


def partition_files(catalog, table):
    """(spec_id, path below data/, record_count) for every data file."""
    return catalog.execute(
        "SELECT spec_id, regexp_extract(file_path, 'data/(.*)/[^/]+$', 1), record_count "
        f"FROM iceberg_files(cat.c12.{table}) ORDER BY file_path"
    ).fetchall()


def test_a_partition_value_is_a_transform(catalog):
    """The spec is month(day). What partition value does each file hold, and which folder did
    DuckDB write it to? Count the months from 1970-01 to 2026-01 yourself."""
    make_rides(catalog, "by_month")
    values = sorted(
        value["day_month"]
        for (value,) in rows(catalog, "SELECT partition FROM iceberg_files(cat.c12.by_month)")
    )
    folders = [folder for _, folder, _ in partition_files(catalog, "by_month")]
    assert values == _a([672, 673])
    assert folders == _a(["day_month=2026-01", "day_month=2026-02"])


def test_partition_evolution_keeps_old_files(catalog):
    """Change the spec to month(day) and vendor, then add two March rides. Which spec id does
    each file have, in path order, and how many rides by vendor a does one query find across
    both layouts?"""
    make_rides(catalog, "evolve")
    before = partition_files(catalog, "evolve")
    catalog.execute("ALTER TABLE cat.c12.evolve SET PARTITIONED BY (month(day), vendor)")
    catalog.execute(
        "INSERT INTO cat.c12.evolve VALUES (4, DATE '2026-03-03', 'a'), (5, DATE '2026-03-04', 'b')"
    )
    after = partition_files(catalog, "evolve")
    (vendor_a,) = catalog.execute(
        "SELECT count(*) FROM cat.c12.evolve WHERE vendor = 'a'"
    ).fetchone()
    assert after[:2] == before
    assert [spec for spec, _, _ in after] == _a([0, 0, 1, 1])
    assert vendor_a == _a(3)


def make_rollback(catalog, table):
    """Ten good rows, then one bad row, then a rollback to the good snapshot."""
    catalog.execute(f"CREATE TABLE cat.c12.{table} (id int)")
    catalog.execute(f"INSERT INTO cat.c12.{table} SELECT * FROM range(10)")
    ((_, good, *_),) = snapshots(catalog, table)
    catalog.execute(f"INSERT INTO cat.c12.{table} VALUES (-1)")
    catalog.execute(f"SELECT * FROM iceberg_rollback_to_snapshot('cat.c12.{table}', {good})")
    return good


def test_rollback_moves_the_pointer(catalog):
    """Roll back past a bad insert. How many rows does the table have, how many snapshots does
    it still list, and how many rows does a reader see if it takes the newest snapshot by
    sequence number?"""
    make_rollback(catalog, "undo")
    (count,) = catalog.execute("SELECT count(*) FROM cat.c12.undo").fetchone()
    *_, (_, newest, *_) = snapshots(catalog, "undo")
    (newest_count,) = catalog.execute(
        f"SELECT count(*) FROM cat.c12.undo AT (VERSION => {newest})"
    ).fetchone()
    assert count == _a(10)
    assert len(snapshots(catalog, "undo")) == _a(2)
    assert newest_count == _a(11)


def lineage(catalog, table):
    # >>> answer
    by_id = {
        snapshot_id: (seq, parent) for seq, snapshot_id, parent, _, _ in snapshots(catalog, table)
    }
    (current,) = catalog.execute(
        f"SELECT snapshot_id FROM iceberg_refs(cat.c12.{table}) WHERE name = 'main'"
    ).fetchone()
    found = []
    while current is not None:
        seq, current = by_id[current]
        found = [*found, seq]
    return found
    # <<<


def test_a_commit_after_rollback_starts_a_new_line(catalog):
    """Implement lineage above: the sequence numbers of the current snapshot and its ancestors,
    newest first. Find the current snapshot id in iceberg_refs(cat.c12.<table>), the row whose
    name is 'main'. Then follow parent_id through snapshots() until it is None. After a rollback
    and one more insert, the bad snapshot is in no line of the current table."""
    make_rollback(catalog, "new_line")
    catalog.execute("INSERT INTO cat.c12.new_line VALUES (10)")
    assert [seq for seq, *_ in snapshots(catalog, "new_line")] == [1, 2, 3]
    assert lineage(catalog, "new_line") == [3, 1]
