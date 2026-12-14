"""Chapter 08: DuckDB inside a Postgres backend, and why archiving with it takes two steps."""

from diagrams import (
    BLUE,
    FILL_BLUE,
    FILL_GREY,
    FILL_ORANGE,
    FILL_RED,
    FILL_YELLOW,
    INK,
    MUTED,
    ORANGE,
    RED,
    Svg,
)


def backend():
    s = Svg(
        820,
        420,
        "A Postgres backend process with DuckDB inside it. Postgres hands DuckDB any query that "
        "uses read_parquet, iceberg_scan or COPY to s3://. DuckDB reads heap tables through a "
        "Postgres scan and reaches the bucket at s3:9000 with the secret from SERVER c08_lake. "
        "The koans' own DuckDB reaches the same bucket at 127.0.0.1:59000",
    )
    s.rect(20, 20, 520, 380, fill="#ffffff", stroke=BLUE)
    s.text(36, 44, "pg: one backend process per connection", size=13, anchor="start",
           weight="bold")

    s.box(40, 64, 220, 60, "Postgres planner", fill=FILL_BLUE, stroke=BLUE,
          sub="parses SQL, picks who runs it")
    s.box(300, 64, 220, 60, "heap: shipped", fill=FILL_BLUE, stroke=BLUE,
          sub="8 kB pages, chapter 02")

    s.rect(40, 170, 480, 140, fill=FILL_YELLOW, stroke=INK)
    s.text(56, 194, "DuckDB, in the same process", size=13, anchor="start", weight="bold")
    s.text(56, 212, "duckdb.memory_limit = 1GB", size=11, anchor="start", mono=True, fill=MUTED)
    s.box(56, 228, 200, 64, "Custom Scan", fill="#ffffff", size=12, sub="(DuckDBScan) in EXPLAIN")
    s.box(296, 228, 208, 64, "secret", fill="#ffffff", size=12,
          sub="pgduckdb_secret_c08_lake")

    s.line(150, 124, 150, 166, stroke=BLUE)
    s.text(158, 150, "read_parquet, COPY TO s3://,", size=11, anchor="start", fill=MUTED)
    s.text(158, 163, "or force_execution", size=11, anchor="start", fill=MUTED)
    s.line(410, 166, 410, 128, stroke=BLUE)
    s.text(418, 150, "Pgduckdb Postgres Scan", size=11, anchor="start", fill=MUTED)

    s.note(
        40,
        330,
        480,
        [
            (("SERVER c08_lake TYPE 's3'  ", INK), ("endpoint s3:9000", ORANGE)),
            (("USER MAPPING  ", INK), ("key_id, secret", MUTED)),
        ],
        fill=FILL_GREY,
    )
    s.line(400, 328, 400, 296, stroke=MUTED, dashed=True)

    s.rect(600, 120, 200, 200, fill=FILL_ORANGE, stroke=ORANGE)
    s.text(700, 144, "s3  bucket lake", size=13, mono=True)
    s.text(700, 176, "c08/shipped.parquet", size=11, mono=True)
    s.text(700, 196, "c08/tiered.parquet", size=11, mono=True)
    s.text(700, 228, "warehouse/.../", size=11, mono=True)
    s.text(700, 244, "*.metadata.json", size=11, mono=True)
    s.text(700, 276, "s3:9000 inside Docker", size=10, fill=MUTED)
    s.text(700, 292, "127.0.0.1:59000 outside", size=10, fill=MUTED)

    s.line(520, 240, 596, 210, stroke=ORANGE)
    s.line(596, 230, 520, 260, stroke=ORANGE)
    s.text(558, 200, "COPY TO", size=11, fill=ORANGE)
    s.text(558, 280, "read", size=11, fill=ORANGE)

    s.box(600, 20, 200, 60, "pytest + koans", fill=FILL_GREY, sub="duck: DuckDB 2.0.1")
    s.line(700, 80, 700, 116, stroke=ORANGE, dashed=True)
    s.text(708, 104, "127.0.0.1:59000", size=10, anchor="start", fill=MUTED)
    return s


def two_steps():
    s = Svg(
        820,
        440,
        "Archiving with pg_duckdb alone. Step 1 copies old rows to the bucket and checks the "
        "count, step 2 deletes them, each in its own transaction. A late row with an old time "
        "that arrives between the steps is deleted without a copy. Below: in one transaction, a "
        "rollback restores the rows but not the file, and writing a heap table and a DuckDB "
        "table is refused",
    )
    s.lifeline(140, 20, 250, "koan", "pg, autocommit")
    s.lifeline(410, 20, 250, "heap: tiered", "1,000 rows")
    s.lifeline(680, 20, 250, "bucket", "c08/tiered.parquet")

    s.message(140, 680, 96, (("1  COPY (... < 10:00) TO s3://", INK),), stroke=ORANGE)
    s.text(800, 116, "600 rows, written now", size=11, anchor="end", fill=ORANGE)
    s.message(140, 680, 136, (("check: read_parquet count = 600", INK),), stroke=ORANGE)

    s.rect(150, 150, 520, 34, fill=FILL_RED, stroke=RED, width=1)
    s.text(410, 172, "gap: a late row with an old time is deleted, never copied", size=12, fill=RED)

    s.message(140, 410, 214, (("2  DELETE ... < 10:00", INK),), stroke=BLUE)
    s.text(420, 236, "400 rows left", size=11, anchor="start", fill=BLUE)

    s.text(20, 284, "In one transaction instead:", size=13, anchor="start", weight="bold")
    s.note(
        20,
        298,
        380,
        [
            (("BEGIN", INK),),
            (("COPY ... TO s3://      ", INK), ("file written", ORANGE)),
            (("DELETE ...", INK),),
            (("ROLLBACK               ", INK), ("rows back", BLUE)),
            (("heap 1,000 rows, ", BLUE), ("file 600 rows", ORANGE)),
        ],
    )
    s.note(
        420,
        298,
        380,
        [
            (("BEGIN", INK),),
            (("INSERT INTO hot  ", INK), ("heap", BLUE)),
            (("INSERT INTO warm ", INK), ("USING duckdb", MUTED)),
            (("ERROR: ... in the same", RED),),
            (("transaction block is not supported", RED),),
        ],
        fill=FILL_RED,
    )
    s.text(410, 410, "Chapter 19: pg_lake commits the copy and the delete together.", size=12,
           fill=MUTED)
    return s


PICTURES = (
    (
        "08_duckdb_in_postgres.svg",
        "DuckDB runs inside each Postgres backend that uses it. The planner hands it whole "
        "queries; it reads heap pages through a Postgres scan and the bucket with its own secret, "
        "at the address Docker gives the bucket.",
        backend,
    ),
    (
        "08_two_step_archive.svg",
        "With pg_duckdb alone, archiving is copy and check, then delete, in two transactions. "
        "A file in the bucket is not part of a Postgres transaction, so a rollback cannot take "
        "it back.",
        two_steps,
    ),
)
