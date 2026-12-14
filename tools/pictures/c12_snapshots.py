"""Chapter 12: snapshots, time travel, field ids, partition evolution and rollback."""

from diagrams import (
    FILL_GREEN,
    FILL_GREY,
    FILL_ORANGE,
    FILL_RED,
    FILL_YELLOW,
    GREEN,
    INK,
    MUTED,
    ORANGE,
    RED,
    Svg,
)


def _snapshot(s, x, y, seq, rows, fill=FILL_ORANGE, stroke=ORANGE, sub="append"):
    s.rect(x, y, 150, 62, fill=fill, stroke=stroke)
    s.text(x + 75, y + 20, f"snapshot {seq}", size=13, mono=True)
    s.text(x + 75, y + 38, rows, size=11, mono=True)
    s.text(x + 75, y + 54, sub, size=10, fill=MUTED)


def _main(s, x, y, label="main"):
    s.box(x, y, 110, 34, label, fill=FILL_GREEN, stroke=GREEN, size=12)


def time_travel():
    s = Svg(
        820,
        430,
        "Three inserts make three snapshots, each pointing at its parent. The main pointer names "
        "the current one. Time travel reads an older snapshot by id or by timestamp",
    )
    s.text(20, 30, "Every commit is a snapshot", size=13, anchor="start", weight="bold")
    xs = (40, 300, 560)
    trips = ("1 Nairobi", "+ 2 Kisumu", "+ 3 Mombasa")
    for seq, (x, rows) in enumerate(zip(xs, trips), 1):
        _snapshot(s, x, 70, seq, rows)
    s.line(296, 101, 194, 101, stroke=MUTED)
    s.line(556, 101, 454, 101, stroke=MUTED)
    s.text(245, 93, "parent", size=10, fill=MUTED)
    s.text(505, 93, "parent", size=10, fill=MUTED)
    _main(s, 580, 172)
    s.line(635, 172, 635, 136, stroke=GREEN)
    s.text(700, 194, "current", size=11, anchor="start", fill=MUTED)
    s.text(20, 192, "CREATE TABLE made no snapshot", size=11, anchor="start", fill=MUTED)

    s.line(20, 230, 800, 230, stroke=MUTED, arrow=True, width=1)
    s.text(800, 248, "time", size=11, anchor="end", fill=MUTED)
    for x, label in ((115, "t1"), (375, "t2"), (635, "t3")):
        s.line(x, 224, x, 236, stroke=INK, arrow=False)
        s.text(x, 248, label, size=11, mono=True)

    s.text(20, 290, "Reading the past", size=13, anchor="start", weight="bold")
    s.note(20, 304, 380, [
        (("AT (VERSION => <snapshot 1 id>)", INK),),
        (("-> 1 Nairobi", GREEN),),
    ])
    s.note(420, 304, 380, [
        (("AT (TIMESTAMP => t2)", INK),),
        (("-> 1, 2       last snapshot at or before t2", GREEN),),
        (("AT (TIMESTAMP => t2 - 1 ms)  -> 1", INK),),
        (("AT (TIMESTAMP => t1 - 1 ms)  -> error", RED),),
    ])
    s.text(20, 410, "Old snapshots stay in the metadata until they are expired (chapter 13).",
           size=12, anchor="start", fill=MUTED)
    return s


def field_ids():
    s = Svg(
        820,
        440,
        "The data files store columns by field id. Schemas map names to ids. A rename changes "
        "only the name; a column dropped and added again gets a new id, so the old values stay "
        "hidden",
    )
    s.text(20, 30, "Data files, never rewritten", size=13, anchor="start", weight="bold")
    s.rect(20, 44, 250, 120, fill=FILL_ORANGE, stroke=ORANGE)
    s.text(36, 66, "trip file (Parquet)", size=12, anchor="start", mono=True)
    s.text(36, 92, "field 1: 1, 2, 3", size=12, anchor="start", mono=True)
    s.text(36, 114, "field 2: Nairobi, Kisumu,", size=12, anchor="start", mono=True)
    s.text(36, 132, "         Mombasa", size=12, anchor="start", mono=True)
    s.text(36, 154, "same paths after every ALTER", size=10, anchor="start", fill=MUTED)

    s.text(320, 30, "Schemas in the metadata, one per change", size=13, anchor="start",
           weight="bold")
    steps = (
        ("schema 0", (("1 id   2 city", INK),), "CREATE TABLE"),
        ("schema 1", (("1 id   ", INK), ("2 town", GREEN)), "RENAME city TO town"),
        ("schema 2", (("1 id", INK),), "DROP COLUMN town"),
        ("schema 3", (("1 id   ", INK), ("3 city", RED)), "ADD COLUMN city"),
    )
    for row, (name, columns, change) in enumerate(steps):
        y = 44 + row * 58
        s.rect(320, y, 480, 46, fill=FILL_GREEN, stroke=GREEN)
        s.text(336, y + 20, name, size=12, anchor="start", mono=True, weight="bold")
        s.spans(430, y + 20, columns, size=12, anchor="start", mono=True)
        s.text(336, y + 38, change, size=10, anchor="start", fill=MUTED)
    s.line(274, 120, 316, 90, stroke=ORANGE)

    s.text(20, 300, "What a reader sees", size=13, anchor="start", weight="bold")
    s.note(20, 314, 780, [
        (("snapshot 1 with schema 0      ", INK), ("id, city  ->  Nairobi ...", GREEN)),
        (("current, after the rename      ", INK),
         ("id, town  ->  Nairobi ...   field 2 again", GREEN)),
        (("current, after drop and add    ", INK),
         ("id, city  ->  NULL, NULL, NULL   field 3 is new", RED)),
        (("schema changes write a metadata file, not a snapshot", MUTED),),
    ])
    return s


