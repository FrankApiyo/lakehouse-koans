"""Debezium.

Chapter 16 built a CDC consumer by hand. Debezium runs the same loop as a
connector in Kafka Connect: JSON config you POST to Connect's REST API. It
runs one task, makes a pgoutput slot and, with publication.autocreate.mode
filtered, a publication for its tables (chapter 15).

Each table gets a topic, <topic.prefix>.<schema>.<table>, keyed by primary
key, so every change to a row goes to one partition, in order. The value is
an envelope: before, after, op (r read, c create, u update, d delete), ts_ms,
and source with lsn, txId and snapshot. REPLICA IDENTITY sets before: by
DEFAULT nothing for an update and the key for a delete; FULL gives the old
row. A tombstone (same key, null value) follows a delete, for log compaction.

snapshot.mode initial reads existing rows as op r, all at one LSN, then
streams from there: chapter 16's hand-off. no_data skips the copy. Connect
keeps each connector's last LSN in the koans_connect_offsets topic, and
Debezium confirms the slot from it. A stop flushes the offset; a restart
resumes after it. A crash between flushes (60 s here) sends events again, so
apply by key, idempotently. Each consumer group commits its own offsets.

The cost: a broker and a Connect worker, two JVMs using about 1 GB of RAM
here, where chapter 16 used one Python process and Estuary runs it for you.
Delete a connector and its slot stays, pinning WAL, until you drop it.

Read more:
https://debezium.io/documentation/reference/3.7/connectors/postgresql.html#postgresql-events
https://debezium.io/documentation/reference/3.7/connectors/postgresql.html#postgresql-snapshots
https://debezium.io/documentation/reference/3.7/connectors/postgresql.html#postgresql-kafka-connect-process-crashes
https://kafka.apache.org/43/kafka-connect/user-guide/#rest-api
"""

import json
import time
from dataclasses import dataclass
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import psycopg
import pytest
from confluent_kafka import OFFSET_BEGINNING, Consumer, TopicPartition
from confluent_kafka.admin import AdminClient, ConfigResource

from conftest import __
from stack import CONNECT_URL, CORE_DSN, KAFKA_BOOTSTRAP, ensure

DEADLINE = 60
PREFIX = "c21_"

BASE = {
    "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
    "plugin.name": "pgoutput",
    "database.hostname": "pg",
    "database.port": "5432",
    "database.user": "postgres",
    "database.password": "koan",
    "database.dbname": "postgres",
    "publication.autocreate.mode": "filtered",
}


def config(name, table, settings=None):
    """A connector for c21.<table>. Its topic prefix, slot and publication are all <name>."""
    return {
        **BASE,
        "topic.prefix": name,
        "table.include.list": f"c21.{table}",
        "slot.name": name,
        "publication.name": name,
        **(settings or {}),
    }


def rest(method, path, body=None):
    """Call Kafka Connect's REST API. Returns the JSON reply, or None for 404."""
    request = Request(
        f"{CONNECT_URL}{path}",
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=30) as response:
            text = response.read()
    except HTTPError as error:
        if error.code == 404:
            return None
        raise RuntimeError(f"{method} {path}: {error.code} {error.read().decode()}") from error
    return json.loads(text) if text else {}


def wait_for(check, what, timeout=DEADLINE):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = check()
        if found:
            return found
        time.sleep(0.1)
    raise AssertionError(f"waited {timeout} s for {what}")


def status(name):
    return rest("GET", f"/connectors/{name}/status")


def state_is(name, wanted):
    now = status(name)
    if now is None:
        return False
    failed = [task.get("trace", "") for task in now["tasks"] if task["state"] == "FAILED"]
    if failed and wanted == "RUNNING":
        raise AssertionError(f"{name} failed: {failed[0][:2000]}")
    tasks_ok = wanted == "STOPPED" or (now["tasks"] and all(
        task["state"] == wanted for task in now["tasks"]
    ))
    return now["connector"]["state"] == wanted and tasks_ok


def admin():
    return AdminClient({"bootstrap.servers": KAFKA_BOOTSTRAP})


def topics_named(prefix):
    return sorted(name for name in admin().list_topics(timeout=10).topics if name.startswith(prefix))


def slot_row(name):
    with psycopg.connect(CORE_DSN, autocommit=True) as conn:
        return conn.execute(
            "SELECT active, (confirmed_flush_lsn - '0/0')::bigint FROM pg_replication_slots "
            "WHERE slot_name = %s",
            [name],
        ).fetchone()


