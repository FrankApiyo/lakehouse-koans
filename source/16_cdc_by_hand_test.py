"""CDC by hand.

A CDC tool copies each table once (the snapshot), reads later changes from a
slot (the stream), applies them by key, and tells the slot how far it got.

The snapshot and the stream must meet at one LSN. Snapshot first, and rows
written before the slot exists are lost. Slot first, and rows written before
the snapshot come twice. CREATE_REPLICATION_SLOT with SNAPSHOT 'use', run in a
read-only REPEATABLE READ transaction, does both at once: the transaction sees
every row committed before the slot's consistent point, the stream the rest.

The stream comes in commit order. A transaction that began first can commit
last, with lower LSNs than changes you already applied, so mark progress with
the commit LSN. Apply a batch and record that LSN in one target commit, then
confirm the slot with pg_replication_slot_advance. Confirm first and a crash
loses the batch. Confirm last and a crash replays it, and the recorded LSN
makes the replay a no-op. Some Estuary materializations keep this record in a
flow_checkpoints_v1 table in the destination. One MERGE per batch is one
Iceberg commit, not one per row. A delete can stay as a tombstone row.

Here the stream is test_decoding text, easy to read and parse. pgoutput, the
plugin behind publications, sends binary messages instead. An Estuary derivation
changes each document in flight: drop PII, keep the declared columns, check
JSON-schema types. Its key must be unique, or rows collapse into one.

Read more:
https://www.postgresql.org/docs/current/protocol-replication.html#PROTOCOL-REPLICATION-CREATE-REPLICATION-SLOT
https://www.youtube.com/watch?v=_tgiCopf8aY&t=61s
https://www.youtube.com/watch?v=mtq63fDyqtA&t=1084s
https://www.youtube.com/watch?v=hzA55z52YdE&t=454s
"""

import re
from contextlib import contextmanager
from dataclasses import dataclass, replace
from itertools import groupby

import psycopg
import pyarrow as pa
import pytest

from conftest import __
from stack import CORE_DSN
from stack.fixtures import attach_catalog


def drop_c16_slots():
    """Slots are cluster-wide and pin WAL until dropped, so none may outlive the chapter."""
    with psycopg.connect(CORE_DSN, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(active_pid, 5000) FROM pg_replication_slots "
            "WHERE slot_name LIKE 'c16\\_%' AND active_pid IS NOT NULL"
        )
        conn.execute(
            "SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots "
            "WHERE slot_name LIKE 'c16\\_%' AND NOT active"
        )


@pytest.fixture(scope="module", autouse=True)
def no_slot_left_behind(_catalog):
    drop_c16_slots()
    with attach_catalog() as conn:
        conn.execute("CREATE TABLE cat.c16.checkpoints (target varchar, lsn bigint)")
    yield
    drop_c16_slots()


@contextmanager
def dropped_after(pg, slot):
    try:
        yield slot
    finally:
        pg.execute(
            "SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots "
            "WHERE slot_name = %s",
            [slot],
        )


@contextmanager
def slot(pg, name):
    """A test_decoding slot named c16_<name>, dropped when the block ends."""
    full = f"c16_{name}"
    pg.execute("SELECT pg_create_logical_replication_slot(%s, 'test_decoding')", [full])
    with dropped_after(pg, full):
        yield full


def make_source(pg, table, rows=((1, "Ada", "ada@ex.com", "KE"), (2, "Bo", "bo@ex.com", "UG"))):
    pg.execute(
        f"CREATE TABLE {table} (id int PRIMARY KEY, name text, email text, country text)"
    )
    for row in rows:
        pg.execute(f"INSERT INTO {table} VALUES (%s, %s, %s, %s)", row)


def make_target(catalog, table, columns="id int, name varchar, email varchar, country varchar"):
    catalog.execute(f"CREATE TABLE cat.c16.{table} ({columns})")


def lsn_int(text):
    high, low = text.split("/")
    return (int(high, 16) << 32) | int(low, 16)


def lsn_text(value):
    return f"{value >> 32:X}/{value & 0xFFFFFFFF:X}"


def raw(pg, slot_name, table):
    """test_decoding lines for c16.<table>, as text, without consuming them."""
    return [
        data
        for (data,) in pg.execute(
            "SELECT data FROM pg_logical_slot_peek_changes(%s, NULL, NULL)", [slot_name]
        ).fetchall()
        if data.startswith(f"table c16.{table}: ")
    ]


