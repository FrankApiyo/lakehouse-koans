"""Parquet.

A Parquet file starts and ends with the four bytes PAR1. Rows are cut into
row groups. Inside a row group, each column is one column chunk, stored as
one contiguous run of bytes. A chunk is split into pages, the unit that is
encoded and compressed. Values of one column sit side by side, so a reader
that needs one column reads only its chunks.

The footer comes last: the schema, every row group, and for every chunk its
offset, size, encoding and statistics, such as min, max and null count. The
writer adds it after the data, so it writes in one pass. A reader reads the
footer first. parquet_file_metadata, parquet_schema and parquet_metadata show
it.

Statistics let a reader skip work. If a filter asks for id 5000 to 5100 and a
row group's id runs from 0 to 2047, that row group cannot match, and nobody
reads it. This only helps when rows with near values sit together. Sort before
you write, and each row group covers a narrow range. Shuffle, and every range
is wide.

DuckDB's ROW_GROUP_SIZE sets the rows per row group: at least 2,048, and
122,880 by default. COMPRESSION picks the codec for pages, snappy by default.
Here zstd makes files half the size. A column with few distinct values is
stored as a dictionary plus small codes that point into it.

Read more:
https://parquet.apache.org/docs/file-format/
https://duckdb.org/docs/2.0/data/parquet/metadata.html#parquet-metadata
https://duckdb.org/docs/2.0/data/parquet/tips.html#sorting-rows-to-improve-row-group-pruning
https://www.youtube.com/watch?v=8jHSGdk_Iqg&t=205s
"""

import json

from conftest import __
from stack import CORE_DSN

ROWS = (
    "SELECT i AS id, TIMESTAMP '2026-01-01' + i * INTERVAL 1 MINUTE AS created_at, "
    "['Kisumu', 'Nairobi', 'Mombasa'][i % 3 + 1] AS city FROM range(10000) t(i)"
)


def write(duck, path, order="id", options="ROW_GROUP_SIZE 2048"):
    """10,000 rows, one a minute. order picks the order the rows are written in."""
    duck.execute(f"COPY ({ROWS} ORDER BY {order}) TO '{path}' ({options})")
    return path


def shuffled(duck, path):
    """The same rows in an order that looks random, and is the same on every run."""
    return write(duck, path, order="hash(id)")


def row_groups(duck, path):
    return duck.execute(
        f"SELECT row_group_id, row_group_num_rows FROM parquet_metadata('{path}') "
        "WHERE path_in_schema = 'id' ORDER BY row_group_id"
    ).fetchall()


def id_ranges(duck, path):
    """(min, max) of id in each row group, read from the footer."""
    return duck.execute(
        f"SELECT stats_min::bigint, stats_max::bigint FROM parquet_metadata('{path}') "
        "WHERE path_in_schema = 'id' ORDER BY row_group_id"
    ).fetchall()


def scan_profile(duck, sql):
    """Run sql under EXPLAIN ANALYZE and return the Parquet scan's counters."""
    duck.execute("PRAGMA enable_profiling = 'json'")
    (_, profile), = duck.execute(f"EXPLAIN ANALYZE {sql}").fetchall()
    duck.execute("PRAGMA disable_profiling")

    def scans(node):
        if node.get("name") == "PARQUET_SCAN":
            yield node
        for child in node.get("children", []):
            yield from scans(child)

    (scan,) = [found for node in json.loads(profile)["operator"] for found in scans(node)]
    return scan


def test_a_parquet_file_is_framed_by_magic(duck, tmp_path):
    """Open the file as plain bytes. What are its first four and last four bytes? The four bytes
    before the last four give the footer's length. Does it match what DuckDB reports?"""
    path = write(duck, tmp_path / "events.parquet")
    data = path.read_bytes()
    (footer_size,) = duck.execute(
        f"SELECT footer_size FROM parquet_file_metadata('{path}')"
    ).fetchone()
    assert (data[:4], data[-4:]) == _a((b"PAR1", b"PAR1"))
    assert (int.from_bytes(data[-8:-4], "little") == footer_size) is _a(True)


def test_rows_are_cut_into_row_groups(duck, tmp_path):
    """10,000 rows with ROW_GROUP_SIZE 2048. How many rows land in each row group?"""
    path = write(duck, tmp_path / "events.parquet")
    assert [rows for _, rows in row_groups(duck, path)] == _a([2048, 2048, 2048, 2048, 1808])


def test_a_row_group_has_a_floor(duck, tmp_path):
    """Ask for row groups of 1,000 rows. DuckDB fills a row group by whole vectors of 2,048.
    How many row groups does the footer list?"""
    path = write(duck, tmp_path / "events.parquet", options="ROW_GROUP_SIZE 1000")
    (groups,) = duck.execute(
        f"SELECT num_row_groups FROM parquet_file_metadata('{path}')"
    ).fetchone()
    assert groups == _a(5)


def test_the_footer_holds_the_schema(duck, tmp_path):
    """parquet_schema lists the footer's schema: a root, then one entry per column. Parquet has
    few physical types; a timestamp is a number with a logical type on top. Which physical type
    stores each column?"""
    path = write(duck, tmp_path / "events.parquet")
    physical = duck.execute(
        f"SELECT name, type FROM parquet_schema('{path}') WHERE type IS NOT NULL"
    ).fetchall()
    assert physical == _a([("id", "INT64"), ("created_at", "INT64"), ("city", "BYTE_ARRAY")])


def test_each_chunk_keeps_min_and_max(duck, tmp_path):
    """Rows written in id order. What range of id does each row group's footer entry claim?"""
    path = write(duck, tmp_path / "sorted.parquet")
    assert id_ranges(duck, path) == (
        _a([(0, 2047), (2048, 4095), (4096, 6143), (6144, 8191), (8192, 9999)])
    )


