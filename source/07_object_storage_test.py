"""Object storage.

S3 is an HTTP API, and many servers speak it. Here it is Silo, a fork of the
MinIO server. A bucket holds objects. Each object has a key, a string such
as c07/logs/2026/12/01/a.parquet, and a body. There are no folders. The keys
form one flat, sorted list, and a slash is just a character. A tool that shows
folders lists keys by prefix and cuts each one at the next slash, the
delimiter. A "folder" exists while some key starts with it.

A request names the bucket in one of two ways. Path style puts it in the path:
http://host/bucket/key. Virtual-host style puts it in the host name:
http://bucket.host/key, which needs DNS for every bucket. DuckDB uses
virtual-host style for S3 unless a secret says URL_STYLE 'path', as ours does.

DuckDB signs each request with a secret. CREATE SECRET can take a SCOPE, a
path prefix. For a path, the secret with the longest matching scope wins, and
which_secret() says which one that is. duckdb_secrets() lists secrets with the
secret value redacted.

A PUT replaces the whole object. An ordinary bucket has no append and no
rename. A "rename" is a copy, then a delete, and readers can see both in between. So
table formats never change a file. Iceberg writes new files and then swaps one
pointer to new metadata. Old files stay as they were until they are deleted.

Read more:
https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-keys.html#object-key-choose
https://docs.aws.amazon.com/AmazonS3/latest/userguide/VirtualHosting.html#path-style-access
https://duckdb.org/docs/2.0/configuration/secrets_manager.html#creating-multiple-secrets-for-the-same-service-type
https://iceberg.apache.org/spec/#file-system-operations
"""

import json
from urllib.request import urlopen

import duckdb
import pytest

from conftest import __
from stack import CATALOG_URL, S3_ENDPOINT, S3_KEY, S3_SECRET, WAREHOUSE


def put(duck, url, rows=1):
    duck.execute(f"COPY (SELECT i AS id FROM range({rows}) t(i)) TO '{url}'")


def keys(duck, pattern, lake):
    """Every key that matches, with the chapter prefix cut off, in order."""
    return [
        file.removeprefix(f"{lake}/")
        for (file,) in duck.execute(f"SELECT file FROM glob('{pattern}') ORDER BY file").fetchall()
    ]


def requests(duck):
    """The HTTP requests DuckDB has logged since logging started: (method, url, status)."""
    return duck.execute(
        "SELECT request.type, request.url, response.status FROM duckdb_logs_parsed('HTTP') "
        "ORDER BY timestamp"
    ).fetchall()


def make_secret(duck, name, scope, secret=S3_SECRET, style="path"):
    duck.execute(
        f"CREATE SECRET {name} (TYPE s3, KEY_ID '{S3_KEY}', SECRET '{secret}', "
        f"ENDPOINT '{S3_ENDPOINT}', URL_STYLE '{style}', USE_SSL false, REGION 'us-east-1', "
        f"SCOPE '{scope}')"
    )


LOGS = ("logs/2026/12/01/a.parquet", "logs/2026/12/02/b.parquet", "logs/readme.parquet")


def test_a_bucket_is_a_flat_list_of_keys(duck, lake):
    """Write three objects whose keys look like paths. ** matches any run of characters,
    slashes too. Which keys are under the chapter's prefix?"""
    for key in LOGS:
        put(duck, f"{lake}/flat/{key}")
    assert keys(duck, f"{lake}/flat/**", lake) == (
        _a(["flat/logs/2026/12/01/a.parquet", "flat/logs/2026/12/02/b.parquet",
            "flat/logs/readme.parquet"])
    )


def test_a_star_stops_at_a_slash(duck, lake):
    """A single * does not cross a slash. Which keys match flat/logs/*, and how many match
    flat/*? The logs "folder" itself is not an object."""
    for key in LOGS:
        put(duck, f"{lake}/star/{key}")
    assert keys(duck, f"{lake}/star/logs/*", lake) == _a(["star/logs/readme.parquet"])
    assert len(keys(duck, f"{lake}/star/*", lake)) == _a(0)