def confirmed_once_idle(name, floor):
    """The slot's confirmed_flush_lsn, once nobody reads the slot and it is past floor."""
    row = slot_row(name)
    return row is not None and not row[0] and row[1] > floor and row[1]


def drop_c21_slots_and_publications():
    """Slots are cluster-wide and pin WAL until dropped, so none may outlive the chapter."""
    with psycopg.connect(CORE_DSN, autocommit=True) as conn:
        def busy():
            return conn.execute(
                "SELECT count(*) FROM pg_replication_slots WHERE slot_name LIKE 'c21\\_%' AND active"
            ).fetchone()[0]

        try:
            wait_for(lambda: busy() == 0, "c21 slots to go idle", timeout=10)
        except AssertionError:
            conn.execute(
                "SELECT pg_terminate_backend(active_pid, 5000) FROM pg_replication_slots "
                "WHERE slot_name LIKE 'c21\\_%' AND active_pid IS NOT NULL"
            )
            wait_for(lambda: busy() == 0, "c21 walsenders to end", timeout=10)
        conn.execute(
            "SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots "
            "WHERE slot_name LIKE 'c21\\_%'"
        )
        for (publication,) in conn.execute(
            "SELECT pubname FROM pg_publication WHERE pubname LIKE 'c21\\_%'"
        ).fetchall():
            conn.execute(f"DROP PUBLICATION {publication}")


def delete_c21_topics_and_groups():
    client = admin()
    groups = [
        listing.group_id
        for listing in client.list_consumer_groups().result().valid
        if listing.group_id.startswith(PREFIX)
    ]
    if groups:
        for future in client.delete_consumer_groups(groups).values():
            future.result()
    topics = topics_named(PREFIX)
    if topics:
        for future in client.delete_topics(topics).values():
            future.result()
        wait_for(lambda: not topics_named(PREFIX), "c21 topics to go")


def forget(name):
    """Stop a connector, wipe its stored offset, and delete it."""
    rest("PUT", f"/connectors/{name}/stop")
    wait_for(lambda: state_is(name, "STOPPED"), f"{name} to stop")
    rest("DELETE", f"/connectors/{name}/offsets")
    rest("DELETE", f"/connectors/{name}")


def sweep():
    for name in rest("GET", "/connectors"):
        if name.startswith(PREFIX):
            forget(name)
    drop_c21_slots_and_publications()
    delete_c21_topics_and_groups()


@pytest.fixture(scope="module", autouse=True)
def nothing_left_behind(_core):
    ensure("cdc")
    sweep()
    yield
    sweep()


@pytest.fixture(autouse=True)
def no_connector_outlives_its_koan(nothing_left_behind):
    yield
    sweep()


@pytest.fixture
def pg(pg):
    pg.execute("SET statement_timeout = '30s'")
    return pg


def start(name, table, settings=None):
    """Start a connector with no stored offset, and wait until its slot streams."""
    rest("POST", "/connectors", {
        "name": name, "config": config(name, table, settings), "initial_state": "STOPPED",
    })
    rest("DELETE", f"/connectors/{name}/offsets")
    rest("PUT", f"/connectors/{name}/resume")
    wait_for(lambda: state_is(name, "RUNNING"), f"{name} to run")
    wait_for(lambda: (slot_row(name) or (False,))[0], f"slot {name} to stream")
    return f"{name}.c21.{table}"


@dataclass(frozen=True)
class Event:
    key: dict | None
    value: dict | None
    partition: int
    offset: int
    headers: dict

    @property
    def op(self):
        return self.value["op"] if self.value else None

    @property
    def source(self):
        return self.value["source"]


def as_event(message):
    def payload(raw):
        return None if raw is None else json.loads(raw)["payload"]

    return Event(
        payload(message.key()),
        payload(message.value()),
        message.partition(),
        message.offset(),
        dict(message.headers() or []),
    )


def poll(consumer, count):
    """Poll until count events arrive or the deadline passes."""
    found = []
    deadline = time.monotonic() + DEADLINE
    while len(found) < count and time.monotonic() < deadline:
        message = consumer.poll(0.2)
        if message is not None and not message.error():
            found = [*found, as_event(message)]
    return found


