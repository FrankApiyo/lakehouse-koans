"""Catalogs.

An Iceberg catalog keeps one thing per table: where its current metadata file
is. Everything else is in the bucket. Lakekeeper keeps that path in a row of
its Postgres database, tabular.metadata_location. It also copies schemas and
snapshots into its own tables, to answer faster.

A commit has two steps. The writer puts new files in the bucket: Parquet, a
manifest, a manifest list. Then it sends the catalog one request with
requirements and updates. A requirement states what the writer saw, such as
assert-ref-snapshot-id: main is still at snapshot S. The catalog checks the
requirements, writes the new metadata file, and swaps the path. This is a
compare-and-swap. If another writer committed first, a requirement fails, the
catalog answers 409 Conflict, and nothing changes. The loser loads the table
again and retries.

Readers ask the catalog every time. Any engine that speaks the REST protocol
reads the same table, with no copy: DuckDB here, and DuckDB inside Postgres.

A folder of metadata files without a catalog has no current file. DuckDB
refuses to guess, because the newest file may be one nobody committed.

Dropping a table removes it from the catalog. With purgeRequested=true,
Lakekeeper also deletes the files, in the background. DuckDB sends false.

Read more:
https://iceberg.apache.org/spec/#metastore-tables
https://github.com/apache/iceberg/blob/apache-iceberg-1.12.0/open-api/rest-catalog-open-api.yaml#L1118-L1172
https://www.youtube.com/watch?v=y_uSHuQyWQk&t=298s
https://www.youtube.com/watch?v=a-yQ_-xKaKQ&t=91s
"""

import itertools
import json
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import psycopg
import pytest

from conftest import __
from stack import CATALOG_URL, CORE_DSN, S3_KEY, S3_SECRET, WAREHOUSE

SERVER = "c11_lake"


@pytest.fixture
def catalog(catalog):
    """Docker's clock can run a little ahead of this machine's. DuckDB would then take a commit
    it just made for one from the future and look for an older state in metadata-log."""
    catalog.execute("SET iceberg_use_metadata_log = false")
    return catalog


def forget_secret(conn):
    conn.execute(f"DROP SERVER IF EXISTS {SERVER} CASCADE")


@pytest.fixture(scope="module")
def lake_secret(_core):
    """Postgres's DuckDB needs its own S3 secret, as in chapter 08."""
    with psycopg.connect(CORE_DSN, autocommit=True) as conn:
        forget_secret(conn)
        conn.execute(
            f"CREATE SERVER {SERVER} TYPE 's3' FOREIGN DATA WRAPPER duckdb OPTIONS "
            "(endpoint 's3:9000', url_style 'path', use_ssl 'false', region 'us-east-1')"
        )
        conn.execute(
            f"CREATE USER MAPPING FOR CURRENT_USER SERVER {SERVER} "
            f"OPTIONS (key_id '{S3_KEY}', secret '{S3_SECRET}')"
        )
    yield SERVER
    with psycopg.connect(CORE_DSN, autocommit=True) as conn:
        forget_secret(conn)


@pytest.fixture
def pg(pg, lake_secret, _catalog):
    pg.execute("SELECT * FROM duckdb.query('SELECT 1')")
    return pg


def rest(method, path, body=None):
    """(status, JSON body) of a request to the catalog. path follows /v1/{prefix}/."""
    with urlopen(f"{CATALOG_URL}/v1/config?warehouse={WAREHOUSE}") as response:
        prefix = json.load(response)["defaults"]["prefix"]
    request = Request(
        f"{CATALOG_URL}/v1/{prefix}/{path}",
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request) as response:
            return response.status, json.loads(response.read() or "null")
    except HTTPError as refused:
        return refused.code, json.loads(refused.read() or "null")


def load(table):
    status, body = rest("GET", f"namespaces/c11/tables/{table}")
    assert status == 200, body
    return body


def number(metadata_location):
    """00002 for .../metadata/00002-<uuid>.gz.metadata.json."""
    return metadata_location.rsplit("/", 1)[-1][:5]