COLUMN = re.compile(r"(\w+)\[([^\]]+)\]:('(?:[^']|'')*'|\S+)")


def columns(text):
    # >>> answer
    return {
        name: None if value == "null"
        else value[1:-1].replace("''", "'") if value.startswith("'")
        else int(value) if kind in ("integer", "bigint", "smallint")
        else value == "true" if kind == "boolean"
        else value
        for name, kind, value in COLUMN.findall(text)
    }
    # <<<


def test_test_decoding_writes_text(pg):
    """test_decoding turns each change into one line of text. Insert a row, update it, delete
    it. Which operation words appear, in order? Which columns does the DELETE line carry?"""
    make_source(pg, "lines", rows=())
    with slot(pg, "lines") as name:
        pg.execute("INSERT INTO lines VALUES (1, 'Ada', 'ada@ex.com', 'KE')")
        pg.execute("UPDATE lines SET country = 'TZ' WHERE id = 1")
        pg.execute("DELETE FROM lines WHERE id = 1")
        lines = raw(pg, name, "lines")
    assert [line.split(": ")[1] for line in lines] == _a(["INSERT", "UPDATE", "DELETE"])
    assert lines[2] == _a("table c16.lines: DELETE: id[integer]:1")


def test_read_the_columns(pg):
    """Implement columns above. It turns the text after "INSERT: " into a dict. COLUMN.findall
    gives (name, type, value) for each column. For each: the value null is None; a value in
    single quotes is the text inside them, with '' turned back into '; integer, bigint and
    smallint become int; boolean becomes True when the value is true; anything else stays text."""
    make_source(pg, "parsed", rows=())
    pg.execute("ALTER TABLE parsed ADD COLUMN vip boolean")
    with slot(pg, "parsed") as name:
        pg.execute("INSERT INTO parsed VALUES (7, 'O''Neil', NULL, 'KE', true)")
        (line,) = raw(pg, name, "parsed")
    assert columns(line.split("INSERT: ", 1)[1]) == {
        "id": 7, "name": "O'Neil", "email": None, "country": "KE", "vip": True
    }


@dataclass(frozen=True)
class Change:
    commit_lsn: int
    lsn: int
    op: str  # "I", "U" or "D"
    row: dict


LINE = re.compile(r"table [^:]+: (INSERT|UPDATE|DELETE): (.*)")


def parse_line(data):
    """(op, row) pairs. An update that changes the key arrives as old-key and new-tuple."""
    op, rest = LINE.fullmatch(data).groups()
    if rest.startswith("old-key: "):
        old, new = rest.removeprefix("old-key: ").split(" new-tuple: ")
        return [("D", columns(old)), ("U", columns(new))]
    return [(op[0], columns(rest))]


def changes(pg, slot_name, table):
    """Every change to c16.<table> still in the slot, in stream order, each with its LSN and the
    LSN of the COMMIT that ends its transaction. Peeking consumes nothing."""
    lines = pg.execute(
        "SELECT lsn::text, xid::text, data FROM pg_logical_slot_peek_changes(%s, NULL, NULL)",
        [slot_name],
    ).fetchall()
    commits = {xid: lsn_int(lsn) for lsn, xid, data in lines if data.startswith("COMMIT")}
    return [
        Change(commits[xid], lsn_int(lsn), op, row)
        for lsn, xid, data in lines
        if data.startswith(f"table c16.{table}: ")
        for op, row in parse_line(data)
    ]


def ids(rows):
    return sorted(row[0] for row in rows)


def test_a_snapshot_then_a_slot_loses_rows(pg):
    """The naive order: copy the table, then make the slot. Row 3 is written in between, row 4
    after. Which ids does the stream hold, and which id is in neither the copy nor the stream?"""
    make_source(pg, "late")
    snapshot = pg.execute("SELECT * FROM late").fetchall()
    pg.execute("INSERT INTO late VALUES (3, 'Cy', 'cy@ex.com', 'KE')")
    with slot(pg, "late") as name:
        pg.execute("INSERT INTO late VALUES (4, 'Di', 'di@ex.com', 'TZ')")
        streamed = [change.row["id"] for change in changes(pg, name, "late")]
    lost = {1, 2, 3, 4} - set(ids(snapshot)) - set(streamed)
    assert streamed == _a([4])
    assert lost == _a({3})


