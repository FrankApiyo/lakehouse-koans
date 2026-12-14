"""Chapter 03: partitions on a timeline, pruning, and three ways to remove a month."""

from diagrams import (
    BLUE,
    FILL_BLUE,
    FILL_GREY,
    FILL_RED,
    INK,
    MUTED,
    RED,
    Svg,
)

MONTHS = ("2026_01", "2026_02", "2026_03", "2026_04")
BOUNDS = ("Jan 1", "Feb 1", "Mar 1", "Apr 1", "May 1")


def pruning():
    s = Svg(
        820,
        330,
        "Four monthly partitions on a timeline. A query on February scans only pruned_2026_02; "
        "the other partitions and the default are pruned. A late row from December 2025 lands "
        "in the default partition.",
    )
    s.text(
        410, 32, "WHERE ts >= '2026-02-01' AND ts < '2026-03-01'", size=12, mono=True, fill=BLUE
    )
    s.line(410, 40, 410, 86, stroke=BLUE)
    for index, month in enumerate(MONTHS):
        x = 190 + 150 * index
        hit = month == "2026_02"
        s.rect(
            x, 90, 140, 60, fill=FILL_BLUE if hit else FILL_GREY, stroke=BLUE if hit else MUTED,
            dashed=not hit,
        )
        s.text(x + 70, 125, f"pruned_{month}", size=12, mono=True, fill=INK if hit else MUTED)
        s.text(x + 70, 172, "scanned" if hit else "pruned", size=11, fill=BLUE if hit else MUTED)

    s.line(40, 200, 800, 200, stroke=MUTED, arrow=True, width=1)
    for index, label in enumerate(BOUNDS):
        x = 190 + 150 * index
        s.line(x, 195, x, 205, stroke=MUTED, arrow=False, width=1)
        s.text(x, 220, label, size=11, fill=MUTED)
    s.text(800, 192, "ts", size=11, fill=MUTED, anchor="end", mono=True)

    s.circle(110, 200, 5, fill=FILL_RED, stroke=RED)
    s.text(110, 185, "2025-12-24 18:00", size=11, mono=True, fill=RED)
    s.line(110, 207, 110, 246, stroke=RED)
    s.rect(30, 250, 200, 56, fill=FILL_GREY, stroke=MUTED, dashed=True)
    s.text(130, 274, "pruned_default", size=12, mono=True, fill=MUTED)
    s.text(130, 292, "rows no other partition takes", size=10, fill=MUTED)
    s.text(240, 282, "pruned too: February is covered", size=11, fill=MUTED, anchor="start")

    s.note(
        470,
        250,
        330,
        [
            (("EXPLAIN (COSTS OFF)", MUTED),),
            (("  ->  Seq Scan on ", INK), ("pruned_2026_02", BLUE)),
        ],
    )
    return s


def _pages(s, x, y, crossed):
    for page in range(5):
        left = x + 14 + 44 * page
        s.rect(left, y, 36, 44, fill="#ffffff", stroke=BLUE, rx=2, width=1)
        if crossed:
            s.line(left + 4, y + 4, left + 32, y + 40, stroke=RED, arrow=False, width=1.2)
            s.line(left + 32, y + 4, left + 4, y + 40, stroke=RED, arrow=False, width=1.2)


def removal():
    s = Svg(
        820,
        300,
        "Three ways to remove January. DELETE leaves 744 dead tuples in five pages that stay. "
        "DROP TABLE removes the partition and its file. DETACH PARTITION keeps the rows in a "
        "table of their own.",
    )
    panels = (
        (
            "DELETE ... WHERE January",
            "deleted_2026_01",
            "crossed",
            ("744 dead tuples", "5 pages, 40,960 bytes, stay", "VACUUM must clean them"),
        ),
        (
            "DROP TABLE dropped_2026_01",
            "dropped_2026_01",
            "gone",
            ("no dead tuples", "the file is removed at once", "the rows are gone for good"),
        ),
        (
            "DETACH PARTITION",
            "detached_2026_01",
            "kept",
            ("744 rows, untouched", "the parent no longer sees them", "copy them, then DROP"),
        ),
    )
    for index, (command, table, state, lines) in enumerate(panels):
        x = 20 + 270 * index
        s.text(x + 120, 36, command, size=12, mono=True)
        gone = state == "gone"
        s.rect(
            x, 56, 240, 120, fill=FILL_GREY if gone else FILL_BLUE, stroke=MUTED if gone else BLUE,
            dashed=gone,
        )
        s.text(x + 120, 80, table, size=12, mono=True, fill=MUTED if gone else INK)
        if gone:
            s.text(x + 120, 130, "no table, no file", size=13, fill=RED)
        else:
            _pages(s, x, 104, crossed=state == "crossed")
        if state == "kept":
            s.text(x + 120, 196, "a standalone table now", size=11, fill=BLUE)
        for row, line in enumerate(lines):
            color = RED if state == "crossed" and row == 0 else INK
            s.text(x + 120, 226 + 18 * row, line, size=12, fill=color)
    return s


PICTURES = (
    (
        "03_pruning.svg",
        "A query on February scans one partition. The planner prunes the other months, and the "
        "default too, because February is fully covered. A late row from December 2025 has no "
        "partition, so it lands in the default.",
        pruning,
    ),
    (
        "03_delete_drop_detach.svg",
        "Three ways to remove January. DELETE leaves dead tuples in pages that stay until VACUUM. "
        "DROP TABLE removes the partition and its file at once. DETACH PARTITION keeps the rows "
        "in a table of their own, to copy before you drop it.",
        removal,
    ),
)
