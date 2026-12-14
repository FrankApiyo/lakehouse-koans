"""Capstone: hot/cold tiering.

The pattern this course is about: recent rows stay in Postgres, old rows move
to Iceberg files, and Postgres still queries both. pg_lake's archive recipe
builds it from earlier chapters. The hot table is a heap partitioned by month,
with partitions pg_partman makes ahead of time (chapters 03 and 04). The cold
table is one Iceberg table, (LIKE hot) USING iceberg, partitioned by
month(event_time). LIKE copies columns and NOT NULL, not the identity.

A procedure moves each partition that ends before a cutoff: LOCK TABLE ... IN
SHARE MODE, INSERT INTO the archive SELECT * FROM it, DROP TABLE it, COMMIT.
Postgres is the Iceberg catalog (chapter 18), so the copy and the drop commit
together: each row is in the heap or the archive, never both or neither, which
chapter 08 could not promise. A COMMIT per partition keeps the lock short, so
CALL it outside a transaction block. A dropped partition leaves no dead tuples.

A late row for an archived month lands in the default partition, and the next
run moves it with DELETE ... RETURNING. pg_cron runs the procedure and
partman's maintenance. Never turn on partman's retention for this table: it
drops or detaches partitions without copying them (chapter 04).

A query on the archive alone runs in DuckDB and skips months it does not need.
A UNION ALL of hot and cold runs in Postgres, and only the archive scan goes to
DuckDB. UPDATE and DELETE work on archived rows.

Read more:
https://github.com/Snowflake-Labs/pg_lake/blob/v3.7.4/docs/use-case-archiving.md#move-old-partitions-to-iceberg
https://github.com/Snowflake-Labs/pg_lake/blob/v3.7.4/docs/use-case-archiving.md#late-rows
https://github.com/Snowflake-Labs/pg_lake/blob/v3.7.4/docs/use-case-archiving.md#query-the-archive
https://github.com/pgpartman/pg_partman/blob/v5.5.1/doc/pg_partman.md#retention
"""

import psycopg
import pytest

from conftest import __
from stack import LAKE_DSN

JOBS = "c19-%"
ALL_ROWS = 8688


def forget_chapter(conn):
    """partman and pg_cron keep their state outside the chapter schema, so it outlives it."""
    conn.execute("SELECT cron.unschedule(jobid) FROM cron.job WHERE jobname LIKE %s", [JOBS])
    templates = conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'partman' "
        "AND tablename LIKE 'template\\_c19\\_%'"
    ).fetchall()
    for (template,) in templates:
        conn.execute(f"DROP TABLE partman.{template}")
    conn.execute("DELETE FROM partman.part_config_sub WHERE sub_parent LIKE 'c19.%'")
    conn.execute("DELETE FROM partman.part_config WHERE parent_table LIKE 'c19.%'")


@pytest.fixture(scope="module", autouse=True)
def partman_and_cron(_lake_core):
    with psycopg.connect(LAKE_DSN, autocommit=True) as conn:
        conn.execute("CREATE SCHEMA IF NOT EXISTS partman")
        conn.execute("CREATE EXTENSION IF NOT EXISTS pg_partman SCHEMA partman")
        conn.execute("CREATE EXTENSION IF NOT EXISTS pg_cron")
        forget_chapter(conn)
    yield
    with psycopg.connect(LAKE_DSN, autocommit=True) as conn:
        forget_chapter(conn)