def test_a_slot_then_a_snapshot_repeats_rows(pg):
    """The other naive order: make the slot, then copy the table. Row 3 is written in between.
    An append-only target takes the copy, then the stream. How many times does it hold row 3?"""
    make_source(pg, "twice")
    with slot(pg, "twice") as name:
        pg.execute("INSERT INTO twice VALUES (3, 'Cy', 'cy@ex.com', 'KE')")
        snapshot = pg.execute("SELECT * FROM twice").fetchall()
        streamed = [change.row["id"] for change in changes(pg, name, "twice")]
    appended = [*ids(snapshot), *streamed]
    assert appended.count(3) == _a(2)


def start_capture(name, table):
    # >>> answer
    with psycopg.connect(CORE_DSN, autocommit=True, replication="database") as conn:
        conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        (_, point, _, _) = conn.execute(
            f"CREATE_REPLICATION_SLOT {name} LOGICAL test_decoding (SNAPSHOT 'use')"
        ).fetchone()
        rows = conn.execute(f"SELECT * FROM c16.{table} ORDER BY id").fetchall()
        conn.execute("COMMIT")
    return rows, lsn_int(point)
    # <<<


def test_one_transaction_makes_the_slot_and_the_snapshot(pg):
    """Implement start_capture above. Connect with psycopg.connect(CORE_DSN, autocommit=True,
    replication="database"). Run BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY, then
    CREATE_REPLICATION_SLOT <name> LOGICAL test_decoding (SNAPSHOT 'use'); its second column is
    the consistent point. In the same transaction read SELECT * FROM c16.<table> ORDER BY id,
    then COMMIT. Return (rows, lsn_int(consistent point))."""
    make_source(pg, "joined")
    with dropped_after(pg, "c16_joined"):
        snapshot, point = start_capture("c16_joined", "joined")
        pg.execute("INSERT INTO joined VALUES (3, 'Cy', 'cy@ex.com', 'KE')")
        stream = changes(pg, "c16_joined", "joined")
    assert ids(snapshot) == [1, 2]
    assert [change.row["id"] for change in stream] == [3]
    assert all(change.lsn >= point for change in stream)


def test_the_stream_comes_in_commit_order(pg):
    """first begins and inserts row 1. second begins later, inserts row 2 and commits. A consumer
    reads the slot and remembers the highest LSN it saw. Then first commits. In which order
    does the stream hold the rows? If the consumer skips changes at or below the LSN it
    remembered, how many of the new changes does it keep, using change LSNs and commit LSNs?"""
    make_source(pg, "commits", rows=())
    with slot(pg, "commits") as name:
        with psycopg.connect(CORE_DSN) as first, psycopg.connect(CORE_DSN) as second:
            first.execute("INSERT INTO c16.commits VALUES (1, 'Ada', 'ada@ex.com', 'KE')")
            second.execute("INSERT INTO c16.commits VALUES (2, 'Bo', 'bo@ex.com', 'UG')")
            second.commit()
            seen = changes(pg, name, "commits")
            first.commit()
        stream = changes(pg, name, "commits")
    seen_lsn = max(change.lsn for change in seen)
    seen_commit = max(change.commit_lsn for change in seen)
    new_by_lsn = [change for change in stream if change.lsn > seen_lsn]
    new_by_commit = [change for change in stream if change.commit_lsn > seen_commit]
    assert [change.row["id"] for change in stream] == _a([2, 1])
    assert len(new_by_lsn) == _a(0)
    assert len(new_by_commit) == _a(1)


def latest_per_key(batch, key="id"):
    """The last change per key, so a batch writes each row once."""
    return list({change.row[key]: change for change in batch}.values())


def target_columns(catalog, target):
    return [name for (name, *_) in catalog.execute(f"DESCRIBE cat.c16.{target}").fetchall()]


def merge(catalog, target, batch, key="id", soft=False):
    """One MERGE that applies a batch: delete, update or insert each key. With soft=True a
    delete sets _deleted instead, and leaves the row as a tombstone."""
    names = [name for name in target_columns(catalog, target) if name != "_deleted"]
    rows = [
        {**dict.fromkeys(names), **change.row, "_op": change.op}
        for change in latest_per_key(batch, key)
    ]
    catalog.register("batch", pa.Table.from_pylist(rows))
    updates = ", ".join(f"{name} = batch.{name}" for name in names if name != key)
    flag = ", _deleted = false" if soft else ""
    on_delete = "UPDATE SET _deleted = true" if soft else "DELETE"
    catalog.execute(
        f"MERGE INTO cat.c16.{target} AS t USING batch ON t.{key} = batch.{key} "
        f"WHEN MATCHED AND batch._op = 'D' THEN {on_delete} "
        f"WHEN MATCHED THEN UPDATE SET {updates}{flag} "
        f"WHEN NOT MATCHED AND batch._op <> 'D' THEN INSERT ({', '.join(names)}"
        f"{', _deleted' if soft else ''}) VALUES ({', '.join(f'batch.{n}' for n in names)}"
        f"{', false' if soft else ''})"
    )
    catalog.unregister("batch")


