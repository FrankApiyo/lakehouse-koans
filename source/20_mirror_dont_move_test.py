"""Mirror, don't move.

Chapter 19 moves old rows, so each row lives in one place. The other way keeps
every new row in Postgres and an always-current copy in Iceberg. Analytics read
only the copy, and an old heap partition can go once the copy has its rows.

pg_incremental, in this image, runs a command for each new range of a table's
identity values. It records the range in the same transaction as the command,
and schedules itself with pg_cron, every minute by default. With schedule :=
NULL you run it yourself: CALL incremental.execute_pipeline(name). It copies by
id, so a late row with an old timestamp is copied too. A time interval
pipeline copies by timestamp, and never copies a late row whose range is done.

The copy is stale between runs, and it never sees an UPDATE or a DELETE of a
row it has copied. The pg_lake docs suggest replacing a recent window in one
transaction, or a trigger that logs changes to a table that is synced instead.
Rows still in Postgres are stored twice. Once a partition is dropped, the copy
is the only one, as in chapter 19.

Other tools mirror through logical replication (chapter 15). pg_mooncake 0.3
keeps an Iceberg mirror about half a second behind, on the local filesystem;
its makers joined Databricks in 2025. OLake and streambed are CDC programs
that write Iceberg. supabase/etl writes DuckLake (chapter 14), not Iceberg.

Read more:
https://github.com/Snowflake-Labs/pg_lake/blob/v3.7.4/docs/use-case-iceberg-sync.md#sync-new-rows-automatically
https://github.com/Snowflake-Labs/pg_lake/blob/v3.7.4/docs/use-case-iceberg-sync.md#updates-and-deletes
https://github.com/CrunchyData/pg_incremental/blob/v1.6.1/README.md#creating-a-sequence-pipeline
https://github.com/Mooncake-Labs/pg_mooncake/blob/v0.3/README.md#overview
"""

import psycopg
import pytest

from conftest import __
from stack import LAKE_DSN

PIPELINES = "c20-%"
ALL_ROWS = 4344
MONTHS = ("2026-01-01", "2026-02-01", "2026-03-01", "2026-04-01", "2026-05-01", "2026-06-01")


def forget_pipelines(conn):
    """Pipelines live in the incremental schema, so they outlive the chapter schema."""
    names = conn.execute(
        "SELECT pipeline_name FROM incremental.pipelines WHERE pipeline_name LIKE %s",
        [PIPELINES],
    ).fetchall()
    for (name,) in names:
        conn.execute("SELECT incremental.drop_pipeline(%s)", [name])


@pytest.fixture(scope="module", autouse=True)
def pg_incremental(_lake_core):
    with psycopg.connect(LAKE_DSN, autocommit=True) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS pg_cron")
        conn.execute("CREATE EXTENSION IF NOT EXISTS pg_incremental CASCADE")
        forget_pipelines(conn)
    yield
    with psycopg.connect(LAKE_DSN, autocommit=True) as conn:
        forget_pipelines(conn)


def make_events(conn, table):
    """A heap table with a partition per month from January to June 2026, an event an hour,
    and an empty Iceberg table for the copy."""
    conn.execute(
        f"CREATE TABLE {table} (event_id bigint GENERATED ALWAYS AS IDENTITY, "
        "event_time timestamptz NOT NULL, user_id bigint NOT NULL, event_type text) "
        "PARTITION BY RANGE (event_time)"
    )
    for start in MONTHS:
        conn.execute(
            f"CREATE TABLE {table}_p{start.replace('-', '')} PARTITION OF {table} "
            f"FOR VALUES FROM ('{start}') TO (timestamptz '{start}' + interval '1 month')"
        )
    conn.execute(f"CREATE TABLE {table}_default PARTITION OF {table} DEFAULT")
    conn.execute(
        f"INSERT INTO {table} (event_time, user_id, event_type) "
        "SELECT timestamptz '2026-01-01 00:00+00' + (i - 1) * interval '1 hour', i % 50, "
        f"'view' FROM generate_series(1, {ALL_ROWS}) i"
    )
    conn.execute(
        f"CREATE TABLE {table}_lake (LIKE {table}) USING iceberg "
        "WITH (partition_by = 'month(event_time)', autovacuum_enabled = 'false')"
    )