def folders_in(duck, prefix):
    # >>> answer
    names = duck.execute(f"SELECT file FROM glob('{prefix}/**')").fetchall()
    rest = [name.removeprefix(f"{prefix}/") for (name,) in names]
    return sorted({part.split("/", 1)[0] for part in rest if "/" in part})
    # <<<


def test_a_folder_is_a_shared_prefix(duck, lake):
    """Implement folders_in above, the way a delimiter listing works. List every key under
    prefix with glob('<prefix>/**'), cut prefix and its slash off the front, keep the keys that
    still hold a slash, and return the distinct parts before that slash, sorted."""
    for key in LOGS:
        put(duck, f"{lake}/tree/{key}")
    assert folders_in(duck, f"{lake}/tree") == ["logs"]
    assert folders_in(duck, f"{lake}/tree/logs") == ["2026"]
    assert folders_in(duck, f"{lake}/tree/logs/2026/12") == ["01", "02"]
    assert folders_in(duck, f"{lake}/tree/logs/2026/12/01") == []


def test_path_style_puts_the_bucket_in_the_path(duck, lake):
    """DuckDB logs every HTTP request it makes. Read one small file. Which methods does it send,
    and to which URL?"""
    put(duck, f"{lake}/style/hello.parquet")
    duck.execute("CALL enable_logging('HTTP')")
    duck.execute(f"SELECT count(*) FROM '{lake}/style/hello.parquet'").fetchall()
    methods = [method for method, _, _ in requests(duck)]
    urls = {url for _, url, _ in requests(duck)}
    assert methods == _a(["HEAD", "GET"])
    assert urls == _a({"http://127.0.0.1:59000/lake/c07/style/hello.parquet"})


def test_virtual_host_style_puts_the_bucket_in_the_host(duck, lake):
    """A secret scoped to one prefix asks for virtual-host style. The bucket moves into the host
    name, and no DNS server knows that host. Which URL did DuckDB try?"""
    make_secret(duck, "vhost_style", f"{lake}/vhost", style="vhost")
    duck.execute("SET http_retries = 0")
    duck.execute("CALL enable_logging('HTTP')")
    with pytest.raises(duckdb.IOException):
        duck.execute(f"SELECT count(*) FROM '{lake}/vhost/hello.parquet'").fetchall()
    (_, url, _), *_ = requests(duck)
    assert url == _a("http://lake.127.0.0.1:59000/c07/vhost/hello.parquet")


def test_the_longest_scope_wins(duck, lake):
    """The fixture made koans_s3 for all of s3://. Add one secret for the chapter and one for its
    raw/ prefix. Which secret signs each path? And does the listing show the secret value?"""
    make_secret(duck, "chapter", lake)
    make_secret(duck, "raw_only", f"{lake}/raw")
    chosen = [
        duck.execute(f"SELECT name FROM which_secret('{path}', 's3')").fetchone()[0]
        for path in ("s3://lake/elsewhere/a.parquet", f"{lake}/a.parquet", f"{lake}/raw/a.parquet")
    ]
    secrets = duck.execute("SELECT secret_string FROM duckdb_secrets()").fetchall()
    listed = " ".join(row for (row,) in secrets)
    assert chosen == _a(["koans_s3", "chapter", "raw_only"])
    assert (S3_SECRET in listed) is _a(False)


def test_a_wrong_secret_is_refused(duck, lake):
    """A secret with the wrong key covers locked/. A write there is signed with it. Which HTTP
    status comes back? The same write one prefix over still works."""
    make_secret(duck, "wrong_key", f"{lake}/locked", secret="not-the-secret")
    duck.execute("CALL enable_logging('HTTP')")
    with pytest.raises(duckdb.HTTPException):
        put(duck, f"{lake}/locked/a.parquet")
    (_, _, status), *_ = requests(duck)
    put(duck, f"{lake}/open/a.parquet")
    assert status == _a("Forbidden_403")
    assert keys(duck, f"{lake}/open/*", lake) == ["open/a.parquet"]