def test_shuffled_rows_make_every_range_wide(duck, tmp_path):
    """The same rows, shuffled. How many row groups claim a range that includes id 5000, in the
    sorted file and in the shuffled one?"""
    in_order = write(duck, tmp_path / "sorted.parquet")
    mixed = shuffled(duck, tmp_path / "shuffled.parquet")
    covers = [
        sum(1 for low, high in id_ranges(duck, path) if low <= 5000 <= high)
        for path in (in_order, mixed)
    ]
    assert covers == _a([1, 5])


def skippable(duck, path, low, high):
    # >>> answer
    return sum(
        1 for row_min, row_max in id_ranges(duck, path) if row_max < low or row_min > high
    )
    # <<<


def test_count_row_groups_a_filter_can_skip(duck, tmp_path):
    """Implement skippable above. A filter asks for id between low and high. A row group can be
    skipped when its max is below low or its min is above high. Use id_ranges and return how
    many row groups can be skipped."""
    in_order = write(duck, tmp_path / "sorted.parquet")
    mixed = shuffled(duck, tmp_path / "shuffled.parquet")
    assert skippable(duck, in_order, 5000, 5100) == 4
    assert skippable(duck, mixed, 5000, 5100) == 0
    assert skippable(duck, in_order, 0, 9999) == 0


def test_the_reader_skips_what_the_stats_rule_out(duck, tmp_path):
    """EXPLAIN ANALYZE counts the row groups a scan really read. Run the same filter on both
    files. How many of the five row groups does each scan read?"""
    in_order = write(duck, tmp_path / "sorted.parquet")
    mixed = shuffled(duck, tmp_path / "shuffled.parquet")
    read = [
        scan_profile(duck, f"SELECT count(*) FROM '{path}' WHERE id BETWEEN 5000 AND 5100")[
            "row_groups_scanned"
        ]
        for path in (in_order, mixed)
    ]
    assert read == _a([1, 5])


def test_one_column_reads_only_its_chunks(duck, tmp_path):
    """sum(id) needs one column. The scan reports the compressed bytes of the chunks it read.
    Which column's chunks add up to exactly that, and is it most of the file?"""
    path = write(duck, tmp_path / "events.parquet")
    scanned = scan_profile(duck, f"SELECT sum(id) FROM '{path}'")["bytes_scanned"]
    chunk_bytes = dict(
        duck.execute(
            f"SELECT path_in_schema, sum(total_compressed_size) FROM parquet_metadata('{path}') "
            "GROUP BY ALL"
        ).fetchall()
    )
    (file_bytes,) = duck.execute(
        f"SELECT file_size_bytes FROM parquet_file_metadata('{path}')"
    ).fetchone()
    matches = [column for column, size in chunk_bytes.items() if size == scanned]
    assert matches == _a(["id"])
    assert (scanned > file_bytes / 2) is _a(False)


def test_few_values_become_a_dictionary(duck, tmp_path):
    """city holds three distinct names in 10,000 rows. Which encoding does its chunk use, and
    which column takes the fewest bytes?"""
    path = write(duck, tmp_path / "events.parquet", options="ROW_GROUP_SIZE 122880")
    chunks = duck.execute(
        f"SELECT path_in_schema, encodings, total_compressed_size FROM parquet_metadata('{path}') "
        "ORDER BY total_compressed_size"
    ).fetchall()
    encodings = {column: encoding for column, encoding, _ in chunks}
    assert encodings["city"] == _a("PLAIN_DICTIONARY")
    assert chunks[0][0] == _a("city")


def file_size(duck, path):
    (size,) = duck.execute(
        f"SELECT file_size_bytes FROM parquet_file_metadata('{path}')"
    ).fetchone()
    return size


def test_compression_trades_cpu_for_bytes(duck, tmp_path):
    """The same rows with three codecs. Which codec does DuckDB use when you name none? Order
    the codecs from the smallest file to the largest."""
    sizes = {
        codec: file_size(
            duck, write(duck, tmp_path / f"{codec}.parquet", options=f"COMPRESSION {codec}")
        )
        for codec in ("uncompressed", "snappy", "zstd")
    }
    plain = write(duck, tmp_path / "default.parquet", options="ROW_GROUP_SIZE 122880")
    (default,) = duck.execute(
        f"SELECT DISTINCT compression FROM parquet_metadata('{plain}')"
    ).fetchone()
    assert default == _a("SNAPPY")
    assert sorted(sizes, key=sizes.get) == _a(["zstd", "snappy", "uncompressed"])


def test_parquet_is_smaller_than_the_heap(pg, duck, tmp_path):
    """10,000 (id, created_at) rows in a Postgres table, and the same rows copied to Parquet
    through ATTACH. How many whole times bigger is the heap than the snappy file, and than the
    zstd one?"""
    pg.execute(
        "CREATE TABLE events (id bigint, created_at timestamp) WITH (autovacuum_enabled = false)"
    )
    pg.execute(
        "INSERT INTO events SELECT i, TIMESTAMP '2026-01-01' + i * INTERVAL '1 minute' "
        "FROM generate_series(0, 9999) i"
    )
    (heap,) = pg.execute("SELECT pg_total_relation_size('events')").fetchone()
    duck.execute("INSTALL postgres; LOAD postgres")
    duck.execute(f"ATTACH '{CORE_DSN}' AS pg (TYPE postgres, SCHEMA 'c06')")
    times = []
    for codec in ("snappy", "zstd"):
        path = tmp_path / f"events-{codec}.parquet"
        duck.execute(
            f"COPY (SELECT * FROM pg.events ORDER BY id) TO '{path}' (COMPRESSION {codec})"
        )
        times.append(heap // file_size(duck, path))
    assert times == _a([4, 9])