def count(conn, relation, where="true"):
    return conn.execute(f"SELECT count(*) FROM {relation} WHERE {where}").fetchone()[0]


def add_event(conn, table, at, event_type="view"):
    return conn.execute(
        f"INSERT INTO {table} (event_time, user_id, event_type) VALUES (%s, 7, %s) "
        "RETURNING event_id",
        [at, event_type],
    ).fetchone()[0]


def run(conn, table):
    conn.execute("CALL incremental.execute_pipeline(%s)", [f"c20-{table}"])


def start_mirror(conn, table):
    # >>> answer
    command = (
        f"INSERT INTO c20.{table}_lake SELECT * FROM c20.{table} "
        "WHERE event_id BETWEEN $1 AND $2"
    )
    conn.execute(
        "SELECT incremental.create_sequence_pipeline(%s, %s, %s, schedule := NULL)",
        [f"c20-{table}", f"c20.{table}", command],
    )
    # <<<


def test_pg_incremental_keeps_its_progress_in_tables(lake_pg):
    """The fixture created pg_cron and pg_incremental. Which version is installed? Its
    pipelines and their progress are rows in ordinary tables in the incremental schema, so
    a run records its progress in the same transaction as its command."""
    (version,) = lake_pg.execute(
        "SELECT extversion FROM pg_extension WHERE extname = 'pg_incremental'"
    ).fetchone()
    tables = [
        name
        for (name,) in lake_pg.execute(
            "SELECT table_name::text FROM information_schema.tables "
            "WHERE table_schema = 'incremental' AND table_type = 'BASE TABLE' ORDER BY 1"
        )
    ]
    assert version == _a("1.6")
    assert _a("sequence_pipelines") in tables


def test_a_pipeline_copies_what_is_there(lake_pg):
    """Implement start_mirror above. Call incremental.create_sequence_pipeline with:
    1. the pipeline name c20-{table},
    2. the source table c20.{table}, whose identity sequence it follows,
    3. the command INSERT INTO c20.{table}_lake SELECT * FROM c20.{table} WHERE event_id
       BETWEEN $1 AND $2, passed as a parameter so psycopg leaves $1 and $2 alone,
    4. schedule := NULL, so no cron job runs it behind your back.
    It copies every existing row at once, then remembers the last id it copied."""
    make_events(lake_pg, "mirrored")
    start_mirror(lake_pg, "mirrored")
    (last,) = lake_pg.execute(
        "SELECT last_processed_sequence_number FROM incremental.sequence_pipelines "
        "WHERE pipeline_name = 'c20-mirrored'"
    ).fetchone()
    jobs = count(lake_pg, "cron.job", "jobname LIKE 'pipeline:c20-mirrored%'")
    assert count(lake_pg, "mirrored_lake") == ALL_ROWS
    assert last == ALL_ROWS
    assert jobs == 0


def test_the_copy_waits_for_the_next_run(lake_pg):
    """Ten new events. Until the pipeline runs, the copy does not have them. A second run
    finds nothing to do and makes no snapshot. What does its NOTICE say?"""
    make_events(lake_pg, "waiting")
    start_mirror(lake_pg, "waiting")
    for _ in range(10):
        add_event(lake_pg, "waiting", "2026-06-30 12:00+00")
    assert count(lake_pg, "waiting_lake") == _a(ALL_ROWS)

    run(lake_pg, "waiting")
    assert count(lake_pg, "waiting_lake") == _a(ALL_ROWS + 10)

    notices = []
    lake_pg.add_notice_handler(lambda notice: notices.append(notice.message_primary))
    run(lake_pg, "waiting")
    assert notices == [_a("pipeline c20-waiting: no rows to process")]


