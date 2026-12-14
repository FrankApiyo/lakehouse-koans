"""The WAL and logical decoding.

Postgres writes every change to the write-ahead log (WAL) before it changes a
page. The WAL is one long stream of bytes, cut into 16 MB segment files. A
position in it is an LSN, written like 0/1A2B3C4: a byte offset in hex.
pg_current_wal_lsn() is where Postgres writes now. pg_wal_lsn_diff(a, b) is the
number of bytes from b to a.

With wal_level=logical the WAL holds enough to rebuild row changes. Logical
decoding reads it back through an output plugin: test_decoding prints text,
pgoutput sends the binary messages built-in replication uses. A replication
slot is a bookmark. It remembers how far its reader has confirmed, and
Postgres keeps all WAL from its restart_lsn on. pg_logical_slot_peek_changes
reads without moving the bookmark; pg_logical_slot_get_changes moves it.

Changes arrive one transaction at a time, BEGIN to COMMIT, in commit order. A
rolled-back transaction never appears. REPLICA IDENTITY sets what an UPDATE
or DELETE carries of the old row: the key by DEFAULT, every column with FULL,
nothing if there is no key. A publication names the tables pgoutput sends.

A slot nobody reads keeps its WAL forever: max_slot_wal_keep_size is -1 by
default, no limit, and the disk fills. CDC tools such as Debezium and Estuary
read slots like these. Slot names are cluster-wide, so every slot and
publication here starts with c15_, and the chapter drops them all.

Read more:
https://www.postgresql.org/docs/18/logicaldecoding-example.html
https://www.postgresql.org/docs/18/logicaldecoding-explanation.html#LOGICALDECODING-REPLICATION-SLOTS
https://www.postgresql.org/docs/18/test-decoding.html
https://www.postgresql.org/docs/18/runtime-config-replication.html#GUC-MAX-SLOT-WAL-KEEP-SIZE
"""

import psycopg
import pytest

from conftest import __
from stack import CORE_DSN

TEXT = ("include-xids", "0", "skip-empty-xacts", "1")


def drop_everything_c15():
    """Drop every c15_ slot and publication. A forgotten slot would keep WAL on your disk."""
    with psycopg.connect(CORE_DSN, autocommit=True) as conn:
        for (slot,) in conn.execute(
            "SELECT slot_name FROM pg_replication_slots "
            "WHERE slot_name LIKE 'c15\\_%' AND NOT active"
        ).fetchall():
            conn.execute("SELECT pg_drop_replication_slot(%s)", [slot])
        for (publication,) in conn.execute(
            "SELECT pubname FROM pg_publication WHERE pubname LIKE 'c15\\_%'"
        ).fetchall():
            conn.execute(f"DROP PUBLICATION {publication}")


@pytest.fixture(scope="module", autouse=True)
def no_slot_left_behind(_core):
    drop_everything_c15()
    yield
    drop_everything_c15()


@pytest.fixture(autouse=True)
def no_slot_outlives_its_koan(no_slot_left_behind):
    yield
    drop_everything_c15()


@pytest.fixture
def pg(pg):
    """Creating a slot waits for running transactions; fail rather than hang."""
    pg.execute("SET statement_timeout = '30s'")
    return pg


def slot(pg, name, plugin="test_decoding"):
    pg.execute("SELECT pg_create_logical_replication_slot(%s, %s)", [name, plugin])
    return name


def stream(pg, name, read="peek"):
    """The text lines of every transaction that touched schema c15, in order. Other chapters'
    writes to this database are in the WAL too, and are left out."""
    rows = pg.execute(
        f"SELECT xid, data FROM pg_logical_slot_{read}_changes(%s, NULL, NULL, %s, %s, %s, %s)",
        [name, *TEXT],
    ).fetchall()
    ours = {xid for xid, data in rows if data.startswith("table c15.")}
    return [data for xid, data in rows if xid in ours]