def partitions():
    s = Svg(
        820,
        340,
        "The partition spec changes from month(day) to month(day) and vendor. Old files keep "
        "spec 0 and their folders; new files use spec 1; one query reads both",
    )
    s.text(20, 30, "spec 0: month(day)", size=13, anchor="start", weight="bold")
    for row, (folder, value) in enumerate(
        (("day_month=2026-01/", "672: 2 rides"), ("day_month=2026-02/", "673: 1 ride"))
    ):
        y = 46 + row * 54
        s.box(20, y, 300, 42, folder, fill=FILL_ORANGE, stroke=ORANGE, size=12, sub=value)

    s.text(420, 30, "spec 1: month(day), vendor", size=13, anchor="start", weight="bold")
    for row, folder in enumerate(("day_month=2026-03/vendor=a/", "day_month=2026-03/vendor=b/")):
        y = 46 + row * 54
        s.box(420, y, 380, 42, folder, fill=FILL_ORANGE, stroke=ORANGE, size=12, sub="1 ride")

    s.box(260, 200, 300, 44, "WHERE vendor = 'a'", fill=FILL_GREY, size=12,
          sub="reads both layouts: 3 rides")
    s.line(330, 196, 250, 150, stroke=INK)
    s.line(490, 196, 570, 150, stroke=INK)
    s.text(20, 290, "672 = months from 1970-01 to 2026-01. SET PARTITIONED BY rewrites no file.",
           size=12, anchor="start", fill=MUTED)
    s.text(20, 312, "Each file records its spec id, so a reader knows how its partition value "
           "was made.", size=12, anchor="start", fill=MUTED)
    return s


def rollback():
    s = Svg(
        820,
        520,
        "A rollback moves the main pointer back to snapshot 1 and keeps snapshot 2. The newest "
        "snapshot is no longer the current one. The next insert starts a new line from snapshot 1",
    )
    s.text(20, 30, "Before: a bad insert", size=13, anchor="start", weight="bold")
    _snapshot(s, 40, 46, 1, "10 rows")
    _snapshot(s, 300, 46, 2, "11 rows: -1", fill=FILL_RED, stroke=RED)
    s.line(296, 77, 194, 77, stroke=MUTED)
    _main(s, 540, 60)
    s.line(536, 77, 454, 77, stroke=GREEN)

    s.text(20, 160, "After iceberg_rollback_to_snapshot(..., snapshot 1)", size=13,
           anchor="start", weight="bold")
    _snapshot(s, 40, 176, 1, "10 rows")
    _snapshot(s, 300, 176, 2, "11 rows: -1", fill=FILL_RED, stroke=RED, sub="newest, not current")
    s.line(296, 207, 194, 207, stroke=MUTED)
    _main(s, 60, 262)
    s.line(115, 262, 115, 242, stroke=GREEN)
    s.note(500, 176, 300, [
        (("SELECT count(*)  -> 10", GREEN),),
        (("newest by sequence -> 11", RED),),
        (("DuckDB 2.0.1 follows main", MUTED),),
    ])

    s.text(20, 336, "Then one more insert", size=13, anchor="start", weight="bold")
    _snapshot(s, 40, 352, 1, "10 rows")
    _snapshot(s, 300, 352, 2, "11 rows: -1", fill=FILL_RED, stroke=RED, sub="in no line")
    _snapshot(s, 300, 428, 3, "+ 10", sub="parent: snapshot 1")
    s.line(296, 383, 194, 383, stroke=MUTED)
    s.line(296, 459, 194, 398, stroke=MUTED)
    _main(s, 540, 442)
    s.line(536, 459, 454, 459, stroke=GREEN)
    s.spans(500, 380, (("lineage(main) = ", INK), ("[3, 1]", GREEN)), size=13, anchor="start",
            mono=True)
    s.text(20, 510, "Nothing was copied or deleted. Only the pointer moved.", size=12,
           anchor="start", fill=MUTED)
    return s


PICTURES = (
    (
        "12_time_travel.svg",
        "Each commit adds a snapshot that points at its parent. main names the current one; time "
        "travel names an older one by id or by time.",
        time_travel,
    ),
    (
        "12_field_ids.svg",
        "Schema changes rewrite no data. Readers match columns by field id, so a rename keeps the "
        "values and a re-added column starts empty.",
        field_ids,
    ),
    (
        "12_partition_evolution.svg",
        "A new partition spec applies to new files only. Old files keep their spec, and queries "
        "read both.",
        partitions,
    ),
    (
        "12_rollback.svg",
        "A rollback moves main and keeps every snapshot, so the newest snapshot and the current "
        "snapshot can differ.",
        rollback,
    ),
)