def set_owner(table, owner, seen_snapshot):
    return rest(
        "POST",
        f"namespaces/c11/tables/{table}",
        {
            "requirements": [
                {"type": "assert-ref-snapshot-id", "ref": "main", "snapshot-id": seen_snapshot}
            ],
            "updates": [{"action": "set-properties", "updates": {"owner": owner}}],
        },
    )


def test_the_catalog_lists_namespaces_and_tables(catalog):
    """GET namespaces lists every namespace; other chapters have theirs too. GET
    namespaces/c11/tables lists this chapter's tables. What does each look like?"""
    catalog.execute("CREATE TABLE cat.c11.ships (id int)")
    catalog.execute("CREATE TABLE cat.c11.boats (id int)")
    _, listed = rest("GET", "namespaces")
    _, tables = rest("GET", "namespaces/c11/tables")
    names = sorted(table["name"] for table in tables["identifiers"])
    assert _a(["c11"]) in listed["namespaces"]
    assert names == _a(["boats", "ships"])


def test_the_pointer_is_a_row_in_postgres(catalog):
    """Lakekeeper keeps its state in the database lakekeeper of the core Postgres. Read it, read
    only. Is its metadata_location the path the REST API returns? How many snapshots has it
    copied into table_snapshot after one insert?"""
    catalog.execute("CREATE TABLE cat.c11.ledger (id int)")
    catalog.execute("INSERT INTO cat.c11.ledger VALUES (1)")
    entry = load("ledger")
    with psycopg.connect(
        CORE_DSN, dbname="lakekeeper", options="-c default_transaction_read_only=on"
    ) as lakekeeper:
        (table_id, pointer) = lakekeeper.execute(
            "SELECT tabular_id, metadata_location FROM tabular "
            "WHERE name = 'ledger' AND tabular_namespace_name = '{c11}' AND deleted_at IS NULL"
        ).fetchone()
        (snapshots,) = lakekeeper.execute(
            "SELECT count(*) FROM table_snapshot WHERE table_id = %s", [table_id]
        ).fetchone()
    assert (pointer == entry["metadata-location"]) is _a(True)
    assert snapshots == _a(1)


def http_log(conn):
    """(method, service, last part of the path) of each request DuckDB logged."""
    rows = conn.execute(
        "SELECT request.type, request.url FROM duckdb_logs_parsed('HTTP') ORDER BY timestamp"
    ).fetchall()
    return [
        (method, "catalog" if ":58181/" in url else "bucket", url.split("?")[0].rsplit("/", 1)[-1])
        for method, url in rows
    ]


def test_a_commit_is_files_then_one_request(catalog):
    """Log DuckDB's HTTP requests during one INSERT. What is the last request, as (method,
    service)? Which kinds of file does DuckDB put in the bucket, by tree level? Does DuckDB put
    the metadata file itself, or does the catalog write it?"""
    catalog.execute("CREATE TABLE cat.c11.orders (id int)")
    catalog.execute("SET redact_http_logs = false")
    catalog.execute("CALL enable_logging('HTTP')")
    catalog.execute("INSERT INTO cat.c11.orders VALUES (1)")
    log = http_log(catalog)
    puts = [name for method, service, name in log if (method, service) == ("PUT", "bucket")]
    kinds = sorted(
        {
            "manifest list" if name.startswith("snap-") else
            "manifest" if name.endswith(".avro") else
            "data" if name.endswith(".parquet") else name
            for name in puts
        }
    )
    assert log[-1][:2] == _a(("POST", "catalog"))
    assert kinds == _a(["data", "manifest", "manifest list"])
    assert any(name.endswith(".metadata.json") for name in puts) is _a(False)


def test_duckdb_states_what_it_saw(catalog):
    """DuckDB's Iceberg log keeps the body of each POST. Which requirements does its INSERT
    send, and which updates? Both sorted by name."""
    catalog.execute("CREATE TABLE cat.c11.cargo (id int)")
    catalog.execute("INSERT INTO cat.c11.cargo VALUES (1)")
    catalog.execute("CALL enable_logging('Iceberg')")
    catalog.execute("INSERT INTO cat.c11.cargo VALUES (2)")
    (message,) = catalog.execute(
        "SELECT message FROM duckdb_logs WHERE type = 'Iceberg' AND message LIKE 'POST %body=%'"
    ).fetchone()
    (change,) = json.loads(message.split(" body=", 1)[1])["table-changes"]
    requirements = sorted(requirement["type"] for requirement in change["requirements"])
    updates = sorted(update["action"] for update in change["updates"])
    assert requirements == (
        _a(["assert-current-schema-id", "assert-ref-snapshot-id", "assert-table-uuid"])
    )
    assert updates == _a(["add-snapshot", "set-snapshot-ref"])