def make_events(conn, table):
    """The hot table: monthly partitions from January 2026, made by partman, and an event
    every 30 minutes from January to June 2026. Then the empty Iceberg archive beside it."""
    conn.execute(
        f"CREATE TABLE {table} (event_id bigint GENERATED ALWAYS AS IDENTITY, "
        "event_time timestamptz NOT NULL, user_id bigint NOT NULL, event_type text, "
        "payload jsonb) PARTITION BY RANGE (event_time)"
    )
    conn.execute(
        f"SELECT partman.create_parent(p_parent_table := 'c19.{table}', "
        "p_control := 'event_time', p_interval := '1 month', p_premake := 4, "
        "p_start_partition := '2026-01-01')"
    )
    conn.execute(f"CREATE INDEX ON {table} (user_id, event_time)")
    conn.execute(
        f"INSERT INTO {table} (event_time, user_id, event_type, payload) "
        "SELECT timestamptz '2026-01-01 00:00+00' + (i - 1) * interval '30 minutes', i % 50, "
        "(ARRAY['view', 'click', 'buy'])[1 + i % 3], jsonb_build_object('n', i) "
        f"FROM generate_series(1, {ALL_ROWS}) i"
    )
    conn.execute(
        f"CREATE TABLE {table}_archive (LIKE {table}) USING iceberg "
        "WITH (partition_by = 'month(event_time)', autovacuum_enabled = 'false')"
    )


def placed(conn, table):
    """(partition, rows) for every partition of the hot table that holds rows."""
    return conn.execute(
        f"SELECT tableoid::regclass::text, count(*) FROM {table} GROUP BY 1 ORDER BY 1"
    ).fetchall()


def count(conn, relation, where="true"):
    return conn.execute(f"SELECT count(*) FROM {relation} WHERE {where}").fetchone()[0]


def plan(conn, query, verbose=False):
    options = "VERBOSE, COSTS OFF" if verbose else "COSTS OFF"
    return [line.strip() for (line,) in conn.execute(f"EXPLAIN ({options}) {query}")]


def heap_bytes(conn, table):
    """Every partition of the hot table, with its indexes."""
    return conn.execute(
        "SELECT coalesce(sum(pg_total_relation_size(inhrelid)), 0) FROM pg_inherits "
        "WHERE inhparent = %s::regclass",
        [table],
    ).fetchone()[0]


def bucket_bytes(conn, table):
    """Every file under the Iceberg table's folder: data, manifests and metadata."""
    (folder,) = conn.execute(
        "SELECT option_value FROM pg_foreign_table t, pg_options_to_table(t.ftoptions) "
        "WHERE t.ftrelid = %s::regclass AND option_name = 'location'",
        [table],
    ).fetchone()
    return conn.execute(
        "SELECT coalesce(sum(file_size), 0) FROM lake_file.list(%s)", [f"{folder}/**"]
    ).fetchone()[0]


def data_files(conn, table):
    return conn.execute(
        "SELECT content, count(*) FROM iceberg_tables, lake_iceberg.files(metadata_location) "
        "WHERE table_namespace = 'c19' AND table_name = %s GROUP BY 1 ORDER BY 1",
        [table],
    ).fetchall()


def test_the_hot_table_is_monthly_partitions(lake_pg):
    """partman made a partition per month from January 2026, a few ahead of today, and a
    default. Which partitions hold rows, and how many does January hold? What transform
    does the archive's partition spec use?"""
    make_events(lake_pg, "shape")
    rows = placed(lake_pg, "shape")
    (transform,) = lake_pg.execute(
        "SELECT m -> 'partition-specs' -> (m ->> 'default-spec-id')::int "
        "-> 'fields' -> 0 ->> 'transform' "
        "FROM (SELECT lake_iceberg.metadata(metadata_location) AS m FROM iceberg_tables "
        "WHERE table_namespace = 'c19' AND table_name = 'shape_archive') AS t"
    ).fetchone()
    assert [name for name, _ in rows][0] == _a("shape_p20260101")
    assert len(rows) == _a(6)
    assert rows[0][1] == _a(1488)
    assert transform == _a("month")


def test_like_copies_columns_but_not_the_identity(lake_pg):
    """The archive was made with (LIKE shape). Compare the two tables' columns: name, NOT
    NULL, and attidentity, which is 'a' for GENERATED ALWAYS AS IDENTITY and '' for none."""
    make_events(lake_pg, "twin")
    query = (
        "SELECT attname::text, attnotnull, attidentity::text FROM pg_attribute "
        "WHERE attrelid = %s::regclass AND attnum > 0 AND NOT attisdropped ORDER BY attnum"
    )
    hot = lake_pg.execute(query, ["twin"]).fetchall()
    cold = lake_pg.execute(query, ["twin_archive"]).fetchall()
    assert [name for name, _, _ in cold] == [name for name, _, _ in hot]
    assert hot[0] == _a(("event_id", True, "a"))
    assert cold[0] == _a(("event_id", True, ""))
    assert cold[3] == _a(("event_type", False, ""))


