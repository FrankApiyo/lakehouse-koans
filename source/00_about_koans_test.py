"""How a koan works.

Every file in koans/ is a list of small tests, and each one has a blank, written __.
Replace the blank with whatever makes the assertion true, save, and run again.
The runner stops at the first failure. It prints the file and line to look at,
and the koan's docstring, which we call the meditation.

There are two kinds of blank. A plain __ stands for a value: a number, a
string, a list. A __() on a line of its own stands for code you write, often a
SQL statement. The meditation says what the code must do. Until you replace
it, the code raises NotImplementedError, and the footer points straight at it.

The koans talk to a real stack in Docker: Postgres with DuckDB inside it, an S3
bucket, and later an Iceberg catalog and pg_lake. The first koan that needs a
service starts it, so the first run takes a while. Every chapter works in its own
Postgres schema and its own folder in the bucket, both named after the chapter
(c00, c01 ...). They are emptied each time the chapter starts, so you can run a
chapter as often as you like.

Each chapter starts with a lesson like this one. The lessons page,
lessons/index.html, gathers every lesson in one place, with pictures. Open it
beside your editor.

Read more:
https://docs.docker.com/compose/how-tos/profiles/
https://docs.pytest.org/en/stable/how-to/assert.html
"""

from conftest import __


def test_a_koan_has_a_blank():
    """Replace __ with whatever makes the assertion true, save, run again."""
    assert 1 + 1 == _a(2)


def test_a_blank_equals_nothing():
    """An unfilled blank is never equal to anything, not even to another blank."""
    assert (__ == __) is _a(False)


def test_postgres_answers(pg):
    """pg is a connection to Postgres. What does it return for SELECT 6 * 7?"""
    (answer,) = pg.execute("SELECT 6 * 7").fetchone()
    assert answer == _a(42)


def test_each_chapter_has_its_own_schema(pg):
    """The search_path starts with the chapter's schema. This chapter is 00."""
    (schema,) = pg.execute("SELECT current_schema()").fetchone()
    assert schema == _a("c00")


def test_duckdb_runs_inside_postgres(pg):
    """pg_duckdb is an extension. Which version does Postgres report? Look at the lesson's stack
    picture if you need a hint."""
    (version,) = pg.execute(
        "SELECT extversion FROM pg_extension WHERE extname = 'pg_duckdb'"
    ).fetchone()
    assert version == _a("1.2.3")


def count_rows(pg, table):
    # >>> answer
    return pg.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    # <<<


def test_a_called_blank_is_code_you_write(pg):
    """Implement count_rows above. Replace the whole __() line with a query that returns the
    number of rows in the table, as an int: pg.execute(...).fetchone()[0]."""
    pg.execute("CREATE TABLE greetings AS SELECT 'hello' AS word FROM generate_series(1, 3)")
    assert count_rows(pg, "greetings") == 3


def test_the_bucket_holds_what_you_write(duck, lake):
    """duck is DuckDB on your machine. It writes a file to the chapter's folder in the bucket and
    reads it back. How many rows come back?"""
    duck.execute(f"COPY (SELECT * FROM range(5)) TO '{lake}/five.parquet'")
    (rows,) = duck.execute(f"SELECT count(*) FROM '{lake}/five.parquet'").fetchone()
    assert rows == _a(5)


def test_you_can_always_start_over():
    """git checkout -- koans/ restores every blank. Repetition is the point."""
    assert len("__") == _a(2)
