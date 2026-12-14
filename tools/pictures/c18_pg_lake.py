"""Chapter 18: Postgres and pgduck_server, two processes, and a commit that moves the pointer."""

from diagrams import (
    BLUE,
    FILL_BLUE,
    FILL_GREEN,
    FILL_GREY,
    FILL_ORANGE,
    FILL_PURPLE,
    FILL_RED,
    GREEN,
    INK,
    MUTED,
    ORANGE,
    PURPLE,
    RED,
    Svg,
)

WHITE = "#ffffff"


def two_processes():
    s = Svg(
        860,
        470,
        "Two containers. lake-pg runs Postgres: one backend process per connection, with "
        "pg_lake's catalog tables. lake-pgduck runs pgduck_server: one process, many threads, "
        "DuckDB with the S3 secret. A backend sends the lake part of a query over a Unix "
        "socket on port 5332. pgduck_server reads and writes Parquet in the bucket under "
        "s3://lake/pg_lake/postgres/c18/<table>/<oid>/",
    )
    s.rect(20, 20, 300, 400, fill=WHITE, stroke=BLUE)
    s.text(36, 44, "lake-pg  :55433", size=13, anchor="start", weight="bold", mono=True)
    s.text(36, 62, "Postgres 18 + pg_lake", size=11, anchor="start", fill=MUTED)
    s.box(40, 80, 260, 50, "backend  pid 101", fill=FILL_BLUE, stroke=BLUE, size=12,
          sub="your connection: lake_pg")
    s.box(40, 142, 260, 50, "backend  pid 102", fill=FILL_BLUE, stroke=BLUE, size=12,
          sub="another connection")
    s.text(170, 214, "one process per connection", size=11, fill=MUTED)
    s.note(
        40,
        232,
        260,
        [
            (("the catalog, in Postgres:", GREEN),),
            (("iceberg_tables", INK),),
            (("  metadata_location", MUTED),),
            (("lake_table.files", INK),),
        ],
        fill=FILL_GREEN,
    )
    s.note(
        40,
        320,
        260,
        [
            (("pg_lake_engine.host =", MUTED),),
            (("host=/home/postgres/", INK),),
            (("  pgduck_socket_dir port=5332", INK),),
        ],
        fill=FILL_GREY,
    )

    s.rect(360, 150, 100, 90, fill=FILL_GREY, stroke=MUTED, dashed=True)
    s.text(410, 182, "Unix", size=12)
    s.text(410, 198, "socket", size=12)
    s.text(410, 222, ":5332", size=11, mono=True, fill=MUTED)
    s.line(300, 112, 356, 176, stroke=PURPLE)
    s.line(300, 168, 356, 196, stroke=PURPLE)
    s.text(330, 260, "lake part of the query", size=10, fill=PURPLE)

    s.rect(500, 20, 340, 220, fill=FILL_PURPLE, stroke=PURPLE)
    s.text(516, 44, "lake-pgduck", size=13, anchor="start", weight="bold", mono=True)
    s.text(516, 62, "pgduck_server: one process, many threads", size=11, anchor="start",
           fill=MUTED)
    s.box(520, 78, 300, 46, "DuckDB v1.5.6", fill=WHITE, stroke=PURPLE, size=12,
          sub="memory_limit 2GB")
    s.box(520, 136, 300, 46, "SECRET lake", fill=WHITE, stroke=PURPLE, size=12,
          sub="scope s3://lake, endpoint s3:9000")
    s.text(670, 210, "EXPLAIN: Engine: DuckDB", size=11, mono=True, fill=PURPLE)
    s.line(460, 196, 496, 160, stroke=PURPLE)

    s.rect(500, 290, 340, 130, fill=FILL_ORANGE, stroke=ORANGE)
    s.text(516, 314, "s3  bucket lake", size=13, anchor="start", mono=True, weight="bold")
    s.text(516, 340, "pg_lake/postgres/c18/landed/<oid>/", size=11, anchor="start", mono=True)
    s.text(530, 360, "data/…/data_0.parquet", size=11, anchor="start", mono=True)
    s.text(530, 378, "metadata/00001-….metadata.json", size=11, anchor="start", mono=True)
    s.text(530, 396, "metadata/snap-….avro, …-m0.avro", size=11, anchor="start", mono=True)
    s.line(640, 240, 640, 286, stroke=ORANGE)
    s.line(700, 286, 700, 240, stroke=ORANGE)
    s.text(632, 268, "write", size=11, anchor="end", fill=ORANGE)
    s.text(708, 268, "read", size=11, anchor="start", fill=ORANGE)

    s.text(20, 448, "Chapter 08: DuckDB ran inside every backend. Here one DuckDB runs beside "
           "Postgres, and Postgres processes stay single-threaded.", size=11, anchor="start",
           fill=MUTED)
    return s