def test_wal_level_is_logical(pg):
    """compose.yaml sets wal_level when Postgres starts. What does SHOW wal_level say?"""
    (level,) = pg.execute("SHOW wal_level").fetchone()
    assert level == _a("logical")


def test_an_lsn_is_a_byte_position(pg):
    """An insert moves pg_current_wal_lsn() forward. How many bytes lie between LSN 0/2000000
    and LSN 0/1000000? Is that one WAL segment?"""
    (before,) = pg.execute("SELECT pg_current_wal_lsn()").fetchone()
    pg.execute("CREATE TABLE ticks (id int)")
    pg.execute("INSERT INTO ticks VALUES (1)")
    (moved,) = pg.execute("SELECT pg_current_wal_lsn() > %s::pg_lsn", [before]).fetchone()
    (between,) = pg.execute("SELECT pg_wal_lsn_diff('0/2000000', '0/1000000')").fetchone()
    (segment,) = pg.execute(
        "SELECT setting::bigint FROM pg_settings WHERE name = 'wal_segment_size'"
    ).fetchone()
    assert moved is True
    assert between == _a(16777216)
    assert (between == segment) is _a(True)


def create_slot(pg, name):
    # >>> answer
    (lsn,) = pg.execute(
        "SELECT lsn FROM pg_create_logical_replication_slot(%s, 'test_decoding')", [name]
    ).fetchone()
    return str(lsn)
    # <<<


def test_a_slot_is_a_bookmark(pg):
    """Implement create_slot above. Run SELECT lsn FROM pg_create_logical_replication_slot(name,
    'test_decoding') and return the LSN as a str. Then read the slot's row in
    pg_replication_slots: what plugin, slot_type and database? Is anyone reading it?"""
    lsn = create_slot(pg, "c15_bookmark")
    (plugin, kind, database, active, confirmed) = pg.execute(
        "SELECT plugin, slot_type, database, active, confirmed_flush_lsn::text "
        "FROM pg_replication_slots WHERE slot_name = 'c15_bookmark'"
    ).fetchone()
    assert confirmed == lsn
    assert (plugin, kind, database) == _a(("test_decoding", "logical", "postgres"))
    assert active is _a(False)


def test_the_stream_shows_each_change(pg):
    """Insert two rows in one statement. What lines does test_decoding print for it?"""
    pg.execute("CREATE TABLE cities (id int PRIMARY KEY, name text)")
    slot(pg, "c15_insert")
    pg.execute("INSERT INTO cities VALUES (1, 'Kisumu'), (2, 'Nairobi')")
    assert stream(pg, "c15_insert") == _a(["BEGIN", "table c15.cities: INSERT: id[integer]:1 name[text]:'Kisumu'", "table c15.cities: INSERT: id[integer]:2 name[text]:'Nairobi'", "COMMIT"])


def test_peek_does_not_move_the_bookmark(pg):
    """One insert. Peek, peek, get, get. How many lines does each read return?"""
    pg.execute("CREATE TABLE pings (id int PRIMARY KEY, name text)")
    slot(pg, "c15_peek")
    pg.execute("INSERT INTO pings VALUES (1, 'Kisumu')")
    reads = [len(stream(pg, "c15_peek", read)) for read in ("peek", "peek", "get", "get")]
    assert reads == _a([3, 3, 3, 0])


def test_default_identity_sends_the_key(pg):
    """REPLICA IDENTITY DEFAULT. Rename a town, change a key, delete a row. What does each
    change line say?"""
    pg.execute("CREATE TABLE towns (id int PRIMARY KEY, name text)")
    pg.execute("INSERT INTO towns VALUES (1, 'Kisumu'), (2, 'Nairobi')")
    slot(pg, "c15_default")
    pg.execute("UPDATE towns SET name = 'Mombasa' WHERE id = 2")
    pg.execute("UPDATE towns SET id = 3 WHERE id = 1")
    pg.execute("DELETE FROM towns WHERE id = 3")
    changes = [line for line in stream(pg, "c15_default") if line.startswith("table")]
    assert changes[0] == _a("table c15.towns: UPDATE: id[integer]:2 name[text]:'Mombasa'")
    assert changes[1] == _a("table c15.towns: UPDATE: old-key: id[integer]:1 new-tuple: id[integer]:3 name[text]:'Kisumu'")
    assert changes[2] == _a("table c15.towns: DELETE: id[integer]:3")


