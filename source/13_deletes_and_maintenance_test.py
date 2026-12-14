"""Deletes and maintenance.

Iceberg never edits a data file. A DELETE marks rows, and how depends on the
format version. In v2 DuckDB writes a position delete file: Parquet rows of
(file_path, pos). In v3 it writes a deletion vector, a bitmap in a Puffin file,
at most one per data file, so a second delete merges into it. That is
merge-on-read: readers apply the marks. Copy-on-write rewrites the data file
without the rows. DuckDB 2.0.1 does that for DELETE when the table property
write.delete.mode is copy-on-write, though its docs still say it cannot.

Deleted is not erased. The old data file stays, and a snapshot that lists it
still reads the row. Each commit also writes new files, so many small commits
leave many small files. iceberg_rewrite_data_files compacts them and applies
the deletes. It is one more commit, and the old files stay.

iceberg_expire_snapshots drops old snapshots from the metadata and refuses the
current one. In DuckDB 2.0.1 it deletes no files. Files no snapshot lists are
orphans, and the Lakekeeper here has no task that removes them, so you list
and delete them yourself.

To erase a row: delete it, rewrite, expire, remove orphans. The rewrite's
manifest still lists the old file as DELETED with its column bounds, so the
round is done twice.

Read more:
https://iceberg.apache.org/spec/#row-level-deletes
https://iceberg.apache.org/docs/latest/maintenance/#delete-orphan-files
https://duckdb.org/docs/2.0/core_extensions/iceberg/iceberg_functions.html#iceberg_rewrite_data_files
https://www.youtube.com/watch?v=y_uSHuQyWQk&t=360s
"""

import duckdb
import pytest
from pyarrow.fs import S3FileSystem

from conftest import __
from stack import S3_ENDPOINT, S3_KEY, S3_SECRET


def make_people(catalog, table, version=2, rows=100):
    """One commit of rows id 0..rows-1, so row id n sits at position n of one data file."""
    catalog.execute(
        f"CREATE TABLE cat.c13.{table} (id int, email varchar) WITH ('format-version' = {version})"
    )
    catalog.execute(
        f"INSERT INTO cat.c13.{table} SELECT i, 'user' || i || '@ex.com' "
        f"FROM range({rows}) t(i)"
    )


def files(catalog, table):
    """(content, file_format, record_count) of the current snapshot; content 1 is deletes."""
    return catalog.execute(
        "SELECT content, file_format, record_count "
        f"FROM iceberg_files(cat.c13.{table}) ORDER BY content, file_path"
    ).fetchall()


def paths(catalog, table, content):
    return [
        path
        for (path,) in catalog.execute(
            f"SELECT file_path FROM iceberg_files(cat.c13.{table}) WHERE content = {content} "
            "ORDER BY file_path"
        ).fetchall()
    ]


def location(catalog, table):
    (folder,) = catalog.execute(
        f"SELECT metadata.location FROM iceberg_load_table_response(cat.c13.{table})"
    ).fetchone()
    return folder


def in_bucket(catalog, table, pattern):
    folder = location(catalog, table)
    return [
        file
        for (file,) in catalog.execute(
            f"SELECT file FROM glob('{folder}/{pattern}') ORDER BY file"
        ).fetchall()
    ]


def snapshots(catalog, table):
    """(sequence_number, snapshot_id, timestamp_ms), oldest first."""
    return catalog.execute(
        "SELECT sequence_number, snapshot_id, timestamp_ms "
        f"FROM iceberg_snapshots(cat.c13.{table}) ORDER BY sequence_number"
    ).fetchall()


def test_the_format_version_picks_the_delete_file(catalog):
    """Delete row 7 from a v2 table and from a v3 table. Which files does each current snapshot
    list? The v3 delete file names its data file in referenced_data_file: is it the table's one
    data file?"""
    for version in (2, 3):
        make_people(catalog, f"once_v{version}", version=version)
        catalog.execute(f"DELETE FROM cat.c13.once_v{version} WHERE id = 7")
    (named,) = catalog.execute(
        "SELECT referenced_data_file FROM iceberg_files(cat.c13.once_v3) WHERE content = 1"
    ).fetchone()
    assert files(catalog, "once_v2") == _a([(0, "parquet", 100), (1, "parquet", 1)])
    assert files(catalog, "once_v3") == _a([(0, "parquet", 100), (1, "puffin", 1)])
    assert (named == paths(catalog, "once_v3", content=0)[0]) is _a(True)