def commit_moves_pointer():
    s = Svg(
        860,
        500,
        "One transaction on an Iceberg table. Each INSERT writes a Parquet file to the bucket "
        "at once. Until COMMIT the iceberg_tables row still names metadata 00001. COMMIT "
        "writes the manifest, manifest list and metadata 00002, and changes the catalog row in "
        "the same Postgres commit. Below: after ROLLBACK the row still names 00001; the "
        "Parquet file stays in the bucket, named only in lake_engine.in_progress_files, until "
        "flush_in_progress_queue or VACUUM deletes it",
    )
    koan, catalog, bucket = 120, 430, 730
    s.lifeline(koan, 20, 300, "koan", "lake_pg")
    s.box(catalog - 95, 20, 190, 44, "iceberg_tables", fill=FILL_GREEN, stroke=GREEN, size=12,
          sub="a row in Postgres")
    s.line(catalog, 64, catalog, 300, stroke=MUTED, arrow=False, dashed=True, width=1)
    s.box(bucket - 95, 20, 190, 44, "bucket", fill=FILL_ORANGE, stroke=ORANGE, size=12,
          sub="s3://lake/pg_lake/…")
    s.line(bucket, 64, bucket, 300, stroke=MUTED, arrow=False, dashed=True, width=1)

    s.text(koan, 92, "BEGIN", size=12, mono=True)
    s.message(koan, bucket, 120, (("INSERT  → data_0.parquet, now", INK),), stroke=ORANGE)
    s.message(koan, bucket, 150, (("INSERT  → another .parquet", INK),), stroke=ORANGE)
    s.rect(catalog - 80, 162, 160, 28, fill=WHITE, stroke=GREEN, width=1)
    s.text(catalog, 181, "still 00001", size=11, mono=True, fill=GREEN)
    s.message(koan, catalog, 214, (("COMMIT", INK),), stroke=GREEN)
    s.message(catalog, bucket, 214, (("manifests, 00002.json", INK),), stroke=ORANGE)
    s.rect(catalog - 110, 228, 220, 44, fill=FILL_GREEN, stroke=GREEN, width=1)
    s.text(catalog, 246, "00001 → 00002", size=12, mono=True)
    s.text(catalog, 263, "in the same Postgres commit", size=10, fill=MUTED)
    s.text(bucket, 290, "one new snapshot", size=11, fill=MUTED)

    s.text(20, 330, "If the transaction fails instead:", size=13, anchor="start", weight="bold")
    s.note(
        20,
        344,
        400,
        [
            (("BEGIN", INK),),
            (("INSERT 500 rows        ", INK), ("file written", ORANGE)),
            (("ROLLBACK               ", INK), ("pointer stays 00001", GREEN)),
            (("rows: 1000             ", BLUE), ("file still there", ORANGE)),
            (("lake_engine.in_progress_files", MUTED),),
            (("SELECT lake_engine.flush_in_progress_queue()", INK),),
        ],
    )
    s.note(
        440,
        344,
        400,
        [
            (("Chapter 08, pg_duckdb:", MUTED),),
            (("COPY ... TO s3://      ", INK), ("file written", ORANGE)),
            (("ROLLBACK", INK),),
            (("the file stays, and nothing", RED),),
            (("records it", RED),),
        ],
        fill=FILL_RED,
    )
    s.text(20, 480, "In both, the bucket keeps the bytes. Here the catalog never points at them.",
           size=11, anchor="start", fill=MUTED)
    return s


PICTURES = (
    (
        "18_two_processes.svg",
        "Postgres keeps one process per connection, so DuckDB runs beside it in pgduck_server. "
        "A backend sends the lake part of a query over a Unix socket; DuckDB holds the S3 "
        "secret and reads and writes the bucket.",
        two_processes,
    ),
    (
        "18_commit_pointer.svg",
        "An INSERT writes Parquet at once; COMMIT writes the new metadata file and moves the "
        "pointer in the same Postgres transaction. A ROLLBACK leaves the pointer where it was "
        "and a file nobody points at, which pg_lake tracks and deletes.",
        commit_moves_pointer,
    ),
)
