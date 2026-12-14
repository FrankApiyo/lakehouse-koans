"""pg_partman and pg_cron.

pg_partman creates partitions ahead of time. It cannot move once created, so
CREATE EXTENSION pg_partman SCHEMA partman picks its schema for good.
partman.create_parent(p_parent_table, p_control, p_interval, p_premake,
p_start_partition), also called create_partition since 5.4, records your table in
partman.part_config. It creates partitions named after their start, such as
events_p20990101, plus events_default: from p_start_partition, or premake
intervals before now, to premake intervals after now.

partman.run_maintenance() keeps premake partitions ahead of the newest partition
that holds rows, and does nothing when nothing is missing. run_maintenance_proc()
commits after each table, so it runs outside a transaction block. A row in the
default for a month partman wants to create stops that table, with a WARNING.
A unique index without the partition key goes on the template table,
partman.template_<schema>_<table>; partitions created after that get it.

pg_cron runs SQL on a cron schedule. cron.schedule(name, schedule, command) adds
or replaces a row in cron.job; cron.unschedule(name) removes it. Jobs run in the
database cron.database_name names, here postgres.

A common mistake: retention (retention in part_config) on a table whose old
partitions must be archived first. Maintenance detaches partitions older than
that, or drops them if retention_keep_table is false, and never copies them.

Read more:
https://github.com/pgpartman/pg_partman/blob/v5.5.1/doc/pg_partman.md#run_maintenance
https://github.com/pgpartman/pg_partman/blob/v5.5.1/doc/pg_partman.md#retention
https://github.com/citusdata/pg_cron/blob/v1.6.8/README.md#managing-and-creating-jobs
https://github.com/Snowflake-Labs/pg_lake/blob/main/docs/use-case-archiving.md#automate-it
"""

import psycopg
import pytest

from conftest import __
from stack import CORE_DSN

JOBS = "c04-%"


def forget_chapter(conn, chapter):
    """partman keeps its config and templates outside the chapter schema, so they outlive it."""
    conn.execute("SELECT cron.unschedule(jobid) FROM cron.job WHERE jobname LIKE %s", [JOBS])
    templates = conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'partman' AND tablename LIKE %s",
        [f"template\\_{chapter}\\_%"],
    ).fetchall()
    for (template,) in templates:
        conn.execute(f"DROP TABLE partman.{template}")
    conn.execute("DELETE FROM partman.part_config_sub WHERE sub_parent LIKE %s", [f"{chapter}.%"])
    conn.execute("DELETE FROM partman.part_config WHERE parent_table LIKE %s", [f"{chapter}.%"])


@pytest.fixture(scope="module", autouse=True)
def partman(_core):
    with psycopg.connect(CORE_DSN, autocommit=True) as conn:
        conn.execute("CREATE SCHEMA IF NOT EXISTS partman")
        conn.execute("CREATE EXTENSION IF NOT EXISTS pg_partman SCHEMA partman")
        forget_chapter(conn, _core)
    yield
    with psycopg.connect(CORE_DSN, autocommit=True) as conn:
        forget_chapter(conn, _core)


def make_events(pg, table, start="2099-01-01", interval="1 month", premake=4):
    """A partitioned table handed to partman. Dates in 2099 keep it clear of today."""
    pg.execute(
        f"CREATE TABLE {table} (event_id bigint NOT NULL, event_time timestamptz NOT NULL) "
        "PARTITION BY RANGE (event_time)"
    )
    start_partition = f", p_start_partition := '{start}'" if start else ""
    pg.execute(
        f"SELECT partman.create_parent(p_parent_table := 'c04.{table}', "
        f"p_control := 'event_time', p_interval := '{interval}', "
        f"p_premake := {premake}{start_partition})"
    )


def partitions(pg, table):
    """partman's own list, oldest first, without the default."""
    return [
        name
        for (name,) in pg.execute(
            "SELECT partition_tablename FROM partman.show_partitions(%s)", [f"c04.{table}"]
        )
    ]


