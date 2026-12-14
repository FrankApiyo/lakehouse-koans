"""Partitioning.

A partitioned table holds no rows itself. PARTITION BY RANGE (ts) splits it into
partitions, and each partition is an ordinary table with its own range, FROM
inclusive and TO exclusive. Postgres routes every row to the partition its key
falls in. tableoid::regclass names the partition a row sits in.

A row that fits no partition is refused, unless the table has a DEFAULT
partition, which catches everything the others do not. A late row lands there.
While it sits there, Postgres refuses to create a partition whose range covers it.

The planner reads the WHERE clause and drops partitions that cannot match. This
is partition pruning, and EXPLAIN shows only the partitions that are left. It
works on the partition key only. Values known only when the query runs, such as
a parameter or a subquery, are pruned at run time instead.

Old data leaves a partitioned table by whole partitions. DELETE marks every row a dead
tuple and leaves the bytes for VACUUM, as in chapter 02. DROP TABLE removes the
partition and its file at once. DETACH PARTITION keeps the rows in a table of
their own, to copy somewhere first. DETACH ... CONCURRENTLY takes a weaker lock,
but not in a transaction block and not while a DEFAULT partition exists.

An index created on the parent is created on every partition, now and later.
A unique index must include the partition key.

Read more:
https://www.postgresql.org/docs/18/ddl-partitioning.html#DDL-PARTITIONING-DECLARATIVE-MAINTENANCE
https://www.postgresql.org/docs/18/ddl-partitioning.html#DDL-PARTITION-PRUNING
https://www.postgresql.org/docs/18/ddl-partitioning.html#DDL-PARTITIONING-DECLARATIVE-LIMITATIONS
https://www.postgresql.org/docs/18/sql-altertable.html#SQL-ALTERTABLE-DETACH-PARTITION
"""

import re

import psycopg
import pytest

from conftest import __

MONTHS = (
    ("2026_01", "2026-01-01", "2026-02-01"),
    ("2026_02", "2026-02-01", "2026-03-01"),
    ("2026_03", "2026-03-01", "2026-04-01"),
    ("2026_04", "2026-04-01", "2026-05-01"),
)


def make_readings(pg, table, default=True):
    """One reading an hour from January to April 2026, in a partition per month.

    Autovacuum is off on every partition, so dead tuples stay until you look at them.
    """
    pg.execute(
        f"CREATE TABLE {table} (ts timestamptz NOT NULL, device int NOT NULL, value numeric) "
        "PARTITION BY RANGE (ts)"
    )
    for month, start, end in MONTHS:
        pg.execute(
            f"CREATE TABLE {table}_{month} PARTITION OF {table} "
            f"FOR VALUES FROM ('{start}') TO ('{end}') WITH (autovacuum_enabled = false)"
        )
    if default:
        pg.execute(
            f"CREATE TABLE {table}_default PARTITION OF {table} DEFAULT "
            "WITH (autovacuum_enabled = false)"
        )
    pg.execute(
        f"INSERT INTO {table} "
        "SELECT ts, extract(hour FROM ts)::int % 10, 1 "
        "FROM generate_series(timestamptz '2026-01-01', '2026-04-30 23:00', '1 hour') AS ts"
    )


def landed_in(pg, table, ts):
    """Insert one reading and return the name of the partition it went to."""
    return pg.execute(
        f"INSERT INTO {table} VALUES ('{ts}', 1, 1) RETURNING tableoid::regclass::text"
    ).fetchone()[0]


def scanned(pg, query, analyze=False):
    """The partitions in the plan, sorted. With analyze, only those that really ran."""
    options = "ANALYZE, COSTS OFF, TIMING OFF, SUMMARY OFF, BUFFERS OFF" if analyze else "COSTS OFF"
    plan = [line for (line,) in pg.execute(f"EXPLAIN ({options}) {query}")]
    return sorted(
        match.group(1)
        for line in plan
        if "(never executed)" not in line
        for match in [re.search(r"Scan(?: using \w+)? on (\w+)", line)]
        if match
    )


def dead_tuples(pg, table):
    """n_dead_tup for one table. Statistics travel in batches; the flush sends ours now."""
    pg.execute("SELECT pg_stat_force_next_flush()")
    return pg.execute(
        "SELECT n_dead_tup FROM pg_stat_user_tables WHERE relid = %s::regclass", [table]
    ).fetchone()[0]


def test_a_row_lands_in_the_partition_its_time_falls_in(pg):
    """routed has a partition per month, routed_2026_01 to routed_2026_04. Where do a reading
    from Valentine's Day and one from exactly midnight on 1 March go? TO is exclusive."""
    make_readings(pg, "routed", default=False)
    assert landed_in(pg, "routed", "2026-02-14 09:00") == _a("routed_2026_02")
    assert landed_in(pg, "routed", "2026-03-01 00:00") == _a("routed_2026_03")


