"""Medallion pipelines.

Each layer of a pipeline has one job. Bronze keeps what arrived, as it
arrived: append only, duplicates and broken rows too, with the load that
brought them. Every later layer can be rebuilt from it. Silver is typed and
clean: one row per fact, unnested from the JSON, cast, deduplicated, without
PII. Gold answers a business question, such as revenue per day. A mart is the
gold one team gets, often as files that any engine can read.

A data test is a query that returns the failing rows; none means it passes.
dbt ships unique, not_null, accepted_values and relationships. Run tests at
each arrow, and reconcile counts: what went in equals what came out plus what
was rejected.

A rebuild must be idempotent: run it twice, get the same table. INSERT INTO
twice doubles it. DuckDB 2.0.1 refuses CREATE OR REPLACE on an Iceberg table,
so an overwrite is DELETE and INSERT in one transaction, one catalog commit.

A full refresh rebuilds a layer from bronze. An incremental refresh takes only
the bronze rows past a watermark. Put the watermark on load time, not event
time: a late event happened earlier but arrived later, and an event-time
watermark skips it. A late event also changes an old day in gold, so
recompute every day the new rows touch.

Read more:
https://www.youtube.com/watch?v=XjXApp5Wqdg&t=558s
https://www.youtube.com/watch?v=XjXApp5Wqdg&t=1032s
https://www.youtube.com/watch?v=VPpiaD0qtYg&t=30s
https://docs.getdbt.com/docs/build/data-tests#generic-data-tests
"""

import json
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal

import duckdb
import pytest

from conftest import __
from stack.fixtures import attach_catalog, duckdb_connection


def event(event_id, at, order_id, customer, currency, items):
    return json.dumps({
        "event_id": event_id,
        "type": "order_placed",
        "at": at,
        "payload": {
            "order_id": order_id,
            "currency": currency,
            "customer": {"id": customer, "email": f"c{customer}@ex.com"},
            "items": [{"sku": sku, "qty": qty, "price": price} for sku, qty, price in items],
        },
    })


E1 = event("e1", "2026-12-01 09:00:00", 1, 7, "KES", [("A", 2, "3.50"), ("B", 1, "10.00")])
E2 = event("e2", "2026-12-01 11:00:00", 2, 8, "kes", [("A", 1, "3.50")])
E3 = event("e3", "2026-12-01 12:00:00", 3, 9, "KES", [("C", "two", "1.00")])
E4 = event("e4", "2026-12-02 10:00:00", 4, 7, "UGX", [("B", 2, "10.00")])
E5 = event("e5", "2026-12-01 08:00:00", 5, 8, "KES", [("A", 4, "3.50")])

LOAD_1 = (datetime(2026, 12, 2, 1, 0), (E1, E2, E2, E3, '{"event_id": "e9", oops'))
LOAD_2 = (datetime(2026, 12, 3, 1, 0), (E4, E5, E2))

SILVER = (
    "event_id varchar, order_id int, customer_id int, ordered_at timestamp, currency varchar, "
    "sku varchar, qty int, price decimal(9, 2), _loaded_at timestamp"
)
GOLD = "day date, currency varchar, orders bigint, revenue decimal(18, 2)"


def make_layers(catalog, p):
    """Empty bronze, silver and gold tables for one pipeline, named <p>_bronze and so on."""
    catalog.execute(
        f"CREATE TABLE cat.c17.{p}_bronze (_load int, _loaded_at timestamp, raw varchar)"
    )
    catalog.execute(f"CREATE TABLE cat.c17.{p}_silver ({SILVER})")
    catalog.execute(f"CREATE TABLE cat.c17.{p}_gold ({GOLD})")


def land(catalog, p, number, load):
    """Append one load to bronze, line by line, as it came."""
    loaded_at, lines = load
    rows = ", ".join("(?, ?, ?)" for _ in lines)
    catalog.execute(
        f"INSERT INTO cat.c17.{p}_bronze VALUES {rows}",
        [value for line in lines for value in (number, loaded_at, line)],
    )


