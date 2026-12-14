"""Iceberg anatomy.

An Iceberg table is a tree of files in the bucket. Chapter 01 showed its top:
the catalog names one metadata file. This chapter opens every file below it.

The metadata file is JSON, gzipped here, so it starts with the bytes 1f 8b.
It holds the format version, the table's UUID and location, the schemas, and
every snapshot. A schema gives each column a field id, and the Parquet files
store the same ids: readers match columns by id, not by name. metadata-log
lists the older metadata files; snapshot-log lists the snapshots in order.

Each snapshot names a manifest list: an Avro file with one row per manifest.
A manifest is an Avro file with one row per data file or delete file: its
path, its row count, and, per field id, a lower and an upper bound. A bound
is bytes: an int is 4 bytes, little-endian; a string is its UTF-8. A reader
skips a file when the value it wants lies outside the bounds. A new snapshot
writes a new manifest and reuses the old ones.

Writers never change a file. An insert adds a Parquet file. A delete here
adds a position delete file: rows of (file_path, pos) that name a data file
and a row in it, counted from 0. Every commit writes a new metadata file.
Old files stay until maintenance removes them (chapter 13).

DuckDB reads Avro with read_avro from its avro extension.

Read more:
https://www.youtube.com/watch?v=y_uSHuQyWQk&t=31s
https://iceberg.apache.org/spec/#manifests
https://iceberg.apache.org/spec/#binary-single-value-serialization
https://iceberg.apache.org/spec/#position-delete-files
"""

import gzip
import json
from urllib.request import urlopen

import pytest

from conftest import __
from stack import CATALOG_URL, WAREHOUSE
from stack.fixtures import attach_catalog


def without_metadata_log(conn):
    """Docker's clock can run a little ahead of this machine's. DuckDB would then take a commit
    it just made for one from the future and look for an older state in metadata-log."""
    conn.execute("SET iceberg_use_metadata_log = false")
    return conn


@pytest.fixture
def catalog(catalog):
    return without_metadata_log(catalog)


@pytest.fixture
def duck(duck):
    duck.execute("INSTALL avro; LOAD avro")
    return duck


def catalog_entry(table):
    with urlopen(f"{CATALOG_URL}/v1/config?warehouse={WAREHOUSE}") as response:
        prefix = json.load(response)["defaults"]["prefix"]
    with urlopen(f"{CATALOG_URL}/v1/{prefix}/namespaces/c10/tables/{table}") as response:
        return json.load(response)


@pytest.fixture(scope="module")
def trips(_catalog):
    """cat.c10.trips: created, two inserts, one delete. Four commits."""
    conn = without_metadata_log(attach_catalog())
    conn.execute("CREATE TABLE cat.c10.trips (id int, city varchar)")
    conn.execute("INSERT INTO cat.c10.trips VALUES (1, 'Kisumu'), (2, 'Nairobi'), (3, 'Mombasa')")
    conn.execute("INSERT INTO cat.c10.trips VALUES (10, 'Eldoret'), (11, 'Nakuru')")
    conn.execute("DELETE FROM cat.c10.trips WHERE id = 2")
    conn.close()
    return catalog_entry("trips")


def avro(duck, path):
    return duck.execute("SELECT * FROM read_avro(?)", [path]).fetchall()


def current_snapshot(metadata):
    return next(
        snapshot
        for snapshot in metadata["snapshots"]
        if snapshot["snapshot-id"] == metadata["current-snapshot-id"]
    )


def manifests(duck, metadata):
    """The current snapshot's manifest list, oldest manifest first."""
    rows = duck.execute(
        "SELECT manifest_path, content FROM read_avro(?) ORDER BY sequence_number",
        [current_snapshot(metadata)["manifest-list"]],
    ).fetchall()
    return rows


def entries(duck, metadata):
    """Every data_file struct in the current snapshot's manifests, oldest first."""
    return [
        data_file
        for path, _ in manifests(duck, metadata)
        for (data_file,) in duck.execute("SELECT data_file FROM read_avro(?)", [path]).fetchall()
    ]


def read_metadata(duck, path):
    # >>> answer
    (raw,) = duck.execute("SELECT content FROM read_blob(?)", [path]).fetchone()
    return json.loads(gzip.decompress(raw))
    # <<<