def events(topic, count):
    """The first count events of a topic, from the start of every partition, in
    (partition, offset) order. No group offsets are read or written."""
    wait_for(lambda: topic in topics_named(topic), f"topic {topic}")
    partitions = admin().list_topics(timeout=10).topics[topic].partitions
    consumer = Consumer({
        "bootstrap.servers": KAFKA_BOOTSTRAP, "group.id": "c21_reader",
        "enable.auto.commit": False,
    })
    try:
        consumer.assign([TopicPartition(topic, p, OFFSET_BEGINNING) for p in partitions])
        found = poll(consumer, count)
    finally:
        consumer.close()
    return sorted(found, key=lambda event: (event.partition, event.offset))


def group_read(topic, group, count, commit):
    """count events for a consumer group, which starts where the group last committed (or at the
    beginning). With commit=True it commits what it read before it closes."""
    wait_for(lambda: topic in topics_named(topic), f"topic {topic}")
    consumer = Consumer({
        "bootstrap.servers": KAFKA_BOOTSTRAP, "group.id": group,
        "auto.offset.reset": "earliest", "enable.auto.commit": False,
    })
    try:
        consumer.subscribe([topic])
        found = poll(consumer, count)
        if commit and found:
            consumer.commit(asynchronous=False)
    finally:
        consumer.close()
    return found


def create_connector(name, settings):
    # >>> answer
    return rest("POST", "/connectors", {"name": name, "config": settings})
    # <<<


def test_a_connector_is_config_you_post(pg):
    """Implement create_connector above: POST {"name": name, "config": settings} to /connectors
    with rest(), and return the reply. Connect starts it. What state does the connector reach,
    and how many tasks does a Postgres connector run?"""
    pg.execute("CREATE TABLE depots (id int PRIMARY KEY, name text)")
    create_connector("c21_config", config("c21_config", "depots"))
    wait_for(lambda: state_is("c21_config", "RUNNING"), "c21_config to run")
    now = status("c21_config")
    assert now["connector"]["state"] == _a("RUNNING")
    assert len(now["tasks"]) == _a(1)


def test_it_makes_a_slot_and_a_publication(pg):
    """The connector made a slot and a publication, both named c21_slot. What plugin and slot
    type does the slot have, and is someone reading it? Which tables does the publication hold?"""
    pg.execute("CREATE TABLE stations (id int PRIMARY KEY, name text)")
    start("c21_slot", "stations")
    slot = pg.execute(
        "SELECT plugin, slot_type, active FROM pg_replication_slots WHERE slot_name = 'c21_slot'"
    ).fetchone()
    published = pg.execute(
        "SELECT schemaname, tablename FROM pg_publication_tables WHERE pubname = 'c21_slot'"
    ).fetchall()
    assert slot == _a(("pgoutput", "logical", True))
    assert published == _a([("c21", "stations")])


def test_one_topic_per_table_keyed_by_the_primary_key(pg):
    """Two rows exist before the connector starts. Which topic appears for the table, and what
    are the keys of its first two messages?"""
    pg.execute("CREATE TABLE yards (id int PRIMARY KEY, name text)")
    pg.execute("INSERT INTO yards VALUES (1, 'Kisumu'), (2, 'Nairobi')")
    start("c21_topics", "yards")
    found = wait_for(lambda: topics_named("c21_topics"), "a c21_topics topic")
    first = events(found[0], 2)
    assert found == _a(["c21_topics.c21.yards"])
    assert [event.key for event in first] == _a([{"id": 1}, {"id": 2}])


def test_the_snapshot_reads_rows_at_one_point(pg):
    """Three rows exist when the connector starts with snapshot.mode initial. Once it has read
    them, a fourth row is inserted. What op does each event carry, and what does
    source.snapshot say? How many different source.lsn values do the snapshot reads have, and
    is the insert's LSN past them?"""
    pg.execute("CREATE TABLE farms (id int PRIMARY KEY, name text)")
    pg.execute("INSERT INTO farms VALUES (1, 'Ahero'), (2, 'Bura'), (3, 'Mwea')")
    topic = start("c21_snapshot", "farms", {"snapshot.mode": "initial"})
    events(topic, 3)
    pg.execute("INSERT INTO farms VALUES (4, 'Perkerra')")
    found = events(topic, 4)
    reads = {event.source["lsn"] for event in found[:3]}
    assert [event.op for event in found] == _a(["r", "r", "r", "c"])
    assert [event.source["snapshot"] for event in found] == _a(["first", "true", "last", "false"])
    assert len(reads) == _a(1)
    assert (found[3].source["lsn"] > max(reads)) is _a(True)