def test_a_late_row_is_copied_by_its_id(lake_pg):
    """A late event for 15 January arrives. Its partition still exists, so it lands there, and
    its id is new, so the next run copies it. Which partition holds it, and does the copy?"""
    make_events(lake_pg, "late")
    start_mirror(lake_pg, "late")
    event_id = add_event(lake_pg, "late", "2026-01-15 12:00+00", "late")
    (partition,) = lake_pg.execute(
        "SELECT tableoid::regclass::text FROM late WHERE event_id = %s", [event_id]
    ).fetchone()
    run(lake_pg, "late")
    assert partition == _a("late_p20260101")
    assert count(lake_pg, "late_lake", "event_type = 'late'") == _a(1)


def test_a_time_pipeline_skips_the_late_row(lake_pg):
    """A time interval pipeline copies whole days once they are over, from 1 January 2026 to
    today in one batch. Then the late January event arrives. Its day is done. Is it copied?"""
    make_events(lake_pg, "bytime")
    command = (
        "INSERT INTO c20.bytime_lake SELECT * FROM c20.bytime "
        "WHERE event_time >= $1 AND event_time < $2"
    )
    lake_pg.execute(
        "SELECT incremental.create_time_interval_pipeline('c20-bytime', '1 day', %s, "
        "batched := true, start_time := '2026-01-01', schedule := NULL)",
        [command],
    )
    assert count(lake_pg, "bytime_lake") == _a(ALL_ROWS)
    add_event(lake_pg, "bytime", "2026-01-15 12:00+00", "late")
    run(lake_pg, "bytime")
    assert count(lake_pg, "bytime_lake", "event_type = 'late'") == _a(0)


def test_an_update_never_reaches_the_copy(lake_pg):
    """Correct event 1 in Postgres after it was copied. The pipeline only looks for new ids.
    What does the copy say about event 1 after the next run?"""
    make_events(lake_pg, "updated")
    start_mirror(lake_pg, "updated")
    lake_pg.execute("UPDATE updated SET event_type = 'fixed' WHERE event_id = 1")
    run(lake_pg, "updated")
    (copied,) = lake_pg.execute(
        "SELECT event_type FROM updated_lake WHERE event_id = 1"
    ).fetchone()
    assert copied == _a("view")


def refresh_window(conn, table, since):
    # >>> answer
    with conn.transaction():
        conn.execute(f"DELETE FROM {table}_lake WHERE event_time >= %s", [since])
        conn.execute(
            f"INSERT INTO {table}_lake SELECT * FROM {table} WHERE event_time >= %s", [since]
        )
    # <<<


def test_replace_a_recent_window(lake_pg):
    """Implement refresh_window above. In one transaction (with conn.transaction():):
    1. DELETE FROM {table}_lake WHERE event_time >= since.
    2. INSERT INTO {table}_lake SELECT * FROM {table} WHERE event_time >= since.
    Pass since as a parameter. Readers see the old window or the new one, never neither.
    With a month partition spec, the delete only touches the newest files."""
    make_events(lake_pg, "recent")
    start_mirror(lake_pg, "recent")
    lake_pg.execute(f"UPDATE recent SET event_type = 'fixed' WHERE event_id = {ALL_ROWS}")
    refresh_window(lake_pg, "recent", "2026-06-01")
    (copied,) = lake_pg.execute(
        f"SELECT event_type FROM recent_lake WHERE event_id = {ALL_ROWS}"
    ).fetchone()
    assert copied == "fixed"
    assert count(lake_pg, "recent_lake") == ALL_ROWS


def drop_if_copied(conn, table, partition):
    # >>> answer
    (newest,) = conn.execute(f"SELECT max(event_id) FROM {partition}").fetchone()
    (last,) = conn.execute(
        "SELECT last_processed_sequence_number FROM incremental.sequence_pipelines "
        "WHERE pipeline_name = %s",
        [f"c20-{table}"],
    ).fetchone()
    if newest is not None and newest > last:
        return False
    conn.execute(f"DROP TABLE {partition}")
    return True
    # <<<