def test_the_table_lives_in_a_folder_named_by_its_uuid(trips):
    """The catalog's answer has the metadata file's path and the metadata itself. The table's
    folder is named after one field of the metadata. Which field, and what does the metadata
    file's name end with?"""
    metadata = trips["metadata"]
    folder = metadata["location"].rsplit("/", 1)[-1]
    field = next(key for key, value in metadata.items() if value == folder)
    assert trips["metadata-location"].startswith(metadata["location"] + "/metadata/")
    assert field == _a("table-uuid")
    assert trips["metadata-location"].endswith(_a(".gz.metadata.json"))


def test_the_metadata_file_is_gzip(duck, trips):
    """Read the raw bytes of the current metadata file. What are the first two?"""
    (raw,) = duck.execute(
        "SELECT content FROM read_blob(?)", [trips["metadata-location"]]
    ).fetchone()
    assert raw[:2] == _a(b"\x1f\x8b")


def test_read_the_metadata_file(duck, trips):
    """Implement read_metadata above. Read the file's bytes with
    duck.execute("SELECT content FROM read_blob(?)", [path]).fetchone(), gunzip them with
    gzip.decompress, and parse the JSON with json.loads. The catalog sent the same table."""
    metadata = read_metadata(duck, trips["metadata-location"])
    assert metadata["format-version"] == 2
    assert metadata["table-uuid"] == trips["metadata"]["table-uuid"]
    assert metadata["current-snapshot-id"] == trips["metadata"]["current-snapshot-id"]


def test_the_schema_names_each_field_by_id(duck, trips):
    """A schema lists fields with an id, a name and an Iceberg type. What are they for trips?
    Iceberg calls varchar string."""
    metadata = read_metadata(duck, trips["metadata-location"])
    (schema,) = metadata["schemas"]
    fields = [(field["id"], field["name"], field["type"]) for field in schema["fields"]]
    assert schema["schema-id"] == metadata["current-schema-id"]
    assert fields == _a([(1, "id", "int"), (2, "city", "string")])


def test_parquet_files_carry_the_field_ids(duck, trips):
    """Open the first data file with parquet_schema. Which field id does each column carry?"""
    first = entries(duck, trips["metadata"])[0]["file_path"]
    ids = duck.execute(
        "SELECT name, field_id FROM parquet_schema(?) WHERE field_id IS NOT NULL ORDER BY field_id",
        [first],
    ).fetchall()
    assert ids == _a([("id", 1), ("city", 2)])


def test_each_commit_after_create_is_a_snapshot(duck, trips):
    """Insert, insert, delete. List the snapshots by sequence number with their operation. How
    many have no parent, and is the current one the last?"""
    metadata = read_metadata(duck, trips["metadata-location"])
    snapshots = sorted(metadata["snapshots"], key=lambda s: s["sequence-number"])
    operations = [(s["sequence-number"], s["summary"]["operation"]) for s in snapshots]
    roots = [s for s in snapshots if "parent-snapshot-id" not in s]
    assert operations == _a([(1, "append"), (2, "append"), (3, "delete")])
    assert len(roots) == _a(1)
    assert (snapshots[-1]["snapshot-id"] == metadata["current-snapshot-id"]) is _a(True)


def test_every_commit_writes_a_metadata_file(duck, trips):
    """Create, insert, insert, delete. How many metadata files are in the folder, and how many
    older ones does the current file list in metadata-log?"""
    metadata = trips["metadata"]
    files = [
        path
        for (path,) in duck.execute(
            f"SELECT file FROM glob('{metadata['location']}/metadata/*.metadata.json')"
        ).fetchall()
    ]
    older = [entry["metadata-file"] for entry in metadata["metadata-log"]]
    assert sorted([*older, trips["metadata-location"]]) == sorted(files)
    assert len(files) == _a(4)
    assert len(older) == _a(3)


def test_a_snapshot_names_a_manifest_list(duck, trips):
    """Each snapshot's manifest list is an Avro file. How many manifests does each list hold,
    oldest snapshot first? Does the current list reuse the first snapshot's manifest? In the
    current list, which content does each manifest have, oldest first? The spec says 0 for data
    and 1 for deletes."""
    metadata = trips["metadata"]
    snapshots = sorted(metadata["snapshots"], key=lambda s: s["sequence-number"])
    sizes = [len(avro(duck, s["manifest-list"])) for s in snapshots]
    first_paths = {row[0] for row in avro(duck, snapshots[0]["manifest-list"])}
    current = manifests(duck, metadata)
    assert sizes == _a([1, 2, 3])
    assert (first_paths <= {path for path, _ in current}) is _a(True)
    assert [content for _, content in current] == _a([0, 0, 1])


