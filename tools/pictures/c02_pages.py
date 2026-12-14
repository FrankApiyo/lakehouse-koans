"""Chapter 02: a heap page through an UPDATE and a VACUUM, bloat in pages, and what each size
function counts."""

from diagrams import (
    BLUE,
    FILL_BLUE,
    FILL_GREY,
    FILL_RED,
    FILL_YELLOW,
    INK,
    MUTED,
    RED,
    Svg,
)

PAGE_X = 150
PAGE_W = 650
TUPLE_W = 120

LIVE = ("live", FILL_BLUE, BLUE)
DEAD = ("dead", FILL_RED, RED)


def _page(s, y, label, pointers, tuples):
    """pointers: (text, fill). tuples: (slot from the end, name, sub, style)."""
    s.text(20, y + 56, label, size=12, anchor="start", weight="bold")
    s.rect(PAGE_X, y, PAGE_W, 112, fill="#ffffff", stroke=BLUE)
    s.box(PAGE_X + 8, y + 8, 64, 30, "header", fill=FILL_GREY, size=11)
    for index, (text, fill) in enumerate(pointers):
        s.box(PAGE_X + 80 + index * 74, y + 8, 68, 30, text, fill=fill, size=11)
    for slot, name, sub, (_, fill, stroke) in tuples:
        x = PAGE_X + PAGE_W - 8 - (slot + 1) * (TUPLE_W + 6) + 6
        s.box(x, y + 50, TUPLE_W, 44, name, fill=fill, stroke=stroke, size=12, sub=sub)


def heap_page():
    s = Svg(
        820,
        470,
        "One 8 kB page in three states. Line pointers grow from the front, tuples from the end. "
        "An UPDATE adds a new tuple and marks the old one; VACUUM removes the old tuple and turns "
        "its pointer into a redirect",
    )
    s.text(PAGE_X + 8, 26, "line pointers grow this way ->", size=11, fill=MUTED, anchor="start")
    s.text(PAGE_X + PAGE_W, 26, "<- tuples fill from the end", size=11, fill=MUTED, anchor="end")
    rows = (("lp 1", FILL_BLUE), ("lp 2", FILL_BLUE), ("lp 3", FILL_BLUE))
    _page(
        s, 40, "INSERT x3", rows,
        ((0, "1 ada", "xmin T1", LIVE), (1, "2 bo", "xmin T1", LIVE), (2, "3 cy", "xmin T1", LIVE)),
    )
    _page(
        s, 180, "UPDATE id 1", (*rows, ("lp 4", FILL_BLUE)),
        (
            (0, "1 ada", "xmin T1 xmax T2", DEAD),
            (1, "2 bo", "xmin T1", LIVE),
            (2, "3 cy", "xmin T1", LIVE),
            (3, "1 ADA", "xmin T2", LIVE),
        ),
    )
    s.text(PAGE_X + 8, 286, "old t_ctid -> (0,4)", size=11, fill=RED, anchor="start", mono=True)
    _page(
        s, 320, "VACUUM", (("1 -> 4", FILL_YELLOW), *rows[1:], ("lp 4", FILL_BLUE)),
        ((1, "2 bo", "xmin T1", LIVE), (2, "3 cy", "xmin T1", LIVE), (3, "1 ADA", "xmin T2", LIVE)),
    )
    s.text(PAGE_X + PAGE_W - 68, 396, "free space", size=11, fill=MUTED)
    s.text(410, 456, "T1, T2: transaction ids. Blue live, red dead, yellow a redirect.",
           size=11, fill=MUTED)
    return s


BLOAT_ROWS = (
    ("1,000 rows", "18 pages", 18 * "L"),
    ("DELETE oldest 500", "18 pages", 9 * "D" + 9 * "L"),
    ("+500, no VACUUM", "26 pages", 9 * "D" + 9 * "L" + 8 * "N"),
    ("VACUUM, then +500", "18 pages", 9 * "N" + 9 * "L"),
    ("VACUUM FULL", "9 pages", 9 * "L"),
)
SQUARE = {"L": (FILL_BLUE, BLUE), "D": (FILL_RED, RED), "N": (FILL_YELLOW, INK)}


def bloat():
    s = Svg(
        820,
        360,
        "The same table in pages after each step of the bloat koans: deleting leaves dead pages, "
        "inserting without VACUUM grows the file, VACUUM lets new rows reuse pages, and "
        "VACUUM FULL writes a smaller file",
    )
    for row, (label, pages, cells) in enumerate(BLOAT_ROWS):
        y = 30 + row * 56
        s.text(20, y + 14, label, size=12, anchor="start", weight="bold")
        s.text(20, y + 30, pages, size=11, anchor="start", fill=MUTED)
        for column, kind in enumerate(cells):
            fill, stroke = SQUARE[kind]
            s.rect(180 + column * 24, y, 20, 28, fill=fill, stroke=stroke, rx=2, width=1)
    for index, (kind, text) in enumerate(
        (("L", "live rows"), ("D", "dead tuples"), ("N", "new rows"))
    ):
        fill, stroke = SQUARE[kind]
        s.rect(180 + index * 150, 316, 16, 16, fill=fill, stroke=stroke, rx=2, width=1)
        s.text(202 + index * 150, 329, text, size=12, anchor="start")
    return s


def sizes():
    s = Svg(
        820,
        250,
        "pg_relation_size is the heap alone. pg_table_size adds TOAST and the maps. "
        "pg_indexes_size is every index. pg_total_relation_size is all of it",
    )
    parts = (
        (20, 220, "heap", FILL_BLUE, BLUE, "the table's pages"),
        (250, 160, "TOAST", FILL_BLUE, BLUE, "big values, 2 kB chunks"),
        (420, 150, "FSM, VM", FILL_GREY, INK, "free space, visibility"),
        (600, 200, "indexes", FILL_YELLOW, INK, "one file each"),
    )
    for x, w, label, fill, stroke, sub in parts:
        s.box(x, 70, w, 56, label, fill=fill, stroke=stroke, sub=sub)
    _bracket(s, 20, 240, 60, "pg_relation_size", above=True)
    _bracket(s, 20, 570, 146, "pg_table_size", above=False)
    _bracket(s, 600, 800, 146, "pg_indexes_size", above=False)
    _bracket(s, 20, 800, 196, "pg_total_relation_size", above=False)
    return s


def _bracket(s, x1, x2, y, label, above):
    tick = -8 if above else 8
    s.line(x1, y, x2, y, stroke=MUTED, arrow=False)
    s.line(x1, y, x1, y - tick, stroke=MUTED, arrow=False)
    s.line(x2, y, x2, y - tick, stroke=MUTED, arrow=False)
    s.text((x1 + x2) / 2, y - 6 if above else y + 18, label, size=12, mono=True)


PICTURES = (
    (
        "02_heap_page.svg",
        "Page 0 of the table in the MVCC koans. The UPDATE writes ADA at line pointer 4 and stamps "
        "the old tuple's xmax. VACUUM frees the old tuple and keeps pointer 1 as a redirect, "
        "because the index still points there.",
        heap_page,
    ),
    (
        "02_bloat.svg",
        "The page counts from the bloat koans. DELETE frees nothing; only VACUUM FULL, or dropping "
        "a whole partition in chapter 03, gives the space back.",
        bloat,
    ),
    (
        "02_sizes.svg",
        "What each size function counts. A table is several files, not one.",
        sizes,
    ),
)
