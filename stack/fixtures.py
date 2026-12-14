"""pytest fixtures for the stack. conftest.py imports them all.

A chapter asks for what it needs by name:

- pg: a Postgres connection (autocommit) whose search_path is the chapter's
  schema, emptied when the chapter starts.
- duck: an in-memory DuckDB connection that can read and write the bucket.
- lake: the chapter's bucket prefix, e.g. "s3://lake/c07", emptied when the
  chapter starts.
- catalog: a DuckDB connection with the Lakekeeper Iceberg catalog attached
  as "cat", and a namespace cat.<chapter> emptied when the chapter starts.
- lake_pg: a connection to the pg_lake Postgres (chapters 18 to 20).
"""

import duckdb
import psycopg
import pytest

from stack import (
    BUCKET,
    CATALOG_URL,
    CORE_DSN,
    LAKE_DSN,
    S3_ENDPOINT,
    S3_KEY,
    S3_SECRET,
    WAREHOUSE,
    empty_prefix,
    ensure,
    purge_namespace,
)


def chapter_of(request) -> str:
    """c05 for koans/05_duckdb_test.py."""
    return "c" + request.module.__name__.rsplit(".", 1)[-1].split("_", 1)[0]


def _reset_schema(dsn: str, schema: str) -> None:
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        conn.execute(f"CREATE SCHEMA {schema}")


@pytest.fixture(scope="module")
def _core(request):
    ensure("core")
    chapter = chapter_of(request)
    _reset_schema(CORE_DSN, chapter)
    empty_prefix(chapter)
    return chapter


@pytest.fixture
def pg(_core):
    with psycopg.connect(CORE_DSN, autocommit=True) as conn:
        conn.execute(f"SET search_path TO {_core}, public")
        yield conn


def duckdb_connection() -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect()
    conn.execute("INSTALL httpfs; LOAD httpfs")
    conn.execute(
        f"CREATE SECRET koans_s3 (TYPE s3, KEY_ID '{S3_KEY}', SECRET '{S3_SECRET}', "
        f"ENDPOINT '{S3_ENDPOINT}', URL_STYLE 'path', USE_SSL false, REGION 'us-east-1')"
    )
    return conn


@pytest.fixture
def duck(_core):
    conn = duckdb_connection()
    yield conn
    conn.close()


@pytest.fixture
def lake(_core) -> str:
    return f"s3://{BUCKET}/{_core}"


@pytest.fixture(scope="module")
def _catalog(_core):
    ensure("catalog")
    purge_namespace(_core)
    conn = attach_catalog()
    conn.execute(f"CREATE SCHEMA IF NOT EXISTS cat.{_core}")
    conn.close()
    return _core


def attach_catalog() -> duckdb.DuckDBPyConnection:
    """DuckDB with the Lakekeeper catalog attached as cat."""
    conn = duckdb_connection()
    conn.execute("INSTALL iceberg; LOAD iceberg")
    # With the metadata log on, DuckDB compares its transaction start with the
    # table's last-updated-ms, and a Docker clock running ahead makes it rebuild
    # the table from metadata-log and fail.
    conn.execute("SET iceberg_use_metadata_log = false")
    # Lakekeeper would hand out its in-network S3 address, which the host cannot
    # resolve, so DuckDB uses its own secret instead of delegated credentials.
    conn.execute(
        f"ATTACH '{WAREHOUSE}' AS cat (TYPE iceberg, ENDPOINT '{CATALOG_URL}', "
        "AUTHORIZATION_TYPE 'none', ACCESS_DELEGATION_MODE 'none')"
    )
    return conn


@pytest.fixture
def catalog(_catalog):
    conn = attach_catalog()
    yield conn
    conn.close()


@pytest.fixture(scope="module")
def _lake_core(request):
    ensure("lake")
    chapter = chapter_of(request)
    _reset_schema(LAKE_DSN, chapter)
    empty_prefix(f"pg_lake/postgres/{chapter}")
    return chapter


@pytest.fixture
def lake_pg(_lake_core):
    with psycopg.connect(LAKE_DSN, autocommit=True) as conn:
        conn.execute(f"SET search_path TO {_lake_core}, public")
        yield conn