def test_a_manifest_counts_the_rows_of_each_file(duck, trips):
    """Each manifest row describes one file: content 0 for data, 1 for position deletes, and its
    record_count. List (content, record_count), oldest manifest first."""
    files = [(e["content"], e["record_count"]) for e in entries(duck, trips["metadata"])]
    assert files == _a([(0, 3), (0, 2), (1, 1)])


def int_bound(raw):
    # >>> answer
    return int.from_bytes(raw, "little", signed=True)
    # <<<


def test_bounds_are_bytes(duck, trips):
    """Implement int_bound above. Turn an int bound, 4 bytes little-endian, into a Python int
    with int.from_bytes(raw, "little", signed=True). A string bound is its UTF-8."""
    data = [e for e in entries(duck, trips["metadata"]) if e["content"] == 0]
    ids = [(int_bound(e["lower_bounds"][1]), int_bound(e["upper_bounds"][1])) for e in data]
    cities = [(e["lower_bounds"][2].decode(), e["upper_bounds"][2].decode()) for e in data]
    assert ids == [(1, 3), (10, 11)]
    assert cities == [("Kisumu", "Nairobi"), ("Eldoret", "Nakuru")]


def test_bounds_say_maybe_never_yes(duck, trips):
    """A reader looking for id = 10 opens only files whose bounds hold 10. How many is that? And
    for city = 'Lamu', which no row has?"""
    data = [e for e in entries(duck, trips["metadata"]) if e["content"] == 0]
    for_id = [
        e for e in data if int_bound(e["lower_bounds"][1]) <= 10 <= int_bound(e["upper_bounds"][1])
    ]
    for_lamu = [e for e in data if e["lower_bounds"][2] <= b"Lamu" <= e["upper_bounds"][2]]
    assert len(for_id) == _a(1)
    assert len(for_lamu) == _a(2)


def test_a_delete_file_points_at_a_row(duck, trips):
    """DELETE WHERE id = 2 did not touch the first data file. It wrote a delete file with
    (file_path, pos). Which position, counted from 0? How many rows does the data file still hold,
    and how many does the table show?"""
    data, _, deletes = entries(duck, trips["metadata"])
    ((path, position),) = duck.execute(
        "SELECT file_path, pos FROM read_parquet(?)", [deletes["file_path"]]
    ).fetchall()
    (in_file,) = duck.execute(
        "SELECT count(*) FROM read_parquet(?)", [data["file_path"]]
    ).fetchone()
    (in_table,) = duck.execute(
        "SELECT count(*) FROM iceberg_scan(?)", [trips["metadata-location"]]
    ).fetchone()
    assert path == data["file_path"]
    assert position == _a(1)
    assert in_file == _a(3)
    assert in_table == _a(4)


def bucket_files(conn, location):
    return set(
        conn.execute(
            f"SELECT filename, size, last_modified FROM read_blob('{location}/data/*.parquet')"
        ).fetchall()
    )


def test_files_are_added_never_changed(catalog):
    """List the data files with their size and modification time. Insert once more, delete one
    row, and list again. Are all the old files still there, unchanged? How many files are new?"""
    catalog.execute("CREATE TABLE cat.c10.visits (id int)")
    catalog.execute("INSERT INTO cat.c10.visits VALUES (1), (2)")
    location = catalog_entry("visits")["metadata"]["location"]
    before = bucket_files(catalog, location)
    catalog.execute("INSERT INTO cat.c10.visits VALUES (3), (4)")
    catalog.execute("DELETE FROM cat.c10.visits WHERE id = 1")
    after = bucket_files(catalog, location)
    assert (before <= after) is _a(True)
    assert len(after - before) == _a(2)


def tree_level(path):
    # >>> answer
    name = path.rsplit("/", 1)[-1]
    if name.endswith(".metadata.json"):
        return "metadata"
    if name.startswith("snap-"):
        return "manifest list"
    if name.endswith(".avro"):
        return "manifest"
    if name.endswith("-deletes.parquet"):
        return "delete"
    return "data"
    # <<<


def test_name_every_file_in_the_tree(duck, trips):
    """Implement tree_level above. Take the file name after the last /. Return "metadata" for a
    name ending in .metadata.json, "manifest list" for one starting with snap-, "manifest" for
    any other .avro, "delete" for one ending in -deletes.parquet, and "data" for the rest."""
    location = trips["metadata"]["location"]
    levels = {}
    for (path,) in duck.execute(f"SELECT file FROM glob('{location}/**')").fetchall():
        levels = {**levels, tree_level(path): levels.get(tree_level(path), 0) + 1}
    assert levels == {"metadata": 4, "manifest list": 3, "manifest": 3, "data": 2, "delete": 1}