def test_drop_a_partition_only_once_it_is_copied(lake_pg):
    """Implement drop_if_copied above:
    1. Read the highest event_id in {partition}.
    2. Read last_processed_sequence_number of pipeline c20-{table} from
       incremental.sequence_pipelines.
    3. If the partition holds an id above it, return False and drop nothing.
    4. Otherwise DROP TABLE {partition} and return True.
    A late January event arrives before the pipeline runs, so January must wait."""
    make_events(lake_pg, "dropped")
    start_mirror(lake_pg, "dropped")
    add_event(lake_pg, "dropped", "2026-01-20 08:00+00", "late")
    assert drop_if_copied(lake_pg, "dropped", "dropped_p20260101") is False
    assert drop_if_copied(lake_pg, "dropped", "dropped_p20260201") is True

    run(lake_pg, "dropped")
    assert drop_if_copied(lake_pg, "dropped", "dropped_p20260101") is True
    assert count(lake_pg, "dropped", "event_time < '2026-03-01'") == 0
    assert count(lake_pg, "dropped_lake") == ALL_ROWS + 1


def test_analytics_read_only_the_copy(lake_pg):
    """The copy holds every row, so a report reads it alone, and DuckDB runs all of it. In
    chapter 19 the same report needed a UNION ALL and Postgres grouped the rows. What is the
    top node here?"""
    make_events(lake_pg, "report")
    start_mirror(lake_pg, "report")
    lines = [
        line
        for (line,) in lake_pg.execute(
            "EXPLAIN (COSTS OFF) SELECT event_type, count(*) FROM report_lake GROUP BY 1"
        )
    ]
    assert lines[0] == _a("Custom Scan (Query Pushdown)")


def test_recent_rows_live_twice(lake_pg):
    """Drop January to March from Postgres once they are copied. April to June stay in the
    heap, and the copy has them too. How many rows are in each place, and in both?"""
    make_events(lake_pg, "twice")
    start_mirror(lake_pg, "twice")
    for start in MONTHS[:3]:
        lake_pg.execute(f"DROP TABLE twice_p{start.replace('-', '')}")
    (both,) = lake_pg.execute(
        "SELECT count(*) FROM twice t WHERE EXISTS "
        "(SELECT 1 FROM twice_lake l WHERE l.event_id = t.event_id)"
    ).fetchone()
    assert count(lake_pg, "twice") == _a(720 + 744 + 720)
    assert count(lake_pg, "twice_lake") == _a(ALL_ROWS)
    assert both == _a(720 + 744 + 720)


def test_a_delete_must_reach_both(lake_pg):
    """User 7 asks to be forgotten. A DELETE on the heap leaves their rows in the copy.
    Delete from both in one transaction, and both commit together."""
    make_events(lake_pg, "forget")
    start_mirror(lake_pg, "forget")
    lake_pg.execute("DELETE FROM forget WHERE user_id = 7")
    run(lake_pg, "forget")
    assert count(lake_pg, "forget", "user_id = 7") == _a(0)
    assert count(lake_pg, "forget_lake", "user_id = 7") == _a(87)

    with lake_pg.transaction():
        lake_pg.execute("DELETE FROM forget WHERE user_id = 7")
        lake_pg.execute("DELETE FROM forget_lake WHERE user_id = 7")
    assert count(lake_pg, "forget_lake", "user_id = 7") == _a(0)


def test_a_scheduled_pipeline_is_a_cron_job(lake_pg):
    """Leave out schedule, and pass execute_immediately := false. The pipeline becomes a
    pg_cron job. What is the job called, and how often does it run? Dropping the pipeline
    removes the job."""
    make_events(lake_pg, "cronned")
    command = (
        "INSERT INTO c20.cronned_lake SELECT * FROM c20.cronned "
        "WHERE event_id BETWEEN $1 AND $2"
    )
    lake_pg.execute(
        "SELECT incremental.create_sequence_pipeline('c20-cronned', 'c20.cronned', %s, "
        "execute_immediately := false)",
        [command],
    )
    try:
        jobs = lake_pg.execute(
            "SELECT jobname, schedule FROM cron.job WHERE jobname LIKE '%c20-cronned%'"
        ).fetchall()
    finally:
        lake_pg.execute("SELECT incremental.drop_pipeline('c20-cronned')")
    assert jobs == _a([("pipeline:c20-cronned", "* * * * *")])
    assert count(lake_pg, "cron.job", "jobname LIKE '%c20-cronned%'") == _a(0)