def test_the_default_partition_catches_a_late_row(pg):
    """A reading from Christmas Eve 2025 arrives late. Without a DEFAULT partition Postgres
    refuses it. Add one, and the same row goes in. Where?"""
    make_readings(pg, "late", default=False)
    with pytest.raises(psycopg.errors.CheckViolation) as refused:
        landed_in(pg, "late", "2025-12-24 18:00")
    assert _a("no partition of relation") in str(refused.value)

    pg.execute("CREATE TABLE late_default PARTITION OF late DEFAULT")
    assert landed_in(pg, "late", "2025-12-24 18:00") == _a("late_default")


def test_the_planner_skips_partitions_the_where_rules_out(pg):
    """Which partitions does each query scan? The default could hold any time outside the
    four months, so it stays in a plan whose range runs past April."""
    make_readings(pg, "pruned")
    february = "SELECT count(*) FROM pruned WHERE ts >= '2026-02-01' AND ts < '2026-03-01'"
    assert scanned(pg, february) == _a(["pruned_2026_02"])

    from_march = "SELECT count(*) FROM pruned WHERE ts >= '2026-03-01'"
    assert scanned(pg, from_march) == _a(["pruned_2026_03", "pruned_2026_04", "pruned_default"])


def test_pruning_works_on_the_partition_key_only(pg):
    """device is not the partition key. Any partition may hold device 3. How many partitions
    does the plan scan, the default included?"""
    make_readings(pg, "keyless")
    plan = scanned(pg, "SELECT count(*) FROM keyless WHERE device = 3")
    assert len(plan) == _a(5)


def test_a_parameter_is_pruned_when_the_query_starts(pg):
    """A generic plan is made once for any value of $1, so the planner cannot prune. The
    executor prunes when it starts, and EXPLAIN reports "Subplans Removed: N". What is N?"""
    make_readings(pg, "prepared")
    pg.execute("SET plan_cache_mode = force_generic_plan")
    pg.execute(
        "PREPARE one_day(timestamptz) AS "
        "SELECT count(*) FROM prepared WHERE ts >= $1 AND ts < $1 + interval '1 day'"
    )
    plan = "\n".join(line for (line,) in pg.execute("EXPLAIN (COSTS OFF) EXECUTE one_day('2026-02-10')"))
    assert int(re.search(r"Subplans Removed: (\d+)", plan).group(1)) == _a(4)
    assert scanned(pg, "EXECUTE one_day('2026-02-10')") == _a(["prepared_2026_02"])


def test_a_subquery_is_pruned_while_the_query_runs(pg):
    """The subquery's value is known only once the query runs. Every partition stays in the
    plan, and EXPLAIN ANALYZE marks the pruned ones "(never executed)". Which ones ran?"""
    make_readings(pg, "subquery")
    query = "SELECT count(*) FROM subquery WHERE ts >= (SELECT timestamptz '2026-04-15')"
    assert len(scanned(pg, query)) == 5
    assert scanned(pg, query, analyze=True) == _a(["subquery_2026_04", "subquery_default"])


def test_delete_leaves_dead_tuples_and_the_bytes(pg):
    """Delete every January reading, one a hour for 31 days. The rows are gone from queries.
    How many dead tuples stay behind, and does the partition shrink?"""
    make_readings(pg, "deleted")
    size = "SELECT pg_relation_size('deleted_2026_01')"
    before = pg.execute(size).fetchone()[0]
    pg.execute("DELETE FROM deleted WHERE ts >= '2026-01-01' AND ts < '2026-02-01'")

    assert pg.execute("SELECT count(*) FROM deleted_2026_01").fetchone()[0] == 0
    assert dead_tuples(pg, "deleted_2026_01") == _a(744)
    assert (pg.execute(size).fetchone()[0] == before) is _a(True)


def test_drop_removes_the_partition_and_its_bytes(pg):
    """Drop the January partition instead. No row is deleted one by one, so nothing is left
    for VACUUM: the table and its file are gone, and the partitions hold that many bytes less.
    How many partitions are left, the default included?"""
    make_readings(pg, "dropped")
    total = "SELECT sum(pg_relation_size(relid))::int FROM pg_partition_tree('dropped') WHERE isleaf"
    before = pg.execute(total).fetchone()[0]
    january = pg.execute("SELECT pg_relation_size('dropped_2026_01')").fetchone()[0]
    pg.execute("DROP TABLE dropped_2026_01")

    assert pg.execute("SELECT to_regclass('dropped_2026_01')").fetchone()[0] is _a(None)
    leaves = pg.execute("SELECT count(*) FROM pg_partition_tree('dropped') WHERE isleaf")
    assert leaves.fetchone()[0] == _a(4)
    assert pg.execute(total).fetchone()[0] == before - january


def test_detach_keeps_the_rows_in_a_table_of_their_own(pg):
    """Detach January. Queries on detached no longer see it, but the rows are still there,
    ready to copy elsewhere. Count both sides."""
    make_readings(pg, "detached")
    pg.execute("ALTER TABLE detached DETACH PARTITION detached_2026_01")

    january = "WHERE ts >= '2026-01-01' AND ts < '2026-02-01'"
    assert pg.execute(f"SELECT count(*) FROM detached {january}").fetchone()[0] == _a(0)
    assert pg.execute("SELECT count(*) FROM detached_2026_01").fetchone()[0] == _a(744)