def test_no_data_starts_at_the_slot(pg):
    """Two rows exist; the connector starts with snapshot.mode no_data, then one row is inserted.
    What (op, key) pairs reach the topic?"""
    pg.execute("CREATE TABLE wells (id int PRIMARY KEY, name text)")
    pg.execute("INSERT INTO wells VALUES (1, 'Kitui'), (2, 'Wajir')")
    topic = start("c21_nodata", "wells", {"snapshot.mode": "no_data"})
    pg.execute("INSERT INTO wells VALUES (3, 'Garissa')")
    assert [(event.op, event.key) for event in events(topic, 1)] == _a([("c", {"id": 3})])


def test_the_envelope_with_default_identity(pg):
    """REPLICA IDENTITY DEFAULT. Insert a town, rename it, delete it: four messages. What op does
    each carry? What is before for the update and for the delete, and after for the delete? What
    key does the last message have, and what value?"""
    pg.execute("CREATE TABLE towns (id int PRIMARY KEY, name text)")
    topic = start("c21_default", "towns", {"snapshot.mode": "no_data"})
    pg.execute("INSERT INTO towns VALUES (1, 'Kisumu')")
    pg.execute("UPDATE towns SET name = 'Lamu' WHERE id = 1")
    pg.execute("DELETE FROM towns WHERE id = 1")
    insert, update, delete, last = events(topic, 4)
    assert [event.op for event in (insert, update, delete, last)] == _a(["c", "u", "d", None])
    assert insert.value["after"] == {"id": 1, "name": "Kisumu"}
    assert update.value["before"] is _a(None)
    assert delete.value["before"] == _a({"id": 1, "name": None})
    assert delete.value["after"] is _a(None)
    assert last.key == _a({"id": 1})
    assert last.value is _a(None)


def test_full_identity_fills_before(pg):
    """The same three changes on a table with REPLICA IDENTITY FULL. What is before now, for the
    update and for the delete?"""
    pg.execute("CREATE TABLE ports (id int PRIMARY KEY, name text)")
    pg.execute("ALTER TABLE ports REPLICA IDENTITY FULL")
    topic = start("c21_full", "ports", {"snapshot.mode": "no_data"})
    pg.execute("INSERT INTO ports VALUES (1, 'Kisumu')")
    pg.execute("UPDATE ports SET name = 'Lamu' WHERE id = 1")
    pg.execute("DELETE FROM ports WHERE id = 1")
    _, update, delete, _ = events(topic, 4)
    assert update.value["before"] == _a({"id": 1, "name": "Kisumu"})
    assert delete.value["before"] == _a({"id": 1, "name": "Lamu"})


def test_a_key_change_is_a_delete_and_a_create(pg):
    """Insert row 1, then change its id to 3. Chapter 15 saw old-key and new-tuple in one
    UPDATE line. What (op, key) pairs does Debezium send? Which new key does the delete's
    __debezium.newkey header name?"""
    pg.execute("CREATE TABLE gates (id int PRIMARY KEY, name text)")
    topic = start("c21_rekey", "gates", {"snapshot.mode": "no_data"})
    pg.execute("INSERT INTO gates VALUES (1, 'Kisumu')")
    pg.execute("UPDATE gates SET id = 3 WHERE id = 1")
    found = events(topic, 4)
    assert [(event.op, event.key) for event in found] == _a([("c", {"id": 1}), ("d", {"id": 1}), (None, {"id": 1}), ("c", {"id": 3})])
    assert json.loads(found[1].headers["__debezium.newkey"]) == _a({"id": 3})