@contextmanager
def transaction(catalog):
    catalog.execute("BEGIN")
    try:
        yield
    except BaseException:
        catalog.execute("ROLLBACK")
        raise
    catalog.execute("COMMIT")


def snapshot_count(table):
    """Read on a fresh connection: one that committed may still list the snapshots it saw."""
    with attach_catalog() as fresh:
        (count,) = fresh.execute(
            f"SELECT count(*) FROM iceberg_snapshots(cat.c17.{table})"
        ).fetchone()
    return count


def test_bronze_keeps_what_arrived(catalog):
    """Land two loads. How many rows does bronze hold, how many are not valid JSON, and how many
    distinct event ids do the valid ones carry? Each load was one INSERT: how many snapshots?"""
    make_layers(catalog, "kept")
    land(catalog, "kept", 1, LOAD_1)
    land(catalog, "kept", 2, LOAD_2)
    rows, broken, events = catalog.execute(
        "SELECT count(*), count(*) FILTER (WHERE NOT json_valid(raw)), "
        "count(DISTINCT CASE WHEN json_valid(raw) THEN raw->>'$.event_id' END) "
        "FROM cat.c17.kept_bronze"
    ).fetchone()
    snapshots = snapshot_count("kept_bronze")
    assert rows == _a(8)
    assert broken == _a(1)
    assert events == _a(5)
    assert snapshots == _a(2)


def test_json_paths_reach_into_the_payload(catalog):
    """->> takes a JSON path and returns text; -> returns JSON. For event e1, what are the
    customer's email, the number of items, and the sku of the second item (paths count from 0)?"""
    (email, items, sku) = catalog.execute(
        "SELECT raw->>'$.payload.customer.email', json_array_length(raw->'$.payload.items'), "
        "raw->>'$.payload.items[1].sku' FROM (SELECT ? AS raw)",
        [E1],
    ).fetchone()
    assert email == _a("c7@ex.com")
    assert items == _a(2)
    assert sku == _a("B")


def test_unnest_makes_a_row_per_item(catalog):
    """from_json turns the items array into a list of JSON values, and unnest turns the list into
    rows. What comes back for e1 and e3? try_cast gives NULL where a cast fails."""
    rows = catalog.execute(
        "SELECT raw->>'$.event_id', item->>'sku', try_cast(item->>'qty' AS int) "
        "FROM (SELECT unnest([?, ?]) AS raw), "
        "unnest(from_json(raw->'$.payload.items', '[\"JSON\"]')) AS u(item) ORDER BY 1, 2",
        [E1, E3],
    ).fetchall()
    assert rows == _a([("e1", "A", 2), ("e1", "B", 1), ("e3", "C", None)])


def silver_sql(bronze):
    # >>> answer
    return f"""
        WITH events AS (
            SELECT raw, _loaded_at,
                   row_number() OVER (PARTITION BY raw->>'$.event_id' ORDER BY _loaded_at) AS copy
            FROM {bronze} WHERE json_valid(raw)
        ),
        lines AS (
            SELECT raw->>'$.event_id' AS event_id,
                   (raw->>'$.payload.order_id')::int AS order_id,
                   (raw->>'$.payload.customer.id')::int AS customer_id,
                   (raw->>'$.at')::timestamp AS ordered_at,
                   upper(raw->>'$.payload.currency') AS currency,
                   unnest(from_json(raw->'$.payload.items', '["JSON"]')) AS item,
                   _loaded_at
            FROM events WHERE copy = 1
        )
        SELECT event_id, order_id, customer_id, ordered_at, currency, item->>'sku' AS sku,
               try_cast(item->>'qty' AS int) AS qty,
               try_cast(item->>'price' AS decimal(9, 2)) AS price, _loaded_at
        FROM lines
        WHERE try_cast(item->>'qty' AS int) IS NOT NULL
          AND try_cast(item->>'price' AS decimal(9, 2)) IS NOT NULL
    """
    # <<<


def build_silver(catalog, p):
    """Full refresh of silver from all of bronze, in one commit."""
    with transaction(catalog):
        catalog.execute(f"DELETE FROM cat.c17.{p}_silver")
        catalog.execute(
            f"INSERT INTO cat.c17.{p}_silver {silver_sql(f'cat.c17.{p}_bronze')}"
        )