def add_event(pg, table, event_id, at):
    return pg.execute(
        f"INSERT INTO {table} VALUES ({event_id}, '{at}') RETURNING tableoid::regclass::text"
    ).fetchone()[0]


def maintain(pg, table):
    pg.execute("SELECT partman.run_maintenance(%s)", [f"c04.{table}"])


def test_partman_lives_in_the_schema_you_name(pg):
    """The fixture ran CREATE SCHEMA IF NOT EXISTS partman and CREATE EXTENSION IF NOT EXISTS
    pg_partman SCHEMA partman. Run the second again: IF NOT EXISTS turns the error into a
    notice. Which schema holds pg_partman, and what does the notice say?"""
    notices = []
    pg.add_notice_handler(lambda notice: notices.append(notice.message_primary))
    pg.execute("CREATE EXTENSION IF NOT EXISTS pg_partman SCHEMA partman")

    (schema,) = pg.execute(
        "SELECT extnamespace::regnamespace::text FROM pg_extension WHERE extname = 'pg_partman'"
    ).fetchone()
    assert schema == _a("partman")
    assert notices == [_a('extension "pg_partman" already exists, skipping')]


def test_create_parent_starts_premake_months_before_now(pg):
    """No p_start_partition, premake 4, monthly. partman starts four months before this month
    and stops four months after it. How many partitions does show_partitions list?"""
    make_events(pg, "recent", start=None)
    assert len(partitions(pg, "recent")) == _a(9)
    (default,) = pg.execute("SELECT to_regclass('recent_default')::text").fetchone()
    assert default == _a("recent_default")


def test_create_parent_starts_at_the_start_partition(pg):
    """p_start_partition is January 2099, already more than four months past now, so
    create_parent makes the first partition only. What is it called?"""
    make_events(pg, "early")
    assert partitions(pg, "early") == _a(["early_p20990101"])


def test_maintenance_premakes_ahead_of_the_newest_row(pg):
    """run_maintenance looks for the newest partition that holds a row. With none, it makes
    nothing. Add an event in January 2099 and run it again, then once more."""
    make_events(pg, "ahead")
    maintain(pg, "ahead")
    assert len(partitions(pg, "ahead")) == _a(1)

    add_event(pg, "ahead", 1, "2099-01-15")
    maintain(pg, "ahead")
    assert partitions(pg, "ahead")[-1] == _a("ahead_p20990501")

    maintain(pg, "ahead")
    assert len(partitions(pg, "ahead")) == _a(5)


def test_the_template_shapes_partitions_made_after_it_changes(pg):
    """A unique index on event_id alone is refused on the parent (chapter 03). Put it on the
    template instead, then let maintenance make four more partitions. Which is the first
    partition with a unique index, and how many have one?"""
    make_events(pg, "orders")
    (template,) = pg.execute(
        "SELECT template_table FROM partman.part_config WHERE parent_table = 'c04.orders'"
    ).fetchone()
    assert template == _a("partman.template_c04_orders")
    pg.execute(f"CREATE UNIQUE INDEX ON {template} (event_id)")

    add_event(pg, "orders", 1, "2099-01-15")
    maintain(pg, "orders")
    unique = pg.execute(
        "SELECT c.relname::text FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid "
        "WHERE i.indisunique AND c.relname LIKE 'orders\\_p%' ORDER BY 1"
    ).fetchall()
    names = [name for (name,) in unique]
    assert names[0] == _a("orders_p20990201")
    assert len(names) == _a(4)


def test_run_maintenance_proc_commits_so_it_runs_on_its_own(pg):
    """run_maintenance_proc() maintains every table partman knows, with a COMMIT after each.
    Inside a transaction block that COMMIT is refused. Outside, it works. How many
    partitions does proc have after it?"""
    make_events(pg, "proc")
    add_event(pg, "proc", 1, "2099-01-15")
    with pytest.raises(psycopg.errors.InvalidTransactionTermination) as refused:
        with pg.transaction():
            pg.execute("CALL partman.run_maintenance_proc()")
    assert _a("invalid transaction termination") in str(refused.value)

    pg.execute("CALL partman.run_maintenance_proc()")
    assert len(partitions(pg, "proc")) == _a(5)