def test_source_carries_the_lsn_and_the_transaction(pg):
    """One transaction inserts rows 1 and 2, a second inserts row 3. source.lsn is a WAL position
    as a number of bytes (chapter 15). Do rows 1 and 2 share a txId? Do rows 2 and 3? Do the
    LSNs rise, and do they lie between pg_current_wal_insert_lsn() before and after the
    writes?"""
    pg.execute("CREATE TABLE trips (id int PRIMARY KEY, name text)")
    topic = start("c21_source", "trips", {"snapshot.mode": "no_data"})
    (before,) = pg.execute("SELECT (pg_current_wal_insert_lsn() - '0/0')::bigint").fetchone()
    with pg.transaction():
        pg.execute("INSERT INTO trips VALUES (1, 'Kisumu'), (2, 'Nairobi')")
    pg.execute("INSERT INTO trips VALUES (3, 'Lamu')")
    (after,) = pg.execute("SELECT (pg_current_wal_insert_lsn() - '0/0')::bigint").fetchone()
    found = events(topic, 3)
    txids = [event.source["txId"] for event in found]
    lsns = [event.source["lsn"] for event in found]
    assert (txids[0] == txids[1]) is _a(True)
    assert (txids[1] == txids[2]) is _a(False)
    assert (lsns == sorted(set(lsns))) is _a(True)
    assert all(before <= lsn < after for lsn in lsns) is _a(True)


def test_partitions_keep_each_key_in_order(pg):
    """This topic has three partitions. Six rows are inserted, then each is updated twice. How
    many partitions does the topic have? Do all events for one key land in one partition, and in
    the order they happened? Is there an order across partitions?"""
    pg.execute("CREATE TABLE buses (id int PRIMARY KEY, stop int)")
    topic = start("c21_parts", "buses", {
        "snapshot.mode": "no_data",
        "topic.creation.default.partitions": "3",
        "topic.creation.default.replication.factor": "1",
    })
    pg.execute("INSERT INTO buses SELECT g, 0 FROM generate_series(1, 6) g")
    pg.execute("UPDATE buses SET stop = 1")
    pg.execute("UPDATE buses SET stop = 2")
    found = events(topic, 18)
    by_key = {
        key: [event for event in found if event.key["id"] == key] for key in range(1, 7)
    }
    partitions = len(admin().list_topics(timeout=10).topics[topic].partitions)
    one_partition_each = all(len({e.partition for e in evs}) == 1 for evs in by_key.values())
    in_order = all([e.value["after"]["stop"] for e in evs] == [0, 1, 2] for evs in by_key.values())
    assert partitions == _a(3)
    assert one_partition_each is _a(True)
    assert in_order is _a(True)
    assert (len({event.partition for event in found}) > 1) is _a(True)


def stored_offset(name):
    # >>> answer
    (entry,) = rest("GET", f"/connectors/{name}/offsets")["offsets"]
    return entry["offset"]
    # <<<


def test_a_stop_flushes_the_offset_and_a_restart_resumes(pg):
    """Implement stored_offset above: GET /connectors/<name>/offsets with rest(); its "offsets"
    list holds one entry; return that entry's "offset" dict. Two rows go through, then the
    connector stops. Is the stored lsn the last event's source.lsn? Did the slot's
    confirmed_flush_lsn move forward, but not past it? A third row is written while it is
    stopped, then it resumes: which ids does the topic hold? What cleanup.policy keeps only the
    last offset per connector in koans_connect_offsets?"""
    pg.execute("CREATE TABLE parcels (id int PRIMARY KEY, name text)")
    topic = start("c21_resume", "parcels", {"snapshot.mode": "no_data"})
    (_, confirmed_at_start) = slot_row("c21_resume")
    pg.execute("INSERT INTO parcels VALUES (1, 'Kisumu')")
    pg.execute("INSERT INTO parcels VALUES (2, 'Nairobi')")
    last = events(topic, 2)[-1]
    rest("PUT", "/connectors/c21_resume/stop")
    wait_for(lambda: state_is("c21_resume", "STOPPED"), "c21_resume to stop")
    offset = stored_offset("c21_resume")
    confirmed = wait_for(
        lambda: confirmed_once_idle("c21_resume", confirmed_at_start), "the slot to be confirmed"
    )
    pg.execute("INSERT INTO parcels VALUES (3, 'Lamu')")
    rest("PUT", "/connectors/c21_resume/resume")
    ids = [event.key["id"] for event in events(topic, 3)]
    resource = ConfigResource(ConfigResource.Type.TOPIC, "koans_connect_offsets")
    client = admin()
    policy = client.describe_configs([resource])[resource].result()["cleanup.policy"].value
    assert (offset["lsn"] == last.source["lsn"]) is _a(True)
    assert (confirmed_at_start < confirmed <= offset["lsn"]) is _a(True)
    assert ids == _a([1, 2, 3])
    assert policy == _a("compact")