@contextmanager
def transaction(catalog):
    catalog.execute("BEGIN")
    try:
        yield
    except BaseException:
        catalog.execute("ROLLBACK")
        raise
    catalog.execute("COMMIT")


def last_applied(catalog, target):
    (lsn,) = catalog.execute(
        "SELECT coalesce(max(lsn), 0) FROM cat.c16.checkpoints WHERE target = ?", [target]
    ).fetchone()
    return lsn


def record(catalog, target, lsn):
    catalog.execute("INSERT INTO cat.c16.checkpoints VALUES (?, ?)", [target, lsn])


def apply_batch(catalog, target, batch, **merge_options):
    # >>> answer
    with transaction(catalog):
        done = last_applied(catalog, target)
        fresh = [change for change in batch if change.commit_lsn > done]
        if fresh:
            merge(catalog, target, fresh, **merge_options)
            record(catalog, target, max(change.commit_lsn for change in fresh))
    # <<<


def rows_of(catalog, target, order="id"):
    return catalog.execute(f"SELECT * FROM cat.c16.{target} ORDER BY {order}").fetchall()


def snapshot_changes(rows, point):
    """The snapshot as insert changes, at the consistent point."""
    names = ("id", "name", "email", "country")
    return [Change(point, point, "I", dict(zip(names, row))) for row in rows]


def test_apply_a_batch_in_one_commit(pg, catalog):
    """Implement apply_batch above. In one transaction(catalog): read last_applied for the target;
    keep the changes whose commit_lsn is greater; if any are left, merge them into the target
    and record the highest commit_lsn among them. The data and the checkpoint commit together."""
    make_source(pg, "people")
    make_target(catalog, "people")
    with dropped_after(pg, "c16_people"):
        snapshot, point = start_capture("c16_people", "people")
        pg.execute("INSERT INTO people VALUES (3, 'Cy', 'cy@ex.com', 'KE')")
        pg.execute("UPDATE people SET country = 'RW' WHERE id = 1")
        pg.execute("DELETE FROM people WHERE id = 2")
        apply_batch(catalog, "people", snapshot_changes(snapshot, point))
        apply_batch(catalog, "people", changes(pg, "c16_people", "people"))
    source = pg.execute("SELECT * FROM people ORDER BY id").fetchall()
    assert rows_of(catalog, "people") == source
    assert last_applied(catalog, "people") > point


def test_a_replayed_batch_must_not_rewind(pg, catalog):
    """Row 1 is inserted, then renamed, in two transactions: two batches. A consumer that only
    merges applies both, then the first again, as after a crash. What is row 1's name? Then
    apply_batch does the same three steps on another target. What is the name now, and how
    many checkpoint rows did it write?"""
    make_source(pg, "replay", rows=())
    for target in ("replay_merge", "replay_apply"):
        make_target(catalog, target)
    with slot(pg, "replay") as name:
        pg.execute("INSERT INTO replay VALUES (1, 'Ada', 'ada@ex.com', 'KE')")
        pg.execute("UPDATE replay SET name = 'Ada L.' WHERE id = 1")
        first, second = (
            list(batch)
            for _, batch in groupby(changes(pg, name, "replay"), key=lambda c: c.commit_lsn)
        )
    for batch in (first, second, first):
        merge(catalog, "replay_merge", batch)
        apply_batch(catalog, "replay_apply", batch)
    (checkpoints,) = catalog.execute(
        "SELECT count(*) FROM cat.c16.checkpoints WHERE target = 'replay_apply'"
    ).fetchone()
    assert rows_of(catalog, "replay_merge")[0][1] == _a("Ada")
    assert rows_of(catalog, "replay_apply")[0][1] == _a("Ada L.")
    assert checkpoints == _a(2)


class Crash(Exception):
    pass


def confirm(pg, slot_name, batch):
    """Tell the slot the batch is safe: it will not send these transactions again."""
    if batch:
        pg.execute(
            "SELECT pg_replication_slot_advance(%s, %s::pg_lsn)",
            [slot_name, lsn_text(max(change.commit_lsn for change in batch))],
        )


