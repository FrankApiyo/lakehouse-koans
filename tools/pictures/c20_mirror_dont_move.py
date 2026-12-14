"""Chapter 20: move (chapter 19) against mirror, side by side."""

from diagrams import (
    BLUE,
    FILL_BLUE,
    FILL_GREEN,
    FILL_GREY,
    FILL_ORANGE,
    FILL_PURPLE,
    GREEN,
    INK,
    MUTED,
    ORANGE,
    PURPLE,
    RED,
    Svg,
)

WHITE = "#ffffff"
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun")


def strip(s, x, y, label, first, last, fill, stroke, below=False):
    """A row of month cells from MONTHS[first] to MONTHS[last - 1], labelled above or below."""
    s.text(x, y + 50 if below else y - 8, label, size=11, anchor="start", mono=True, fill=stroke)
    for index, month in enumerate(MONTHS):
        cell_x = x + 60 * index
        inside = first <= index < last
        s.rect(cell_x, y, 54, 34, fill=fill if inside else WHITE,
               stroke=stroke if inside else MUTED, dashed=not inside, width=1)
        s.text(cell_x + 27, y + 22, month, size=11, mono=True, fill=INK if inside else MUTED)


def side(s, x, title, subtitle):
    s.rect(x, 20, 400, 490, fill=WHITE, stroke=MUTED)
    s.text(x + 16, 44, title, size=14, anchor="start", weight="bold")
    s.text(x + 16, 62, subtitle, size=11, anchor="start", fill=MUTED)


def move_vs_mirror():
    s = Svg(
        860,
        620,
        "Left, move (chapter 19): the heap holds April to June, the Iceberg archive January to "
        "March, each row in one place. A late row waits in the default partition; queries over "
        "both need UNION ALL; an old row is changed in Iceberg. Right, mirror: the heap holds "
        "April to June after January to March were dropped, the Iceberg copy holds January to "
        "June, so recent rows are stored twice. pg_incremental copies new ids on each run; an "
        "UPDATE or DELETE in the heap does not reach the copy; reports read the copy alone. "
        "Below: other mirrors that use logical replication",
    )
    side(s, 20, "Move", "c19: INSERT, DROP, COMMIT per partition")
    strip(s, 40, 100, "heap: tiered", 3, 6, FILL_BLUE, BLUE)
    strip(s, 40, 170, "Iceberg: tiered_archive", 0, 3, FILL_ORANGE, ORANGE, below=True)
    for index in range(3):
        cell_x = 40 + 60 * index + 27
        s.line(cell_x, 136, cell_x, 166, stroke=PURPLE)
    s.text(280, 154, "moved, then dropped", size=10, anchor="start", fill=PURPLE)
    s.note(
        40,
        236,
        360,
        [
            (("each row in one place", GREEN),),
            (("late row  → default → next run", INK),),
            (("report    → UNION ALL; Postgres groups", INK),),
            (("fix 2026-01 row → UPDATE tiered_archive", INK),),
            (("fresh: archive changes only at a run", MUTED),),
        ],
        fill=FILL_GREY,
    )

    side(s, 440, "Mirror", "c20: pg_incremental copies every new id")
    strip(s, 460, 100, "heap: twice", 3, 6, FILL_BLUE, BLUE)
    strip(s, 460, 170, "Iceberg: twice_lake", 0, 6, FILL_ORANGE, ORANGE, below=True)
    for index in range(3, 6):
        cell_x = 460 + 60 * index + 27
        s.line(cell_x, 136, cell_x, 166, stroke=PURPLE)
    s.text(650, 154, "copied by id", size=10, anchor="end", fill=PURPLE)
    s.note(
        460,
        236,
        360,
        [
            (("Apr to Jun stored twice", RED),),
            (("late row  → its id is new → copied", INK),),
            (("report    → the copy alone, all DuckDB", INK),),
            (("UPDATE/DELETE in heap → copy unchanged", RED),),
            (("fresh: copy lags until the next run", MUTED),),
        ],
        fill=FILL_GREY,
    )

    s.note(
        40,
        340,
        360,
        [
            (("CALL c19.archive_tiered(cutoff)", INK),),
            (("  cron: 0 3 1 * *", BLUE),),
            (("partition dropped after its copy", INK),),
            (("  commits in the same transaction", GREEN),),
        ],
        fill=FILL_GREEN,
    )
    s.note(
        460,
        340,
        360,
        [
            (("incremental.execute_pipeline(name)", INK),),
            (("  cron: * * * * * by default", BLUE),),
            (("drop a partition once its newest id", INK),),
            (("  <= last_processed_sequence_number", GREEN),),
        ],
        fill=FILL_GREEN,
    )
    s.text(220, 460, "Postgres stays small:", size=12, fill=BLUE)
    s.text(220, 480, "old months leave the heap", size=12)
    s.text(640, 460, "Postgres stays small too,", size=12, fill=BLUE)
    s.text(640, 480, "and the bucket holds everything", size=12)

    s.text(20, 540, "Other mirrors, through logical replication (chapter 15):", size=13,
           anchor="start", weight="bold")
    others = (
        ("pg_mooncake 0.3", "Iceberg, local files", FILL_PURPLE, PURPLE),
        ("OLake, streambed", "CDC programs → Iceberg", FILL_ORANGE, ORANGE),
        ("supabase/etl", "→ DuckLake, BigQuery …", FILL_GREY, MUTED),
    )
    for index, (name, sub, fill, stroke) in enumerate(others):
        s.box(20 + 280 * index, 556, 260, 48, name, fill=fill, stroke=stroke, size=12, sub=sub)
    return s


PICTURES = (
    (
        "20_move_vs_mirror.svg",
        "Moving keeps one copy of each row and needs a UNION ALL to see everything. Mirroring "
        "keeps a full Iceberg copy that reports read alone, at the price of double storage for "
        "recent rows and a copy that misses updates and deletes.",
        move_vs_mirror,
    ),
)