def create_archiver(conn, table):
    # >>> answer
    conn.execute(f"""
        CREATE PROCEDURE c19.archive_{table}(cutoff timestamptz)
        LANGUAGE plpgsql AS $$
        DECLARE
          part regclass;
        BEGIN
          WITH moved AS (
            DELETE FROM c19.{table}_default WHERE event_time < cutoff RETURNING *
          )
          INSERT INTO c19.{table}_archive SELECT * FROM moved;
          COMMIT;

          FOR part IN
            SELECT format('%I.%I', p.partition_schemaname, p.partition_tablename)::regclass
            FROM partman.show_partitions('c19.{table}') p,
                 partman.show_partition_info(
                   format('%I.%I', p.partition_schemaname, p.partition_tablename)) i
            WHERE i.child_end_time <= cutoff
            ORDER BY i.child_start_time
          LOOP
            EXECUTE format('LOCK TABLE %s IN SHARE MODE', part);
            EXECUTE format('INSERT INTO c19.{table}_archive SELECT * FROM %s', part);
            EXECUTE format('DROP TABLE %s', part);
            COMMIT;
          END LOOP;
        END
        $$
    """)
    # <<<


def archive(conn, table, cutoff):
    conn.execute(f"CALL c19.archive_{table}(%s)", [cutoff])


def test_archive_old_partitions(lake_pg):
    """Implement create_archiver above: one conn.execute of CREATE PROCEDURE
    c19.archive_{table}(cutoff timestamptz) LANGUAGE plpgsql. Write every table name with
    c19., because pg_cron runs it with another search_path. In its body:
    1. Move late rows: WITH moved AS (DELETE FROM c19.{table}_default WHERE event_time <
       cutoff RETURNING *) INSERT INTO c19.{table}_archive SELECT * FROM moved; then COMMIT.
    2. Loop over partman.show_partitions('c19.{table}'), joined to show_partition_info of
       each, where child_end_time <= cutoff, oldest first. For each partition, with EXECUTE
       format(...): LOCK TABLE it IN SHARE MODE, INSERT INTO the archive SELECT * FROM it,
       DROP TABLE it, then COMMIT.
    The recipe in Read more has it all. Archive everything before April 2026."""
    make_events(lake_pg, "tiered")
    create_archiver(lake_pg, "tiered")
    archive(lake_pg, "tiered", "2026-04-01")

    assert placed(lake_pg, "tiered")[0][0] == "tiered_p20260401"
    assert count(lake_pg, "tiered_archive") == 1488 + 1344 + 1488
    assert count(lake_pg, "tiered") + count(lake_pg, "tiered_archive") == ALL_ROWS
    gone = lake_pg.execute("SELECT to_regclass('tiered_p20260101')").fetchone()[0]
    assert gone is None


def test_partman_forgets_dropped_months(lake_pg):
    """After the move, partman lists what is left. Which partition comes first? The archive's
    commits are one per partition: how many snapshots does it have?"""
    make_events(lake_pg, "listed")
    create_archiver(lake_pg, "listed")
    archive(lake_pg, "listed", "2026-04-01")
    (first,) = lake_pg.execute(
        "SELECT partition_tablename FROM partman.show_partitions('c19.listed') LIMIT 1"
    ).fetchone()
    (snapshots,) = lake_pg.execute(
        "SELECT count(*) FROM iceberg_tables, lake_iceberg.snapshots(metadata_location) "
        "WHERE table_namespace = 'c19' AND table_name = 'listed_archive'"
    ).fetchone()
    assert first == _a("listed_p20260401")
    assert snapshots == _a(3)