def consume(pg, catalog, slot_name, table, target, crash=None):
    """Read a batch, apply it with its checkpoint, then confirm the slot."""
    batch = changes(pg, slot_name, table)
    apply_batch(catalog, target, batch)
    if crash == "before confirm":
        raise Crash
    confirm(pg, slot_name, batch)


def consume_confirm_first(pg, catalog, slot_name, table, target, crash=None):
    batch = changes(pg, slot_name, table)
    confirm(pg, slot_name, batch)
    if crash == "before apply":
        raise Crash
    apply_batch(catalog, target, batch)


def test_confirm_first_and_a_crash_loses_the_batch(pg, catalog):
    """This consumer confirms the slot, then crashes before it applies. It restarts and reads the
    slot again. How many changes does it get, and how many rows reach the target?"""
    make_source(pg, "early", rows=())
    make_target(catalog, "early")
    with slot(pg, "early") as name:
        pg.execute("INSERT INTO early VALUES (1, 'Ada', 'ada@ex.com', 'KE')")
        with pytest.raises(Crash):
            consume_confirm_first(pg, catalog, name, "early", "early", crash="before apply")
        after_restart = changes(pg, name, "early")
        consume_confirm_first(pg, catalog, name, "early", "early")
    assert len(after_restart) == _a(0)
    assert len(rows_of(catalog, "early")) == _a(0)


def test_a_crash_before_confirm_replays_safely(pg, catalog):
    """This consumer applies and records, then crashes before it confirms. It restarts. How many
    changes does the slot send again, how many rows does the target hold, and how many
    checkpoint rows did the replay add to the first one?"""
    make_source(pg, "late_confirm", rows=())
    make_target(catalog, "late_confirm")
    with slot(pg, "late_confirm") as name:
        pg.execute("INSERT INTO late_confirm VALUES (1, 'Ada', 'ada@ex.com', 'KE')")
        with pytest.raises(Crash):
            consume(pg, catalog, name, "late_confirm", "late_confirm", crash="before confirm")
        resent = changes(pg, name, "late_confirm")
        consume(pg, catalog, name, "late_confirm", "late_confirm")
        after_confirm = changes(pg, name, "late_confirm")
    (checkpoints,) = catalog.execute(
        "SELECT count(*) FROM cat.c16.checkpoints WHERE target = 'late_confirm'"
    ).fetchone()
    assert len(resent) == _a(1)
    assert len(rows_of(catalog, "late_confirm")) == _a(1)
    assert checkpoints == _a(1)
    assert after_confirm == []


def table_files(target):
    """(snapshots, data files) of a target, read on a fresh connection."""
    with attach_catalog() as fresh:
        (snapshots,) = fresh.execute(
            f"SELECT count(*) FROM iceberg_snapshots(cat.c16.{target})"
        ).fetchone()
        (data_files,) = fresh.execute(
            f"SELECT count(*) FROM iceberg_files(cat.c16.{target}) WHERE content = 0"
        ).fetchone()
    return snapshots, data_files


def test_a_batch_is_one_commit(pg, catalog):
    """Six one-row transactions. One target gets a batch per transaction, the other one batch
    for all six. How many snapshots and data files does each have? Chapter 13 called the first
    the small-files problem."""
    make_source(pg, "drip", rows=())
    for target in ("drip_each", "drip_batch"):
        make_target(catalog, target)
    with slot(pg, "drip") as name:
        for i in range(6):
            pg.execute("INSERT INTO drip VALUES (%s, 'x', 'x@ex.com', 'KE')", [i])
        stream = changes(pg, name, "drip")
    for _, batch in groupby(stream, key=lambda change: change.commit_lsn):
        apply_batch(catalog, "drip_each", list(batch))
    apply_batch(catalog, "drip_batch", stream)
    assert table_files("drip_each") == _a((6, 6))
    assert table_files("drip_batch") == _a((1, 1))


