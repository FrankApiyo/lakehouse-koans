"""Rows, pages and bloat.

Postgres keeps a table in a heap: a file of 8 kB pages. A page starts with
line pointers, one per tuple, and fills with tuples from its end. A row's
ctid is its address: (page, line pointer).

Postgres uses MVCC, multiversion concurrency control, so readers never wait
for writers. An UPDATE does not change a tuple in place. It writes a new
version and puts its transaction id in the old version's xmax. The new
version carries the same id in xmin. A DELETE only sets xmax. Old versions
stay on the page until no transaction can still see them. Then they are dead
tuples. An update that changes no indexed column and fits on the same page
is a HOT update: the index keeps pointing at the old line pointer.

VACUUM removes dead tuples and marks their space free for new rows, in the
same file. It gives pages back to the operating system only from the end of
the file. VACUUM FULL writes a new, compact file, and locks the table while
it runs. So deleting the oldest rows of a big table does not make it
smaller. Chapter 03 shows the cheap way out: keep old rows in their own
partition and drop it.

pg_relation_size counts the heap. Indexes are separate files, and so is
TOAST, which holds values too big for a page in chunks of about 2 kB.
pg_total_relation_size adds them all. pageinspect shows a raw page.

Read more:
https://www.postgresql.org/docs/18/storage-page-layout.html
https://www.postgresql.org/docs/18/mvcc-intro.html
https://www.postgresql.org/docs/18/routine-vacuuming.html#VACUUM-FOR-SPACE-RECOVERY
https://www.postgresql.org/docs/18/storage-toast.html
"""

import pytest

from conftest import __


@pytest.fixture
def raw_pages(pg):
    """pageinspect reads raw pages. It lives in public, so resetting a chapter keeps it."""
    pg.execute("CREATE EXTENSION IF NOT EXISTS pageinspect SCHEMA public")
    return pg


def line_pointers(pg, table):
    """Each line pointer on page 0: (lp, lp_flags, xmin, xmax, ctid). xmin is None once the tuple
    behind a pointer is gone."""
    return pg.execute(
        "SELECT lp, lp_flags, t_xmin::text, t_xmax::text, t_ctid::text "
        f"FROM heap_page_items(get_raw_page('{table}', 0)) ORDER BY lp"
    ).fetchall()


def make_small(pg, table):
    pg.execute(
        f"CREATE TABLE {table} (id int PRIMARY KEY, name text) WITH (autovacuum_enabled = false)"
    )
    pg.execute(f"INSERT INTO {table} VALUES (1, 'ada'), (2, 'bo'), (3, 'cy')")


def make_sized(pg, table):
    """1,000 rows of the same width. Autovacuum stays off so nothing changes behind the koan."""
    pg.execute(
        f"CREATE TABLE {table} (id int, pad char(100)) WITH (autovacuum_enabled = false)"
    )
    pg.execute(f"INSERT INTO {table} SELECT i, 'x' FROM generate_series(1, 1000) i")


def dead_tuples(pg, table):
    """Statistics reach pg_stat_user_tables a little later. Forcing a flush makes them current."""
    pg.execute("SELECT pg_stat_force_next_flush()")
    return pg.execute(
        "SELECT n_dead_tup FROM pg_stat_user_tables WHERE relid = %s::regclass", [table]
    ).fetchone()[0]


def vacuum(pg, table):
    """VACUUM sets n_dead_tup, and this session's unflushed counts would land on top of it."""
    pg.execute("SELECT pg_stat_force_next_flush()")
    pg.execute(f"VACUUM {table}")


def test_a_page_is_eight_kilobytes(pg):
    """Every table, index and TOAST file is cut into pages of one size. How many bytes is one?"""
    (size,) = pg.execute("SELECT current_setting('block_size')::int").fetchone()
    assert size == _a(8192)


def test_a_row_has_an_address(pg):
    """ctid is a row's address: (page, line pointer). Three rows go into an empty table. Where
    does cy live?"""
    make_small(pg, "friends")
    (address,) = pg.execute("SELECT ctid::text FROM friends WHERE name = 'cy'").fetchone()
    assert address == _a("(0,3)")


def pages_of(pg, table):
    # >>> answer
    return pg.execute(
        "SELECT pg_relation_size(%s) / current_setting('block_size')::int", [table]
    ).fetchone()[0]
    # <<<


def test_a_page_fills_up(pg):
    """Implement pages_of above. Divide pg_relation_size(table), the heap's size in bytes, by
    the block_size setting, and return the number of pages as an int. Then count the rows that
    landed on page 0: the first number of their ctid."""
    make_sized(pg, "sized")
    (on_first_page,) = pg.execute(
        "SELECT count(*) FROM sized WHERE (ctid::text::point)[0] = 0"
    ).fetchone()
    assert pages_of(pg, "sized") == 18
    assert on_first_page == _a(58)


def test_an_update_writes_a_new_version(pg):
    """MVCC: an UPDATE writes a new version of the row. Where does ada live now, and how many
    rows does the table hold?"""
    make_small(pg, "renamed")
    pg.execute("UPDATE renamed SET name = 'ADA' WHERE id = 1")
    (address,) = pg.execute("SELECT ctid::text FROM renamed WHERE id = 1").fetchone()
    (rows,) = pg.execute("SELECT count(*) FROM renamed").fetchone()
    assert address == _a("(0,4)")
    assert rows == _a(3)