def silver_rows(catalog, p):
    return catalog.execute(
        f"SELECT event_id, sku, qty, price, currency FROM cat.c17.{p}_silver ORDER BY 1, 2"
    ).fetchall()


def test_build_silver(catalog):
    """Implement silver_sql above: a SELECT over the relation named by bronze. Keep rows where
    json_valid(raw). Number the copies of each event id with row_number() over _loaded_at and
    keep the first. Take event_id, payload.order_id and payload.customer.id as int, at as
    timestamp, upper(payload.currency), and unnest(from_json(payload.items, '["JSON"]')) as
    item. Return event_id, order_id, customer_id, ordered_at, currency, the item's sku, qty as
    int and price as decimal(9, 2) with try_cast, and _loaded_at, dropping any line whose qty
    or price does not cast. The email stays behind."""
    make_layers(catalog, "first")
    land(catalog, "first", 1, LOAD_1)
    build_silver(catalog, "first")
    assert silver_rows(catalog, "first") == [
        ("e1", "A", 2, Decimal("3.50"), "KES"),
        ("e1", "B", 1, Decimal("10.00"), "KES"),
        ("e2", "A", 1, Decimal("3.50"), "KES"),
    ]
    columns = [name for (name, *_) in catalog.execute("DESCRIBE cat.c17.first_silver").fetchall()]
    assert "email" not in " ".join(columns)


def unique(catalog, relation, columns):
    """Failing rows: each key that appears more than once, with its count."""
    return catalog.execute(
        f"SELECT {columns}, count(*) FROM {relation} GROUP BY ALL HAVING count(*) > 1 ORDER BY 1"
    ).fetchall()


def not_null(catalog, relation, column):
    return catalog.execute(f"SELECT * FROM {relation} WHERE {column} IS NULL").fetchall()


def accepted_values(catalog, relation, column, values):
    allowed = ", ".join(f"'{value}'" for value in values)
    return catalog.execute(
        f"SELECT DISTINCT {column} FROM {relation} WHERE {column} NOT IN ({allowed}) ORDER BY 1"
    ).fetchall()


def bronze_fields(p):
    """The bronze fields the tests look at, from rows that parse."""
    return (
        f"(SELECT raw->>'$.event_id' AS event_id, raw->>'$.payload.currency' AS currency "
        f"FROM cat.c17.{p}_bronze WHERE json_valid(raw))"
    )


def test_data_tests_return_failing_rows(catalog):
    """Run the same three tests on bronze and on silver. A test passes when it returns no rows.
    What does each return? Silver's key is one line per item: event_id and sku."""
    make_layers(catalog, "tested")
    land(catalog, "tested", 1, LOAD_1)
    build_silver(catalog, "tested")
    bronze, silver = bronze_fields("tested"), "cat.c17.tested_silver"
    assert unique(catalog, bronze, "event_id") == _a([("e2", 2)])
    assert accepted_values(catalog, bronze, "currency", ["KES", "UGX"]) == _a([("kes",)])
    assert unique(catalog, silver, "event_id, sku") == _a([])
    assert accepted_values(catalog, silver, "currency", ["KES", "UGX"]) == _a([])
    assert not_null(catalog, silver, "order_id") == []


def test_reconcile_counts_between_layers(catalog):
    """Count item lines in bronze, over distinct valid events, and lines in silver. The rest were
    rejected: which event's lines? Every line in is either out or rejected."""
    make_layers(catalog, "counted")
    land(catalog, "counted", 1, LOAD_1)
    build_silver(catalog, "counted")
    bronze_lines = catalog.execute(
        "SELECT DISTINCT raw->>'$.event_id' AS event_id, item->>'sku' AS sku "
        "FROM cat.c17.counted_bronze, "
        "unnest(from_json(raw->'$.payload.items', '[\"JSON\"]')) AS u(item) "
        "WHERE json_valid(raw) ORDER BY 1, 2"
    ).fetchall()
    silver_lines = catalog.execute(
        "SELECT event_id, sku FROM cat.c17.counted_silver ORDER BY 1, 2"
    ).fetchall()
    rejected = sorted(set(bronze_lines) - set(silver_lines))
    assert len(bronze_lines) == _a(4)
    assert len(silver_lines) == _a(3)
    assert rejected == _a([("e3", "C")])
    assert len(bronze_lines) == len(silver_lines) + len(rejected)