def test_full_identity_sends_the_old_row(pg):
    """A table with REPLICA IDENTITY FULL. Rename a port, then delete it. What does each
    change line say now?"""
    pg.execute("CREATE TABLE ports (id int PRIMARY KEY, name text)")
    pg.execute("ALTER TABLE ports REPLICA IDENTITY FULL")
    pg.execute("INSERT INTO ports VALUES (2, 'Nairobi')")
    slot(pg, "c15_full")
    pg.execute("UPDATE ports SET name = 'Lamu' WHERE id = 2")
    pg.execute("DELETE FROM ports WHERE id = 2")
    changes = [line for line in stream(pg, "c15_full") if line.startswith("table")]
    assert changes[0] == _a("table c15.ports: UPDATE: old-key: id[integer]:2 name[text]:'Nairobi' new-tuple: id[integer]:2 name[text]:'Lamu'")
    assert changes[1] == _a("table c15.ports: DELETE: id[integer]:2 name[text]:'Lamu'")


def test_no_key_no_old_row(pg):
    """A table with no primary key and REPLICA IDENTITY DEFAULT. Delete its one row. What does
    the DELETE line carry? A consumer cannot tell which row went."""
    pg.execute("CREATE TABLE notes (id int, body text)")
    pg.execute("INSERT INTO notes VALUES (1, 'a')")
    slot(pg, "c15_nokey")
    pg.execute("DELETE FROM notes")
    assert stream(pg, "c15_nokey")[1] == _a("table c15.notes: DELETE: (no-tuple-data)")


def test_transactions_arrive_whole_in_commit_order(pg):
    """Transaction A inserts first but commits last. Transaction B inserts and commits in
    between. List the names in the order the stream shows them."""
    pg.execute("CREATE TABLE queue (id int PRIMARY KEY, name text)")
    slot(pg, "c15_order")
    with psycopg.connect(CORE_DSN) as first:
        first.execute("INSERT INTO c15.queue VALUES (1, 'A begun first')")
        pg.execute("INSERT INTO queue VALUES (2, 'B begun second')")
        first.commit()
    lines = stream(pg, "c15_order")
    names = [line.split("name[text]:")[1].strip("'") for line in lines if "INSERT" in line]
    assert lines.count("BEGIN") == 2
    assert names == _a(["B begun second", "A begun first"])


def test_a_rollback_never_appears(pg):
    """One transaction rolls back, one commits. How many transactions does the stream show, and
    which ids?"""
    pg.execute("CREATE TABLE ledger (id int PRIMARY KEY, name text)")
    slot(pg, "c15_rollback")
    with pg.transaction(force_rollback=True):
        pg.execute("INSERT INTO ledger VALUES (1, 'never')")
    pg.execute("INSERT INTO ledger VALUES (2, 'kept')")
    lines = stream(pg, "c15_rollback")
    ids = [line.split("id[integer]:")[1].split()[0] for line in lines if "INSERT" in line]
    assert lines.count("COMMIT") == _a(1)
    assert ids == _a(["2"])