def test_a_failure_leaves_each_row_in_one_place(lake_pg):
    """Someone made a view on the March partition, so DROP TABLE refuses it, after the INSERT
    of March into the archive already ran. January and February committed before. Where are
    the March rows: heap, archive, or both? Drop the view, CALL again, and it finishes."""
    make_events(lake_pg, "stuck")
    create_archiver(lake_pg, "stuck")
    lake_pg.execute("CREATE VIEW march AS SELECT * FROM stuck_p20260301")
    with pytest.raises(psycopg.errors.DependentObjectsStillExist):
        archive(lake_pg, "stuck", "2026-04-01")

    in_march = "event_time >= '2026-03-01' AND event_time < '2026-04-01'"
    assert count(lake_pg, "stuck", in_march) == _a(1488)
    assert count(lake_pg, "stuck_archive", in_march) == _a(0)
    assert count(lake_pg, "stuck_archive") == _a(1488 + 1344)

    lake_pg.execute("DROP VIEW march")
    archive(lake_pg, "stuck", "2026-04-01")
    assert count(lake_pg, "stuck_archive", in_march) == _a(1488)
    assert count(lake_pg, "stuck") + count(lake_pg, "stuck_archive") == ALL_ROWS


def test_a_late_row_waits_in_the_default(lake_pg):
    """After the move, an event for 15 February arrives. February has no partition now. Where
    does the row land, and does a query on the hot table still find it? The next run sweeps
    the default into the archive."""
    make_events(lake_pg, "late")
    create_archiver(lake_pg, "late")
    archive(lake_pg, "late", "2026-04-01")
    (landed,) = lake_pg.execute(
        "INSERT INTO late (event_time, user_id, event_type) "
        "VALUES ('2026-02-15 12:00+00', 7, 'late') RETURNING tableoid::regclass::text"
    ).fetchone()
    assert landed == _a("late_default")
    assert count(lake_pg, "late", "event_time < '2026-04-01'") == _a(1)

    archive(lake_pg, "late", "2026-04-01")
    assert count(lake_pg, "late_default") == _a(0)
    assert count(lake_pg, "late_archive", "event_type = 'late'") == _a(1)


def test_cron_runs_the_archive_and_maintenance(lake_pg):
    """Schedule partman's maintenance hourly and the archive at 03:00 on the first of each
    month, with a cutoff two months back, as the recipe does. Retention stays off. Waiting for
    cron is slow, so read the command back from cron.job and run it yourself. The cutoff
    depends on today, but every month of 2026 that holds rows ends before it."""
    make_events(lake_pg, "cronned")
    create_archiver(lake_pg, "cronned")
    command = "CALL c19.archive_cronned(date_trunc('month', now() - interval '2 months'))"
    lake_pg.execute(
        "SELECT cron.schedule('c19-maintenance', '@hourly', 'CALL partman.run_maintenance_proc()')"
    )
    lake_pg.execute("SELECT cron.schedule('c19-archive', '0 3 1 * *', %s)", [command])
    try:
        jobs = lake_pg.execute(
            "SELECT jobname, schedule FROM cron.job WHERE jobname LIKE 'c19-%' ORDER BY jobname"
        ).fetchall()
        (retention,) = lake_pg.execute(
            "SELECT retention FROM partman.part_config WHERE parent_table = 'c19.cronned'"
        ).fetchone()
        (stored,) = lake_pg.execute(
            "SELECT command FROM cron.job WHERE jobname = 'c19-archive'"
        ).fetchone()
        lake_pg.execute(stored)
    finally:
        lake_pg.execute("SELECT cron.unschedule(jobid) FROM cron.job WHERE jobname LIKE 'c19-%'")
    assert jobs == _a([("c19-archive", "0 3 1 * *"), ("c19-maintenance", "@hourly")])
    assert retention is _a(None)
    assert count(lake_pg, "cronned") == _a(0)
    assert count(lake_pg, "cronned_archive") == _a(ALL_ROWS)