def test_v3_keeps_one_vector_per_data_file(catalog):
    """Delete two rows, one statement each, from a v2 and a v3 table. How many delete files does
    each list, and how many rows does the v3 vector mark?"""
    for version in (2, 3):
        make_people(catalog, f"twice_v{version}", version=version)
        for row in (7, 8):
            catalog.execute(f"DELETE FROM cat.c13.twice_v{version} WHERE id = {row}")
    v2_deletes = [f for f in files(catalog, "twice_v2") if f[0] == 1]
    v3_deletes = [f for f in files(catalog, "twice_v3") if f[0] == 1]
    assert len(v2_deletes) == _a(2)
    assert v3_deletes == _a([(1, "puffin", 2)])


def test_copy_on_write_rewrites_the_data_file(catalog):
    """Set write.delete.mode to copy-on-write, then delete one row. Which files does the current
    snapshot list, which operation did the snapshot record, and how many data files sit in the
    bucket?"""
    make_people(catalog, "cow")
    catalog.execute(
        "CALL set_iceberg_table_properties(cat.c13.cow, {'write.delete.mode': 'copy-on-write'})"
    )
    catalog.execute("DELETE FROM cat.c13.cow WHERE id = 7")
    *_, (_, newest, _) = snapshots(catalog, "cow")
    (operation,) = catalog.execute(
        f"SELECT operation FROM iceberg_snapshots(cat.c13.cow) WHERE snapshot_id = {newest}"
    ).fetchone()
    assert files(catalog, "cow") == _a([(0, "parquet", 99)])
    assert operation == _a("overwrite")
    assert len(in_bucket(catalog, "cow", "data/*.parquet")) == _a(2)


def test_deleted_is_not_erased(catalog):
    """Delete row 7. Read the first snapshot with time travel, and read the old data file
    straight from the bucket. Does either still hold the row?"""
    make_people(catalog, "not_erased")
    (old_file,) = paths(catalog, "not_erased", content=0)
    ((_, first, _),) = snapshots(catalog, "not_erased")
    catalog.execute("DELETE FROM cat.c13.not_erased WHERE id = 7")
    travelled = catalog.execute(
        f"SELECT email FROM cat.c13.not_erased AT (VERSION => {first}) WHERE id = 7"
    ).fetchall()
    (in_file,) = catalog.execute(
        f"SELECT count(*) FROM read_parquet('{old_file}') WHERE id = 7"
    ).fetchone()
    assert travelled == _a([("user7@ex.com",)])
    assert in_file == _a(1)


def make_drip(catalog, table, commits=10):
    """One row per commit, the way a careless pipeline writes."""
    catalog.execute(f"CREATE TABLE cat.c13.{table} (id int, email varchar)")
    for i in range(commits):
        catalog.execute(f"INSERT INTO cat.c13.{table} VALUES ({i}, 'user{i}@ex.com')")


def test_small_commits_make_small_files(catalog):
    """Ten single-row inserts. How many data files and snapshots does the table have? To read
    ten rows, a reader opens the manifest list, then how many manifests, then the data files?"""
    make_drip(catalog, "drip")
    (manifests,) = catalog.execute(
        "SELECT count(*) FROM iceberg_manifests(cat.c13.drip)"
    ).fetchone()
    assert len(paths(catalog, "drip", content=0)) == _a(10)
    assert len(snapshots(catalog, "drip")) == _a(10)
    assert manifests == _a(10)


def compact(catalog, table):
    """(rewritten data files, added data files, removed delete files)."""
    return catalog.execute(
        "SELECT rewritten_data_files_count, added_data_files_count, removed_delete_files_count "
        f"FROM iceberg_rewrite_data_files('cat.c13.{table}')"
    ).fetchall()[0]


def test_compaction_rewrites_small_files(catalog):
    """Ten single-row inserts and one delete, then compaction. What does the rewrite report,
    which files does the current snapshot list, and how many Parquet files are in data/?"""
    make_drip(catalog, "compact")
    catalog.execute("DELETE FROM cat.c13.compact WHERE id = 3")
    report = compact(catalog, "compact")
    assert report == _a((10, 1, 1))
    assert files(catalog, "compact") == _a([(0, "parquet", 9)])
    assert len(in_bucket(catalog, "compact", "data/*.parquet")) == _a(12)