def test_a_publication_picks_tables(pg):
    """Publish shipped, not private. Insert into both. Read the pgoutput slot with
    pg_logical_slot_peek_binary_changes. Each message starts with a type byte. Which letters, in
    order? Does 'Kisumu' appear, and does 'secret'?"""
    pg.execute("CREATE TABLE shipped (id int PRIMARY KEY, city text)")
    pg.execute("CREATE TABLE private (id int PRIMARY KEY, note text)")
    pg.execute("CREATE PUBLICATION c15_pub FOR TABLE shipped")
    slot(pg, "c15_out", "pgoutput")
    pg.execute("INSERT INTO shipped VALUES (1, 'Kisumu')")
    pg.execute("INSERT INTO private VALUES (1, 'secret')")
    messages = [
        bytes(data)
        for (data,) in pg.execute(
            "SELECT data FROM pg_logical_slot_peek_binary_changes('c15_out', NULL, NULL, "
            "'proto_version', '4', 'publication_names', 'c15_pub')"
        ).fetchall()
    ]
    assert [chr(message[0]) for message in messages] == _a(["B", "R", "I", "C"])
    assert any(b"Kisumu" in message for message in messages) is _a(True)
    assert any(b"secret" in message for message in messages) is _a(False)


def test_published_updates_need_an_identity(pg):
    """A table with no key is published for updates. An UPDATE is refused: what does Postgres
    say it lacks? With REPLICA IDENTITY FULL the same UPDATE works: how many rows change?"""
    pg.execute("CREATE TABLE memos (id int, body text)")
    pg.execute("INSERT INTO memos VALUES (1, 'a')")
    pg.execute("CREATE PUBLICATION c15_notes FOR TABLE memos")
    with pytest.raises(psycopg.Error) as refused:
        pg.execute("UPDATE memos SET body = 'b'")
    pg.execute("ALTER TABLE memos REPLICA IDENTITY FULL")
    changed = pg.execute("UPDATE memos SET body = 'b'").rowcount
    assert _a("does not have a replica identity") in str(refused.value)
    assert changed == _a(1)


def retained_bytes(pg, name):
    # >>> answer
    (retained,) = pg.execute(
        "SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn) FROM pg_replication_slots "
        "WHERE slot_name = %s",
        [name],
    ).fetchone()
    return int(retained)
    # <<<


def test_a_forgotten_slot_pins_wal(pg):
    """Implement retained_bytes above. Return pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)
    for the slot's row in pg_replication_slots, as an int: the WAL Postgres must keep for it.
    Then write about 2 MB that nobody reads. What is max_slot_wal_keep_size, and what is the
    slot's safe_wal_size?"""
    slot(pg, "c15_forgotten")
    before = retained_bytes(pg, "c15_forgotten")
    pg.execute("CREATE TABLE filler (id int, pad text)")
    pg.execute("INSERT INTO filler SELECT g, repeat('x', 200) FROM generate_series(1, 10000) g")
    after = retained_bytes(pg, "c15_forgotten")
    (limit,) = pg.execute("SHOW max_slot_wal_keep_size").fetchone()
    (safe,) = pg.execute(
        "SELECT safe_wal_size FROM pg_replication_slots WHERE slot_name = 'c15_forgotten'"
    ).fetchone()
    assert after - before > 2_000_000
    assert limit == _a("-1")
    assert safe is _a(None)


def test_read_then_drop(pg):
    """Read the slot with get: confirmed_flush_lsn moves to where you read. Is it past the LSN
    the slot started at? Then drop the slot. How many c15_ slots are left?"""
    start = slot(pg, "c15_reader")
    (started,) = pg.execute(
        "SELECT confirmed_flush_lsn FROM pg_replication_slots WHERE slot_name = %s", [start]
    ).fetchone()
    pg.execute("CREATE TABLE readings (id int PRIMARY KEY, name text)")
    pg.execute("INSERT INTO readings VALUES (1, 'Kisumu')")
    stream(pg, "c15_reader", "get")
    (moved,) = pg.execute(
        "SELECT confirmed_flush_lsn > %s::pg_lsn FROM pg_replication_slots WHERE slot_name = %s",
        [started, start],
    ).fetchone()
    pg.execute("SELECT pg_drop_replication_slot('c15_reader')")
    (left,) = pg.execute(
        "SELECT count(*) FROM pg_replication_slots WHERE slot_name LIKE 'c15\\_%'"
    ).fetchone()
    assert moved is _a(True)
    assert left == _a(0)