def gold_sql(silver):
    return (
        "SELECT ordered_at::date AS day, currency, count(DISTINCT order_id) AS orders, "
        f"sum(qty * price) AS revenue FROM {silver} GROUP BY ALL"
    )


def build_gold(catalog, p):
    with transaction(catalog):
        catalog.execute(f"DELETE FROM cat.c17.{p}_gold")
        catalog.execute(f"INSERT INTO cat.c17.{p}_gold {gold_sql(f'cat.c17.{p}_silver')}")


def gold_rows(catalog, p):
    return catalog.execute(f"SELECT * FROM cat.c17.{p}_gold ORDER BY day, currency").fetchall()


def test_gold_answers_the_question(catalog):
    """Gold is revenue per day and currency. After the first load, what does it hold?"""
    make_layers(catalog, "answers")
    land(catalog, "answers", 1, LOAD_1)
    build_silver(catalog, "answers")
    build_gold(catalog, "answers")
    assert gold_rows(catalog, "answers") == _a([(date(2026, 12, 1), "KES", 2, Decimal("20.50"))])


def test_a_rebuild_that_appends_is_not_idempotent(catalog):
    """This gold build runs INSERT INTO ... SELECT, and the pipeline runs twice. How many orders
    does gold report for 1 December, and how many rows does it have?"""
    make_layers(catalog, "twice")
    land(catalog, "twice", 1, LOAD_1)
    build_silver(catalog, "twice")
    for _ in range(2):
        catalog.execute(f"INSERT INTO cat.c17.twice_gold {gold_sql('cat.c17.twice_silver')}")
    (orders, rows) = catalog.execute(
        "SELECT sum(orders), count(*) FROM cat.c17.twice_gold WHERE day = DATE '2026-12-01'"
    ).fetchone()
    assert orders == _a(4)
    assert rows == _a(2)


def test_an_overwrite_is_one_commit(catalog):
    """CREATE OR REPLACE is refused on an Iceberg table. build_gold deletes and inserts in one
    transaction instead. Run it twice: how many gold rows, and how many snapshots did each run
    add?"""
    make_layers(catalog, "overwrite")
    land(catalog, "overwrite", 1, LOAD_1)
    build_silver(catalog, "overwrite")
    with pytest.raises(duckdb.NotImplementedException, match="CREATE OR REPLACE"):
        catalog.execute(
            "CREATE OR REPLACE TABLE cat.c17.overwrite_gold AS "
            f"{gold_sql('cat.c17.overwrite_silver')}"
        )
    build_gold(catalog, "overwrite")
    first = snapshot_count("overwrite_gold")
    build_gold(catalog, "overwrite")
    assert len(gold_rows(catalog, "overwrite")) == _a(1)
    assert snapshot_count("overwrite_gold") - first == _a(2)


def test_a_mart_is_files_for_one_team(catalog, lake):
    """The Kenyan sales team gets its gold as one Parquet file in the bucket, written twice by
    two runs. Another DuckDB, with no catalog attached, reads it. What rows does it see, and
    how many files are under mart/?"""
    make_layers(catalog, "mart")
    land(catalog, "mart", 1, LOAD_1)
    land(catalog, "mart", 2, LOAD_2)
    build_silver(catalog, "mart")
    build_gold(catalog, "mart")
    for _ in range(2):
        catalog.execute(
            "COPY (SELECT day, orders, revenue FROM cat.c17.mart_gold WHERE currency = 'KES' "
            f"ORDER BY day) TO '{lake}/mart/sales_ke.parquet'"
        )
    with duckdb_connection() as other:
        seen = other.execute(f"SELECT * FROM '{lake}/mart/sales_ke.parquet'").fetchall()
        (files,) = other.execute(f"SELECT count(*) FROM glob('{lake}/mart/*')").fetchone()
    assert seen == _a([(date(2026, 12, 1), 3, Decimal("34.50"))])
    assert files == _a(1)