def test_consumer_groups_keep_their_own_offsets(pg):
    """Group c21_groups_a reads three events and commits. Two more rows arrive. A new consumer in
    group a starts where the group committed; group c21_groups_b has committed nothing. Which ids
    does each read, and what offset did group a commit first?"""
    pg.execute("CREATE TABLE orders (id int PRIMARY KEY, name text)")
    topic = start("c21_groups", "orders", {"snapshot.mode": "no_data"})
    pg.execute("INSERT INTO orders SELECT g, 'x' FROM generate_series(1, 3) g")
    group_read(topic, "c21_groups_a", 3, commit=True)
    probe = Consumer({"bootstrap.servers": KAFKA_BOOTSTRAP, "group.id": "c21_groups_a"})
    try:
        (committed,) = probe.committed([TopicPartition(topic, 0)], timeout=10)
    finally:
        probe.close()
    pg.execute("INSERT INTO orders SELECT g, 'x' FROM generate_series(4, 5) g")
    again = group_read(topic, "c21_groups_a", 2, commit=True)
    other = group_read(topic, "c21_groups_b", 5, commit=True)
    assert committed.offset == _a(3)
    assert [event.key["id"] for event in again] == _a([4, 5])
    assert [event.key["id"] for event in other] == _a([1, 2, 3, 4, 5])


def upsert(state, batch):
    # >>> answer
    rows = dict(state)
    for event in batch:
        if event.op == "d":
            rows.pop(event.key["id"], None)
        elif event.value is not None:
            rows[event.key["id"]] = event.value["after"]
    return rows
    # <<<


def test_a_replay_needs_an_idempotent_apply(pg):
    """Implement upsert above. Return a new dict, built from a copy of state: for each event in
    the batch, a d removes event.key["id"]; a tombstone (value None) changes nothing; any other
    op sets event.key["id"] to the event's after. A consumer reads a batch, applies it, and
    crashes before it commits; it restarts in the same group. How many events does it read
    again? An append-only target that keeps every after holds how many rows?"""
    pg.execute("CREATE TABLE riders (id int PRIMARY KEY, name text)")
    topic = start("c21_replay", "riders", {"snapshot.mode": "no_data"})
    pg.execute("INSERT INTO riders VALUES (1, 'Ada'), (2, 'Bo')")
    pg.execute("UPDATE riders SET name = 'Ada L.' WHERE id = 1")
    pg.execute("DELETE FROM riders WHERE id = 2")
    batch = group_read(topic, "c21_replay", 5, commit=False)
    replay = group_read(topic, "c21_replay", 5, commit=True)
    state = upsert(upsert({}, batch), replay)
    appended = [event.value["after"] for event in [*batch, *replay] if event.op in ("c", "u")]
    source = {row[0]: {"id": row[0], "name": row[1]} for row in pg.execute("SELECT * FROM riders")}
    assert state == source
    assert upsert({}, batch) == state
    assert len(replay) == _a(5)
    assert len(appended) == _a(6)


def test_a_deleted_connector_leaves_its_slot(pg):
    """Delete the connector with DELETE /connectors/c21_gone. How many c21_gone slots remain, and
    is anyone reading it? Write about 1 MB more: does the WAL it holds grow? The chapter's
    fixtures drop it; in production someone must."""
    pg.execute("CREATE TABLE gone (id int PRIMARY KEY, name text)")
    pg.execute("CREATE TABLE ballast (id int, pad text)")
    start("c21_gone", "gone", {"snapshot.mode": "no_data"})
    rest("DELETE", "/connectors/c21_gone")
    wait_for(lambda: status("c21_gone") is None, "c21_gone to go")
    wait_for(lambda: confirmed_once_idle("c21_gone", 0), "the slot to go idle")
    held = "SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn) FROM pg_replication_slots " \
        "WHERE slot_name = 'c21_gone'"
    (before,) = pg.execute(held).fetchone()
    pg.execute("INSERT INTO ballast SELECT g, repeat('x', 100) FROM generate_series(1, 5000) g")
    (after,) = pg.execute(held).fetchone()
    (slots, active) = pg.execute(
        "SELECT count(*), bool_or(active) FROM pg_replication_slots WHERE slot_name = 'c21_gone'"
    ).fetchone()
    assert slots == _a(1)
    assert active is _a(False)
    assert (after - before > 500_000) is _a(True)