def test_a_future_row_in_the_default_stalls_maintenance(pg):
    """An event for March 2099 arrives before March has a partition, so it lands in the
    default. Then a January event arrives, and maintenance wants February to May. March
    cannot be created over the row in the default. What happens?"""
    make_events(pg, "stalled")
    assert add_event(pg, "stalled", 1, "2099-03-15") == _a("stalled_default")
    add_event(pg, "stalled", 2, "2099-01-15")

    warnings = []
    pg.add_notice_handler(lambda notice: warnings.append(notice.message_primary))
    maintain(pg, "stalled")

    assert partitions(pg, "stalled") == _a(["stalled_p20990101"])
    assert _a("would be violated by some row") in warnings[0]
    in_default = pg.execute(
        "SELECT count FROM partman.check_default() WHERE default_table = 'c04.stalled_default'"
    ).fetchone()[0]
    assert in_default == _a(1)


def unstall(pg, table):
    # >>> answer
    with pg.transaction():
        pg.execute(f"CREATE TEMP TABLE parked ON COMMIT DROP AS SELECT * FROM {table}_default")
        pg.execute(f"DELETE FROM {table}_default")
        pg.execute(f"SELECT partman.run_maintenance('c04.{table}')")
        pg.execute(f"INSERT INTO {table} SELECT * FROM parked")
    # <<<


def test_park_the_future_rows_then_maintain(pg):
    """Implement unstall above. In one transaction (with pg.transaction():):
    1. Copy {table}_default into a temporary table: CREATE TEMP TABLE parked ON COMMIT DROP
       AS SELECT * FROM {table}_default.
    2. Empty {table}_default.
    3. Run partman.run_maintenance('c04.{table}').
    4. Insert the parked rows back through the parent, {table}, so each finds its partition.
    The better fix is a premake that covers every future time your application writes."""
    make_events(pg, "unstalled")
    add_event(pg, "unstalled", 1, "2099-03-15")
    add_event(pg, "unstalled", 2, "2099-01-15")

    unstall(pg, "unstalled")

    where = pg.execute(
        "SELECT event_id, tableoid::regclass::text FROM unstalled ORDER BY event_id"
    ).fetchall()
    assert where == [(1, "unstalled_p20990301"), (2, "unstalled_p20990101")]
    assert partitions(pg, "unstalled")[-1] == "unstalled_p20990501"


def make_history(pg, table, keep_table):
    """Yearly partitions from 2020, a row a week until the end of 2022, retention 3 years."""
    make_events(pg, table, start="2020-01-01", interval="1 year", premake=1)
    pg.execute(
        f"INSERT INTO {table} SELECT row_number() OVER (), t "
        "FROM generate_series(timestamptz '2020-01-01', '2022-12-31', '1 week') AS t"
    )
    pg.execute(
        "UPDATE partman.part_config SET retention = '3 years', retention_keep_table = %s "
        "WHERE parent_table = %s",
        [keep_table, f"c04.{table}"],
    )


def test_retention_detaches_old_partitions_without_copying_them(pg):
    """retention_keep_table is true by default. Maintenance detaches every partition older
    than three years. Where are the 2020 rows now?"""
    make_history(pg, "kept", keep_table=True)
    maintain(pg, "kept")

    in_2020 = "WHERE event_time < '2021-01-01'"
    assert pg.execute(f"SELECT count(*) FROM kept {in_2020}").fetchone()[0] == _a(0)
    assert pg.execute("SELECT count(*) FROM kept_p20200101").fetchone()[0] == _a(53)
    (attached,) = pg.execute(
        "SELECT relispartition FROM pg_class WHERE oid = 'kept_p20200101'::regclass"
    ).fetchone()
    assert attached is _a(False)