def expire(catalog, table, **option):
    ((name, value),) = option.items()
    return catalog.execute(
        f"SELECT deleted_snapshots, retained_snapshots "
        f"FROM iceberg_expire_snapshots('cat.c13.{table}', {name} := {value})"
    ).fetchall()[0]


def test_expiry_refuses_the_current_snapshot(catalog):
    """Expire the current snapshot by id: refused. Then expire the first of three. How many
    snapshots are deleted and retained?"""
    make_drip(catalog, "keep_current", commits=3)
    (_, first, _), _, (_, current, _) = snapshots(catalog, "keep_current")
    with pytest.raises(duckdb.InvalidInputException, match="still referenced"):
        expire(catalog, "keep_current", snapshot_ids=f"[{current}]")
    assert expire(catalog, "keep_current", snapshot_ids=f"[{first}]") == _a((1, 2))


def test_expiry_by_age(catalog):
    """Four commits. Expire every snapshot older than the third one's timestamp. What comes back,
    and can time travel still reach the first snapshot?"""
    make_drip(catalog, "by_age", commits=4)
    (_, first, t1), (_, _, t2), (_, _, t3), (_, _, t4) = snapshots(catalog, "by_age")
    assert t1 < t2 < t3 < t4
    assert expire(catalog, "by_age", older_than=f"TIMESTAMP '{t3}'") == _a((2, 2))
    with pytest.raises(duckdb.Error, match="Could not find snapshot"):
        catalog.execute(f"SELECT * FROM cat.c13.by_age AT (VERSION => {first})").fetchall()


def expire_all_but_current(catalog, table):
    (current,) = catalog.execute(
        f"SELECT snapshot_id FROM iceberg_refs(cat.c13.{table}) WHERE name = 'main'"
    ).fetchone()
    old = [snapshot_id for _, snapshot_id, _ in snapshots(catalog, table) if snapshot_id != current]
    if old:
        expire(catalog, table, snapshot_ids=str(old))


def test_expiry_leaves_the_files(catalog):
    """Compact ten small files, then expire every snapshot but the current one. How many
    snapshots are left, and how many Parquet files are still in data/?"""
    make_drip(catalog, "leftovers")
    catalog.execute("DELETE FROM cat.c13.leftovers WHERE id = 3")
    compact(catalog, "leftovers")
    expire_all_but_current(catalog, "leftovers")
    assert len(snapshots(catalog, "leftovers")) == _a(1)
    assert len(in_bucket(catalog, "leftovers", "data/*.parquet")) == _a(12)


def remove(files_to_remove):
    s3 = S3FileSystem(
        access_key=S3_KEY, secret_key=S3_SECRET, endpoint_override=S3_ENDPOINT, scheme="http",
        region="us-east-1",
    )
    for path in files_to_remove:
        s3.delete_file(path.removeprefix("s3://"))


def orphan_files(catalog, table):
    # >>> answer
    table_name = f"cat.c13.{table}"
    listed = {
        manifest_list
        for (manifest_list,) in catalog.execute(
            f"SELECT manifest_list FROM iceberg_snapshots({table_name})"
        ).fetchall()
    }
    for _, snapshot_id, _ in snapshots(catalog, table):
        for query in (
            f"SELECT file_path FROM iceberg_files({table_name}, snapshot_from_id := {snapshot_id})",
            f"SELECT path FROM iceberg_manifests({table_name}, snapshot_from_id := {snapshot_id})",
        ):
            listed = listed | {path for (path,) in catalog.execute(query).fetchall()}
    return [
        file
        for file in in_bucket(catalog, table, "**")
        if file not in listed and not file.endswith(".metadata.json")
    ]
    # <<<