def test_an_event_time_watermark_misses_late_rows(catalog):
    """After load 1, silver's newest ordered_at is the watermark. Load 2 lands. An incremental
    run keeps the new lines whose ordered_at is past the watermark. Which orders does it add?
    Order 5 happened at 08:00 on 1 December but arrived in load 2."""
    make_layers(catalog, "by_event")
    land(catalog, "by_event", 1, LOAD_1)
    build_silver(catalog, "by_event")
    (watermark,) = catalog.execute(
        "SELECT max(ordered_at) FROM cat.c17.by_event_silver"
    ).fetchone()
    land(catalog, "by_event", 2, LOAD_2)
    added = catalog.execute(
        "SELECT DISTINCT order_id "
        f"FROM ({silver_sql('(SELECT * FROM cat.c17.by_event_bronze WHERE _load = 2)')}) "
        "WHERE ordered_at > ? ORDER BY 1",
        [watermark],
    ).fetchall()
    assert watermark == _a(datetime(2026, 12, 1, 11, 0))
    assert added == _a([(4,)])


def refresh_incremental(catalog, p):
    # >>> answer
    with transaction(catalog):
        (watermark,) = catalog.execute(
            f"SELECT max(_loaded_at) FROM cat.c17.{p}_silver"
        ).fetchone()
        new = silver_sql(f"(SELECT * FROM cat.c17.{p}_bronze WHERE _loaded_at > '{watermark}')")
        catalog.execute(
            f"INSERT INTO cat.c17.{p}_silver SELECT * FROM ({new}) "
            f"WHERE event_id NOT IN (SELECT event_id FROM cat.c17.{p}_silver)"
        )
        days = f"SELECT ordered_at::date FROM cat.c17.{p}_silver WHERE _loaded_at > '{watermark}'"
        catalog.execute(f"DELETE FROM cat.c17.{p}_gold WHERE day IN ({days})")
        catalog.execute(
            f"INSERT INTO cat.c17.{p}_gold {gold_sql(f'cat.c17.{p}_silver')} "
            f"HAVING day IN ({days})"
        )
    # <<<


def full_refresh(catalog, p):
    build_silver(catalog, p)
    build_gold(catalog, p)


def test_an_incremental_refresh_matches_a_full_one(catalog):
    """Implement refresh_incremental above, in one transaction(catalog). The watermark is
    max(_loaded_at) in silver. Run silver_sql over the bronze rows loaded after it, and insert
    the lines whose event_id is not in silver yet: e2 came again. Then delete the gold rows for
    every day those new silver rows touch, and insert gold_sql's rows for those days again,
    with HAVING day IN (...)."""
    for p in ("inc", "full"):
        make_layers(catalog, p)
        land(catalog, p, 1, LOAD_1)
        full_refresh(catalog, p)
        land(catalog, p, 2, LOAD_2)
    refresh_incremental(catalog, "inc")
    full_refresh(catalog, "full")
    assert silver_rows(catalog, "inc") == silver_rows(catalog, "full")
    assert gold_rows(catalog, "inc") == gold_rows(catalog, "full")
    refresh_incremental(catalog, "inc")
    assert gold_rows(catalog, "inc") == gold_rows(catalog, "full")


def test_a_late_event_changes_an_old_day(catalog):
    """Gold after load 1, then after load 2 and an incremental refresh. What did 1 December's
    KES row say before and after? Which day did load 2 add?"""
    make_layers(catalog, "late")
    land(catalog, "late", 1, LOAD_1)
    full_refresh(catalog, "late")
    before = gold_rows(catalog, "late")
    land(catalog, "late", 2, LOAD_2)
    refresh_incremental(catalog, "late")
    after = gold_rows(catalog, "late")
    assert before[0][2:] == _a((2, Decimal("20.50")))
    assert after[0][2:] == _a((3, Decimal("34.50")))
    added = sorted(set(after) - set(before))[-1]
    assert added == _a((date(2026, 12, 2), "UGX", 1, Decimal("20.00")))