def test_detach_concurrently_needs_no_default_partition(pg):
    """CONCURRENTLY is refused while a DEFAULT partition exists. Without one it works, and
    leaves a CHECK constraint on the detached table that repeats its old range. How many
    CHECK constraints does that table have?"""
    make_readings(pg, "with_default")
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState) as refused:
        pg.execute("ALTER TABLE with_default DETACH PARTITION with_default_2026_01 CONCURRENTLY")
    assert _a("default partition") in str(refused.value)

    make_readings(pg, "no_default", default=False)
    pg.execute("ALTER TABLE no_default DETACH PARTITION no_default_2026_01 CONCURRENTLY")
    checks = pg.execute(
        "SELECT count(*) FROM pg_constraint "
        "WHERE conrelid = 'no_default_2026_01'::regclass AND contype = 'c'"
    ).fetchone()[0]
    assert checks == _a(1)


def test_a_late_row_in_the_default_blocks_its_month(pg):
    """The Christmas Eve reading sits in overlap_default. Now create the partition for
    December 2025. Postgres checks the default first. What does it say?"""
    make_readings(pg, "overlap")
    landed_in(pg, "overlap", "2025-12-24 18:00")
    with pytest.raises(psycopg.errors.CheckViolation) as refused:
        pg.execute(
            "CREATE TABLE overlap_2025_12 PARTITION OF overlap "
            "FOR VALUES FROM ('2025-12-01') TO ('2026-01-01')"
        )
    assert _a("would be violated by some row") in str(refused.value)


def adopt_late_rows(pg, table, month, start, end):
    # >>> answer
    with pg.transaction():
        pg.execute(f"CREATE TABLE {table}_{month} (LIKE {table})")
        pg.execute(
            f"WITH moved AS (DELETE FROM {table}_default "
            f"WHERE ts >= '{start}' AND ts < '{end}' RETURNING *) "
            f"INSERT INTO {table}_{month} SELECT * FROM moved"
        )
        pg.execute(
            f"ALTER TABLE {table} ATTACH PARTITION {table}_{month} "
            f"FOR VALUES FROM ('{start}') TO ('{end}')"
        )
    # <<<


def test_move_late_rows_out_of_the_default_then_attach(pg):
    """Implement adopt_late_rows above. In one transaction (with pg.transaction():):
    1. CREATE TABLE {table}_{month} (LIKE {table}), a plain table, not yet a partition.
    2. Move the rows from start to end out of {table}_default into it, with
       WITH moved AS (DELETE ... RETURNING *) INSERT INTO ... SELECT * FROM moved.
    3. ALTER TABLE {table} ATTACH PARTITION {table}_{month} FOR VALUES FROM (start) TO (end).
    No query sees the rows twice or not at all."""
    make_readings(pg, "adopted")
    for ts in ("2025-11-30 23:00", "2025-12-24 18:00", "2025-12-31 23:00"):
        landed_in(pg, "adopted", ts)

    adopt_late_rows(pg, "adopted", "2025_12", "2025-12-01", "2026-01-01")

    where = pg.execute(
        "SELECT ts::date::text, tableoid::regclass::text FROM adopted "
        "WHERE ts < '2026-01-01' ORDER BY ts"
    ).fetchall()
    assert where == [
        ("2025-11-30", "adopted_default"),
        ("2025-12-24", "adopted_2025_12"),
        ("2025-12-31", "adopted_2025_12"),
    ]


def test_an_index_on_the_parent_reaches_every_partition(pg):
    """Create one index on the parent. pg_partition_tree on that index lists the index it
    made on each partition. How many, and does a partition created later get one too?"""
    make_readings(pg, "indexed")
    pg.execute("CREATE INDEX indexed_device ON indexed (device)")
    leaves = "SELECT count(*) FROM pg_partition_tree('indexed_device') WHERE isleaf"
    assert pg.execute(leaves).fetchone()[0] == _a(5)

    pg.execute(
        "CREATE TABLE indexed_2026_05 PARTITION OF indexed "
        "FOR VALUES FROM ('2026-05-01') TO ('2026-06-01')"
    )
    assert pg.execute(leaves).fetchone()[0] == _a(6)


def test_a_unique_key_must_include_the_partition_key(pg):
    """Each partition checks its own unique index, so a key without ts could repeat across
    months. Postgres refuses it. Which primary key does it accept?"""
    make_readings(pg, "keyed")
    with pytest.raises(psycopg.errors.FeatureNotSupported):
        pg.execute("ALTER TABLE keyed ADD PRIMARY KEY (device)")

    pg.execute(f"ALTER TABLE keyed ADD PRIMARY KEY ({_a('device, ts')})")
    columns = pg.execute(
        "SELECT array_agg(a.attname::text ORDER BY a.attname) FROM pg_index i "
        "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY (i.indkey) "
        "WHERE i.indrelid = 'keyed'::regclass AND i.indisprimary"
    ).fetchone()[0]
    assert columns == ["device", "ts"]