def test_a_tombstone_keeps_the_delete(pg, catalog):
    """Insert two rows, delete one. A hard target deletes the row. A soft target has a _deleted
    column and keeps the row as a tombstone. How many rows does each hold, and which rows
    does the soft target show as deleted? The DELETE line carried only the key: what is the
    tombstone's name?"""
    make_source(pg, "gone", rows=())
    make_target(catalog, "gone_hard")
    make_target(
        catalog, "gone_soft", "id int, name varchar, email varchar, country varchar, _deleted bool"
    )
    with slot(pg, "gone") as name:
        pg.execute("INSERT INTO gone VALUES (1, 'Ada', 'ada@ex.com', 'KE')")
        pg.execute("INSERT INTO gone VALUES (2, 'Bo', 'bo@ex.com', 'UG')")
        apply_batch(catalog, "gone_hard", changes(pg, name, "gone"))
        apply_batch(catalog, "gone_soft", changes(pg, name, "gone"), soft=True)
        pg.execute("DELETE FROM gone WHERE id = 2")
        tail = [change for change in changes(pg, name, "gone") if change.op == "D"]
    apply_batch(catalog, "gone_hard", tail)
    apply_batch(catalog, "gone_soft", tail, soft=True)
    deleted = catalog.execute(
        "SELECT id, name FROM cat.c16.gone_soft WHERE _deleted ORDER BY id"
    ).fetchall()
    assert len(rows_of(catalog, "gone_hard")) == _a(1)
    assert len(rows_of(catalog, "gone_soft")) == _a(2)
    assert deleted == _a([(2, "Bo")])


def test_a_key_that_is_not_unique_collapses_rows(pg, catalog):
    """Three customers in two countries. One target is keyed by id, another by country. How many
    rows does each hold, and whose row survives for KE?"""
    make_source(pg, "keys", rows=())
    for target in ("by_id", "by_country"):
        make_target(catalog, target)
    with slot(pg, "keys") as name:
        pg.execute(
            "INSERT INTO keys VALUES (1, 'Ada', 'ada@ex.com', 'KE'), (2, 'Bo', 'bo@ex.com', 'UG'), "
            "(3, 'Cy', 'cy@ex.com', 'KE')"
        )
        stream = changes(pg, name, "keys")
    apply_batch(catalog, "by_id", stream)
    apply_batch(catalog, "by_country", stream, key="country")
    (survivor,) = catalog.execute(
        "SELECT name FROM cat.c16.by_country WHERE country = 'KE'"
    ).fetchone()
    assert len(rows_of(catalog, "by_id")) == _a(3)
    assert len(rows_of(catalog, "by_country")) == _a(2)
    assert survivor == _a("Cy")


class ContractError(ValueError):
    pass


JSON_TYPES = {"integer": int, "string": str, "boolean": bool}

CONTRACT = {"key": "id", "properties": {"id": "integer", "country": "string"}}


def derive(row, contract):
    # >>> answer
    for column, kind in contract["properties"].items():
        if kind not in JSON_TYPES:
            raise ContractError(f"{column}: {kind} is not a JSON schema type")
        value = row.get(column)
        if value is None and column == contract["key"]:
            raise ContractError(f"{column}: the key is missing")
        if value is not None and type(value) is not JSON_TYPES[kind]:
            raise ContractError(f"{column}: expected {kind}, got {value!r}")
    return {column: row.get(column) for column in contract["properties"]}
    # <<<


def test_a_derivation_drops_pii_in_flight(pg, catalog):
    """Implement derive above, a stateless derivation. For each declared column in
    contract["properties"]: raise ContractError if its type is not a key of JSON_TYPES; raise
    ContractError if it is the key and the row has no value for it; raise ContractError if
    the value is not None and type(value) is not the JSON type. Return a new dict of only the
    declared columns, so name and email never leave."""
    make_source(pg, "customers", rows=())
    make_target(catalog, "customers_clean", "id int, country varchar")
    with slot(pg, "customers") as name:
        pg.execute(
            "INSERT INTO customers VALUES (1, 'Ada', 'ada@ex.com', 'KE'), "
            "(2, 'Bo', 'bo@ex.com', NULL)"
        )
        pg.execute("DELETE FROM customers WHERE id = 1")
        stream = changes(pg, name, "customers")
    clean = [replace(change, row=derive(change.row, CONTRACT)) for change in stream]
    apply_batch(catalog, "customers_clean", clean)
    assert rows_of(catalog, "customers_clean") == [(2, None)]
    with pytest.raises(ContractError, match="bigint"):
        derive({"id": 1}, {"key": "id", "properties": {"id": "bigint"}})
    with pytest.raises(ContractError, match="country"):
        derive({"id": 1, "country": 254}, CONTRACT)
    with pytest.raises(ContractError, match="key"):
        derive({"country": "KE"}, CONTRACT)