def test_the_old_version_stays_on_the_page(raw_pages):
    """A query sees three rows. pageinspect sees every line pointer on the page. How many?"""
    make_small(raw_pages, "versions")
    raw_pages.execute("UPDATE versions SET name = 'ADA' WHERE id = 1")
    assert len(line_pointers(raw_pages, "versions")) == _a(4)


def test_xmax_links_old_to_new(raw_pages):
    """The old version's xmax is the id of the transaction that replaced it. Is it the new
    version's xmin? And where does the old version's ctid point?"""
    make_small(raw_pages, "linked")
    raw_pages.execute("UPDATE linked SET name = 'ADA' WHERE id = 1")
    old, *_, new = line_pointers(raw_pages, "linked")
    _, _, _, old_xmax, old_points_to = old
    _, _, new_xmin, _, _ = new
    assert (old_xmax == new_xmin) is _a(True)
    assert old_points_to == _a("(0,4)")


def test_vacuum_leaves_a_redirect(raw_pages):
    """The update was HOT, so the primary key index still points at line pointer 1. VACUUM
    removes the old tuple but keeps pointer 1 as a redirect to 4. lp_flags: 0 unused, 1 normal,
    2 redirect, 3 dead. What are the flags of pointers 1 to 4, and how many still have a tuple?"""
    make_small(raw_pages, "redirected")
    raw_pages.execute("UPDATE redirected SET name = 'ADA' WHERE id = 1")
    raw_pages.execute("VACUUM redirected")
    pointers = line_pointers(raw_pages, "redirected")
    flags = [lp_flags for _, lp_flags, *_ in pointers]
    with_tuple = sum(1 for _, _, xmin, *_ in pointers if xmin is not None)
    assert flags == _a([2, 1, 1, 1])
    assert with_tuple == _a(3)


def test_delete_leaves_dead_tuples(pg):
    """Delete the oldest half of 1,000 rows. How many dead tuples, and how many pages now?"""
    make_sized(pg, "pruned")
    pg.execute("DELETE FROM pruned WHERE id <= 500")
    assert dead_tuples(pg, "pruned") == _a(500)
    assert pages_of(pg, "pruned") == _a(18)


def test_without_vacuum_new_rows_need_new_pages(pg):
    """Delete the oldest half, then insert 500 new rows. Nobody ran VACUUM, so no page is marked
    as having free space. How many pages now?"""
    make_sized(pg, "swollen")
    pg.execute("DELETE FROM swollen WHERE id <= 500")
    pg.execute("INSERT INTO swollen SELECT i, 'x' FROM generate_series(1001, 1500) i")
    assert pages_of(pg, "swollen") == _a(26)


def test_vacuum_makes_room_but_keeps_the_file(pg):
    """The same delete, then VACUUM, then the same 500 new rows. How many dead tuples after
    VACUUM, and how many pages before and after the insert?"""
    make_sized(pg, "reused")
    pg.execute("DELETE FROM reused WHERE id <= 500")
    vacuum(pg, "reused")
    after_vacuum = pages_of(pg, "reused")
    pg.execute("INSERT INTO reused SELECT i, 'x' FROM generate_series(1001, 1500) i")
    assert dead_tuples(pg, "reused") == _a(0)
    assert (after_vacuum, pages_of(pg, "reused")) == _a((18, 18))


def test_vacuum_full_writes_a_new_file(pg):
    """VACUUM FULL copies the live rows into a new file and drops the old one. How many pages
    hold the 500 rows left, and is the file the same one?"""
    make_sized(pg, "compacted")
    pg.execute("DELETE FROM compacted WHERE id <= 500")
    (before,) = pg.execute("SELECT pg_relation_filenode('compacted')").fetchone()
    pg.execute("VACUUM FULL compacted")
    (after,) = pg.execute("SELECT pg_relation_filenode('compacted')").fetchone()
    assert pages_of(pg, "compacted") == _a(9)
    assert (before == after) is _a(False)


def test_an_index_is_its_own_file(pg):
    """An index on id for 1,000 rows. How many pages does it take? pg_table_size is the heap plus
    its TOAST table and the maps beside it. Is the total the heap plus the index alone?"""
    make_sized(pg, "indexed")
    pg.execute("CREATE INDEX indexed_id ON indexed (id)")
    heap, table, indexes, total = pg.execute(
        "SELECT pg_relation_size('indexed'), pg_table_size('indexed'), "
        "pg_indexes_size('indexed'), pg_total_relation_size('indexed')"
    ).fetchone()
    assert pages_of(pg, "indexed_id") == _a(5)
    assert total == table + indexes
    assert (total == heap + indexes) is _a(False)


def test_toast_holds_big_values(pg):
    """A 6,400-byte text value does not fit in a heap tuple. STORAGE EXTERNAL turns compression
    off, so the size stays known. How many heap pages, and how many TOAST chunks of up to 1,996
    bytes?"""
    pg.execute("CREATE TABLE notes (id int, body text) WITH (autovacuum_enabled = false)")
    pg.execute("ALTER TABLE notes ALTER COLUMN body SET STORAGE EXTERNAL")
    pg.execute(
        "INSERT INTO notes SELECT 1, string_agg(md5(i::text), '') FROM generate_series(1, 200) i"
    )
    (toast,) = pg.execute(
        "SELECT reltoastrelid::regclass::text FROM pg_class WHERE oid = 'notes'::regclass"
    ).fetchone()
    (chunks,) = pg.execute(f"SELECT count(*) FROM {toast}").fetchone()
    assert pages_of(pg, "notes") == _a(1)
    assert chunks == _a(4)