def test_retention_can_drop_rows_nobody_archived(pg):
    """With retention_keep_table false, maintenance drops the old partitions. The capstone
    must copy each partition to Iceberg first, so it never turns retention on. What is left
    of 2020?"""
    make_history(pg, "gone", keep_table=False)
    maintain(pg, "gone")

    assert pg.execute("SELECT to_regclass('gone_p20200101')").fetchone()[0] is _a(None)
    in_2020 = "WHERE event_time < '2021-01-01'"
    assert pg.execute(f"SELECT count(*) FROM gone {in_2020}").fetchone()[0] == _a(0)


def cron_job(pg, name):
    return pg.execute(
        "SELECT jobid, schedule, command, database, active FROM cron.job WHERE jobname = %s",
        [name],
    ).fetchone()


def test_cron_schedule_is_a_row_in_cron_job(pg):
    """Schedule partman's maintenance for 03:00 on the first of each month. The job is a row
    in cron.job. Schedule the same name again, hourly: the row changes, its jobid does not.
    Unschedule it, and a second unschedule finds nothing."""
    command = "CALL partman.run_maintenance_proc()"
    pg.execute("SELECT cron.schedule('c04-monthly', '0 3 1 * *', %s)", [command])
    jobid, schedule, _, database, active = cron_job(pg, "c04-monthly")
    assert (schedule, database, active) == _a(("0 3 1 * *", "postgres", True))

    pg.execute("SELECT cron.schedule('c04-monthly', '@hourly', %s)", [command])
    again, schedule, _, _, _ = cron_job(pg, "c04-monthly")
    assert again == jobid
    assert schedule == _a("@hourly")

    assert pg.execute("SELECT cron.unschedule('c04-monthly')").fetchone()[0] is _a(True)
    with pytest.raises(psycopg.errors.InternalError):
        pg.execute("SELECT cron.unschedule('c04-monthly')")


def test_cron_refuses_a_schedule_it_cannot_read(pg):
    """Five fields (minute hour day month weekday), an @ name such as @hourly, or 1 to 59
    seconds. $ is the last day of the month. Which of these does pg_cron accept? Each job is
    created inactive, so none ever runs."""
    candidates = ["0 3 1 * *", "@hourly", "30 seconds", "90 seconds", "61 * * * *", "0 12 $ * *"]
    accepted = []
    for number, schedule in enumerate(candidates):
        name = f"c04-candidate-{number}"
        try:
            pg.execute(
                "SELECT cron.schedule_in_database(%s, %s, 'SELECT 1', 'postgres', active := false)",
                [name, schedule],
            )
        except psycopg.errors.InvalidParameterValue:
            continue
        accepted = [*accepted, schedule]
        pg.execute("SELECT cron.unschedule(%s)", [name])
    assert accepted == _a(["0 3 1 * *", "@hourly", "30 seconds", "0 12 $ * *"])


def schedule_maintenance(pg, table):
    # >>> answer
    (jobid,) = pg.execute(
        "SELECT cron.schedule(%s, '0 3 1 * *', %s)",
        [f"c04-{table}", f"SELECT partman.run_maintenance('c04.{table}')"],
    ).fetchone()
    return jobid
    # <<<


def test_run_the_scheduled_command_yourself(pg):
    """Implement schedule_maintenance above. Schedule a job named c04-{table}, at 03:00 on
    the first of each month, whose command is SELECT partman.run_maintenance('c04.{table}').
    Return the jobid cron.schedule returns: pg.execute(...).fetchone()[0].
    Waiting for cron makes a koan slow and flaky, so this one reads the command back from
    cron.job and runs it."""
    make_events(pg, "scheduled")
    add_event(pg, "scheduled", 1, "2099-01-15")
    jobid = schedule_maintenance(pg, "scheduled")
    try:
        (command, database) = pg.execute(
            "SELECT command, database FROM cron.job WHERE jobid = %s", [jobid]
        ).fetchone()
        assert database == "postgres"
        pg.execute(command)
    finally:
        pg.execute("SELECT cron.unschedule(%s::bigint)", [jobid])
    assert len(partitions(pg, "scheduled")) == 5