def test_orphans_are_files_no_snapshot_lists(catalog):
    """Implement orphan_files above. Collect every path a remaining snapshot lists: for every
    snapshot, the manifest_list column of iceberg_snapshots(cat.c13.<table>); then for each
    snapshot id, the file_path column of iceberg_files(cat.c13.<table>, snapshot_from_id := id)
    and the path column of iceberg_manifests(cat.c13.<table>, snapshot_from_id := id). Return
    every file in the table's folder, in_bucket(catalog, table, "**"), that is not listed and
    does not end in .metadata.json."""
    make_drip(catalog, "orphans")
    catalog.execute("DELETE FROM cat.c13.orphans WHERE id = 3")
    compact(catalog, "orphans")
    before = sorted(catalog.execute("SELECT * FROM cat.c13.orphans").fetchall())
    assert orphan_files(catalog, "orphans") == []
    expire_all_but_current(catalog, "orphans")
    remove(orphan_files(catalog, "orphans"))
    assert in_bucket(catalog, "orphans", "data/*") == paths(catalog, "orphans", content=0)
    assert sorted(catalog.execute("SELECT * FROM cat.c13.orphans").fetchall()) == before


def holders(catalog, table, email):
    """Which kinds of file in the table's folder still hold the email: data or manifest."""
    found = set()
    for file in in_bucket(catalog, table, "**"):
        if file.endswith(".parquet") and not file.endswith("-deletes.parquet"):
            sql = f"SELECT count(*) FROM read_parquet('{file}') WHERE email = $1"
            kind = "data"
        elif file.endswith(".avro") and "/snap-" not in file:
            sql = (
                f"SELECT count(*) FROM read_avro('{file}') "
                "WHERE list_contains(map_values(data_file.lower_bounds), $1::BLOB) "
                "OR list_contains(map_values(data_file.upper_bounds), $1::BLOB)"
            )
            kind = "manifest"
        else:
            continue
        if catalog.execute(sql, [email]).fetchone()[0]:
            found = found | {kind}
    return sorted(found)


def erase_round(catalog, table):
    catalog.execute(
        f"SELECT * FROM iceberg_rewrite_data_files('cat.c13.{table}', rewrite_all := true)"
    ).fetchall()
    expire_all_but_current(catalog, table)
    remove(orphan_files(catalog, table))


def test_bounds_remember_an_erased_value(catalog):
    """A manifest keeps each column's lower and upper bound per data file, cut to 16 characters.
    user0@ex.com is shorter, and the lowest email in its file. Delete user0, then rewrite,
    expire and remove orphans once. Which kinds of file still hold the address? Which status
    has the current manifest entry that holds it?"""
    make_people(catalog, "bounds", rows=3)
    catalog.execute("INSERT INTO cat.c13.bounds VALUES (3, 'user3@ex.com')")
    catalog.execute("DELETE FROM cat.c13.bounds WHERE email = 'user0@ex.com'")
    erase_round(catalog, "bounds")
    left = holders(catalog, "bounds", "user0@ex.com")
    statuses = {
        status
        for (manifest,) in catalog.execute("SELECT path FROM iceberg_manifests(cat.c13.bounds)")
        .fetchall()
        for (status,) in catalog.execute(
            f"SELECT status FROM read_avro('{manifest}') "
            "WHERE list_contains(map_values(data_file.lower_bounds), 'user0@ex.com'::BLOB)"
        ).fetchall()
    }
    assert left == _a(["manifest"])
    assert statuses == _a({2})


def erase(catalog, table, email):
    # >>> answer
    catalog.execute(f"DELETE FROM cat.c13.{table} WHERE email = '{email}'")
    for _ in range(2):
        erase_round(catalog, table)
    # <<<


def test_erase_for_good(catalog):
    """Implement erase above, the checklist for a request to forget someone. Delete the rows with
    that email from cat.c13.<table>. Then call erase_round twice: each rewrites every data file,
    expires every snapshot but the current one, and removes the orphans. The first round
    leaves the DELETED manifest entry; the second drops it."""
    make_people(catalog, "forget", rows=3)
    catalog.execute("INSERT INTO cat.c13.forget VALUES (3, 'user3@ex.com')")
    assert holders(catalog, "forget", "user0@ex.com") == ["data", "manifest"]
    erase(catalog, "forget", "user0@ex.com")
    assert holders(catalog, "forget", "user0@ex.com") == []
    assert catalog.execute("SELECT id FROM cat.c13.forget ORDER BY id").fetchall() == [
        (1,), (2,), (3,)
    ]
    assert len(snapshots(catalog, "forget")) == 1