def test_a_put_replaces_the_whole_object(duck, lake):
    """Write 1,000 rows to a key, then 10 rows to the same key. How many objects are there, and
    how many rows does the key hold now?"""
    put(duck, f"{lake}/put/orders.parquet", rows=1000)
    put(duck, f"{lake}/put/orders.parquet", rows=10)
    (rows,) = duck.execute(f"SELECT count(*) FROM '{lake}/put/orders.parquet'").fetchone()
    assert len(keys(duck, f"{lake}/put/*", lake)) == _a(1)
    assert rows == _a(10)


def test_append_means_a_new_object(duck, lake):
    """COPY has an APPEND option. To one key, it still replaces the object. With PARTITION_BY,
    it writes a new object next to the old ones. How many rows does the single key hold, and how
    many objects and rows sit under day=1?"""
    for rows in (100, 5):
        duck.execute(
            f"COPY (SELECT i AS id FROM range({rows}) t(i)) TO '{lake}/append/one.parquet' (APPEND)"
        )
        duck.execute(
            f"COPY (SELECT 1 AS day, i AS id FROM range({rows}) t(i)) TO '{lake}/append/events' "
            "(FORMAT parquet, PARTITION_BY (day), APPEND)"
        )
    (single,) = duck.execute(f"SELECT count(*) FROM '{lake}/append/one.parquet'").fetchone()
    (partitioned,) = duck.execute(
        f"SELECT count(*) FROM '{lake}/append/events/day=1/*.parquet'"
    ).fetchone()
    assert single == _a(5)
    assert (len(keys(duck, f"{lake}/append/events/day=1/*", lake)), partitioned) == _a((2, 105))


def test_a_rename_is_a_copy_then_a_delete(duck, lake):
    """S3 has no rename. A tool copies the object to the new key, then deletes the old one.
    Between the two steps a reader lists the prefix. How many objects and rows does it see?"""
    put(duck, f"{lake}/rename/draft.parquet", rows=300)
    duck.execute(
        f"COPY (SELECT * FROM '{lake}/rename/draft.parquet') TO '{lake}/rename/final.parquet'"
    )
    (rows,) = duck.execute(f"SELECT count(*) FROM '{lake}/rename/*.parquet'").fetchone()
    assert len(keys(duck, f"{lake}/rename/*", lake)) == _a(2)
    assert rows == _a(600)


def table_location(namespace, table):
    with urlopen(f"{CATALOG_URL}/v1/config?warehouse={WAREHOUSE}") as response:
        prefix = json.load(response)["defaults"]["prefix"]
    url = f"{CATALOG_URL}/v1/{prefix}/namespaces/{namespace}/tables/{table}"
    with urlopen(url) as response:
        return json.load(response)["metadata"]["location"]


def test_iceberg_only_adds_files(catalog):
    """An Iceberg table gets an insert, then an update. Fingerprint every file in the table's
    folder before and after the update. How many of the files that were there before have
    changed, and did the update add files?"""
    catalog.execute("CREATE TABLE cat.c07.accounts (id int, email varchar)")
    catalog.execute(
        "INSERT INTO cat.c07.accounts SELECT i, 'user' || i || '@old.example' FROM range(100) t(i)"
    )
    folder = table_location("c07", "accounts")

    def fingerprints():
        return dict(
            catalog.execute(
                f"SELECT filename, md5(content) FROM read_blob('{folder}/**')"
            ).fetchall()
        )

    before = fingerprints()
    catalog.execute("UPDATE cat.c07.accounts SET email = 'ada@new.example' WHERE id = 1")
    after = fingerprints()
    changed = sum(1 for name, digest in before.items() if after.get(name) != digest)
    assert changed == _a(0)
    assert (len(after) > len(before)) is _a(True)