def test_a_stale_commit_is_refused(catalog):
    """A writer loads the table and remembers its snapshot. Another insert lands. The writer
    commits with assert-ref-snapshot-id set to what it saw. What status and error type come
    back, and did the pointer move?"""
    catalog.execute("CREATE TABLE cat.c11.seats (id int)")
    catalog.execute("INSERT INTO cat.c11.seats VALUES (1)")
    seen = load("seats")
    catalog.execute("INSERT INTO cat.c11.seats VALUES (2)")
    before = load("seats")["metadata-location"]
    status, body = set_owner("seats", "ada", seen["metadata"]["current-snapshot-id"])
    assert status == _a(409)
    assert body["error"]["type"] == _a("CatalogCommitConflicts")
    assert (load("seats")["metadata-location"] == before) is _a(True)


def test_an_honest_commit_moves_the_pointer(catalog):
    """The same commit, with the snapshot that is current now. What status comes back? The new
    metadata file's number? Setting a property adds no snapshot: how many are there?"""
    catalog.execute("CREATE TABLE cat.c11.berths (id int)")
    catalog.execute("INSERT INTO cat.c11.berths VALUES (1)")
    catalog.execute("INSERT INTO cat.c11.berths VALUES (2)")
    current = load("berths")
    status, body = set_owner("berths", "ada", current["metadata"]["current-snapshot-id"])
    assert number(current["metadata-location"]) == "00002"
    assert status == _a(200)
    assert number(body["metadata-location"]) == _a("00003")
    assert body["metadata"]["properties"]["owner"] == "ada"
    assert len(body["metadata"]["snapshots"]) == _a(2)


def commit_with_retry(table, owner, between=lambda: None, tries=3):
    # >>> answer
    for attempt in range(1, tries + 1):
        seen = load(table)["metadata"]["current-snapshot-id"]
        between()
        status, body = set_owner(table, owner, seen)
        if status == 200:
            return attempt
        if status != 409:
            raise RuntimeError(body)
    raise RuntimeError(f"gave up after {tries} tries")
    # <<<


def test_the_loser_loads_again_and_retries(catalog):
    """Implement commit_with_retry above. For each attempt, counting from 1 up to tries:
    1. load(table) and keep ["metadata"]["current-snapshot-id"].
    2. Call between(). Here a rival writer may commit.
    3. set_owner(table, owner, the snapshot you kept). On 200 return the attempt number. On 409
       go round again. On any other status raise RuntimeError.
    After the last attempt, raise RuntimeError."""
    catalog.execute("CREATE TABLE cat.c11.tickets (id int)")
    catalog.execute("INSERT INTO cat.c11.tickets VALUES (1)")
    rival = iter(["INSERT INTO cat.c11.tickets VALUES (2)"])

    def rival_commits_once():
        for statement in itertools.islice(rival, 1):
            catalog.execute(statement)

    attempts = commit_with_retry("tickets", "ada", between=rival_commits_once)
    (rows,) = catalog.execute("SELECT count(*) FROM cat.c11.tickets").fetchone()
    assert attempts == 2
    assert load("tickets")["metadata"]["properties"]["owner"] == "ada"
    assert rows == 2


def pg_count(pg, table):
    (rows,) = pg.execute(f"SELECT * FROM duckdb.query($$SELECT count(*) FROM {table}$$)").fetchone()
    return rows