def test_the_archive_skips_months(lake_pg):
    """A query on the archive alone goes to DuckDB whole. The archive holds a file per month.
    How many does a January query open?"""
    make_events(lake_pg, "pruned")
    create_archiver(lake_pg, "pruned")
    archive(lake_pg, "pruned", "2026-04-01")
    lines = plan(
        lake_pg,
        "SELECT event_type, count(*) FROM pruned_archive "
        "WHERE event_time < '2026-02-01' GROUP BY 1",
        verbose=True,
    )
    assert data_files(lake_pg, "pruned_archive") == _a([("DATA", 3)])
    assert lines[0] == _a("Custom Scan (Query Pushdown)")
    assert _a("Data Files Scanned: 1") in lines


def test_union_all_sends_only_the_archive_to_duckdb(lake_pg):
    """A view joins hot and cold with UNION ALL. Postgres groups and scans the heap; which
    node reads the archive, and in which engine? For a query on recent rows only, DuckDB
    knows from the bounds that no archive file matches. What does its plan show?"""
    make_events(lake_pg, "fanned")
    create_archiver(lake_pg, "fanned")
    archive(lake_pg, "fanned", "2026-04-01")
    lake_pg.execute(
        "CREATE VIEW fanned_all AS SELECT * FROM fanned UNION ALL SELECT * FROM fanned_archive"
    )
    grouped = plan(lake_pg, "SELECT event_type, count(*) FROM fanned_all GROUP BY 1")
    recent = plan(lake_pg, "SELECT count(*) FROM fanned_all WHERE event_time >= '2026-05-01'")
    archive_nodes = [line for line in grouped if "fanned_archive" in line]
    (total, distinct) = lake_pg.execute(
        "SELECT count(*), count(DISTINCT event_id) FROM fanned_all"
    ).fetchone()
    assert grouped[0] == _a("HashAggregate")
    assert archive_nodes == [_a("->  Foreign Scan on fanned_archive")]
    assert grouped.count("Engine: DuckDB") == _a(1)
    assert recent[-1] == _a("->  EMPTY_RESULT")
    assert (total, distinct) == _a((ALL_ROWS, ALL_ROWS))


def test_postgres_gets_small(lake_pg):
    """The tweet's claim, measured. Sum the bytes of every hot partition with its indexes,
    before and after archiving January to March, and the bytes of every archive file in the
    bucket. Does the heap shrink by more than five times what the bucket grows?"""
    make_events(lake_pg, "measured")
    create_archiver(lake_pg, "measured")
    heap_before = heap_bytes(lake_pg, "measured")
    bucket_before = bucket_bytes(lake_pg, "measured_archive")
    archive(lake_pg, "measured", "2026-04-01")
    shrink = heap_before - heap_bytes(lake_pg, "measured")
    growth = bucket_bytes(lake_pg, "measured_archive") - bucket_before
    (archive_heap,) = lake_pg.execute(
        "SELECT pg_total_relation_size('measured_archive')"
    ).fetchone()
    assert shrink > 0
    assert (shrink > 5 * growth) is _a(True)
    assert archive_heap == _a(0)


def test_archived_rows_can_still_change(lake_pg):
    """Correct an archived event with UPDATE: on the hot table it finds nothing, on the
    archive it finds the row. Then expire January with a DELETE that covers the whole month.
    That drops a data file from the metadata and writes no delete file."""
    make_events(lake_pg, "edited")
    create_archiver(lake_pg, "edited")
    archive(lake_pg, "edited", "2026-04-01")
    fix = "SET event_type = 'fixed' WHERE event_id = 1"
    hot = lake_pg.execute(f"UPDATE edited {fix}").rowcount
    cold = lake_pg.execute(f"UPDATE edited_archive {fix}").rowcount
    assert (hot, cold) == _a((0, 1))

    lake_pg.execute("DELETE FROM edited_archive WHERE event_time < '2026-02-01'")
    assert count(lake_pg, "edited_archive") == _a(1344 + 1488)
    assert data_files(lake_pg, "edited_archive") == _a([("DATA", 2)])