def test_postgres_reads_the_same_pointer(pg, catalog):
    """Postgres's DuckDB attaches the same catalog, at lakekeeper:8181 inside Docker. Your DuckDB
    writes 600 rows, Postgres counts, your DuckDB adds 400, Postgres counts again in the same
    session. What does Postgres see each time?"""
    catalog.execute("CREATE TABLE cat.c11.events AS SELECT range AS id FROM range(600)")
    pg.execute(
        "SELECT duckdb.raw_query($$ATTACH 'koans' AS cat (TYPE iceberg, "
        "ENDPOINT 'http://lakekeeper:8181/catalog', AUTHORIZATION_TYPE 'none', "
        "ACCESS_DELEGATION_MODE 'none')$$)"
    )
    first = pg_count(pg, "cat.c11.events")
    catalog.execute("INSERT INTO cat.c11.events SELECT range FROM range(600, 1000)")
    second = pg_count(pg, "cat.c11.events")
    assert (first, second) == _a((600, 1000))


def test_a_folder_has_no_current_file(catalog):
    """Without the catalog, iceberg_scan gets only the table's folder. What does DuckDB say it
    could not find?"""
    catalog.execute("CREATE TABLE cat.c11.crates (id int)")
    catalog.execute("INSERT INTO cat.c11.crates VALUES (1)")
    location = load("crates")["metadata"]["location"]
    with pytest.raises(Exception) as refused:
        catalog.execute(f"SELECT count(*) FROM iceberg_scan('{location}')")
    assert _a("no version-hint could be found") in str(refused.value)


def test_a_guess_reads_what_nobody_committed(catalog):
    """A writer that keeps no catalog writes metadata file 00009, rolled back to the first
    snapshot, and then fails to commit. Told to guess, DuckDB takes the highest number. How many
    rows does the guess show, and how many does the catalog?"""
    catalog.execute("CREATE TABLE cat.c11.pallets (id int)")
    catalog.execute("INSERT INTO cat.c11.pallets VALUES (1)")
    catalog.execute("INSERT INTO cat.c11.pallets VALUES (2)")
    metadata = load("pallets")["metadata"]
    first = metadata["snapshot-log"][0]["snapshot-id"]
    stray = {
        **metadata,
        "current-snapshot-id": first,
        "refs": {"main": {"snapshot-id": first, "type": "branch"}},
    }
    stray_path = f"{metadata['location']}/metadata/00009-stray.gz.metadata.json"
    catalog.execute(
        f"COPY (SELECT ?::varchar) TO '{stray_path}' "
        "(FORMAT csv, HEADER false, QUOTE '', ESCAPE '', DELIMITER '\x01', COMPRESSION gzip)",
        [json.dumps(stray)],
    )
    catalog.execute("SET unsafe_enable_version_guessing = true")
    (guessed,) = catalog.execute(
        f"SELECT count(*) FROM iceberg_scan('{metadata['location']}')"
    ).fetchone()
    (committed,) = catalog.execute("SELECT count(*) FROM cat.c11.pallets").fetchone()
    assert guessed == _a(1)
    assert committed == _a(2)


def files_under(conn, location):
    (count,) = conn.execute(f"SELECT count(*) FROM glob('{location}/**')").fetchone()
    return count


def test_drop_forgets_the_pointer_not_the_files(catalog):
    """DuckDB drops a table. What does the catalog answer for it now? How many of the table's
    files are left in the bucket?"""
    catalog.execute("CREATE TABLE cat.c11.barrels (id int)")
    catalog.execute("INSERT INTO cat.c11.barrels VALUES (1)")
    location = load("barrels")["metadata"]["location"]
    before = files_under(catalog, location)
    catalog.execute("DROP TABLE cat.c11.barrels")
    status, _ = rest("GET", "namespaces/c11/tables/barrels")
    assert before == 5
    assert status == _a(404)
    assert files_under(catalog, location) == _a(5)


def test_purge_removes_the_files(catalog):
    """Drop over REST with purgeRequested=true. Lakekeeper deletes the files in the background;
    the koan waits up to 30 seconds. What status does the drop return, and how many files are
    left?"""
    catalog.execute("CREATE TABLE cat.c11.sacks (id int)")
    catalog.execute("INSERT INTO cat.c11.sacks VALUES (1)")
    location = load("sacks")["metadata"]["location"]
    status, _ = rest("DELETE", "namespaces/c11/tables/sacks?purgeRequested=true")
    deadline = time.monotonic() + 30
    while files_under(catalog, location) and time.monotonic() < deadline:
        time.sleep(0.5)
    assert status == _a(204)
    assert files_under(catalog, location) == _a(0)
