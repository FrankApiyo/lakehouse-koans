"""Chapter 13: three ways to delete, small files and compaction, and erasing for good."""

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


def _file(s, x, y, w, label, sub, fill=FILL_ORANGE, stroke=ORANGE, dashed=False):
    s.rect(x, y, w, 46, fill=fill, stroke=stroke, dashed=dashed)
    s.text(x + w / 2, y + 20, label, size=12, mono=True)
    s.text(x + w / 2, y + 37, sub, size=10, fill=MUTED)


def three_deletes():
    s = Svg(
        820,
        420,
        "DELETE FROM people WHERE id = 7, three ways. v2 merge-on-read adds a position delete "
        "file. v3 merge-on-read adds a deletion vector in a Puffin file. Copy-on-write writes a "
        "new data file. In every case the old data file stays",
    )
    columns = (
        (20, "v2: position delete file", "merge-on-read"),
        (290, "v3: deletion vector", "merge-on-read"),
        (560, "copy-on-write", "write.delete.mode"),
    )
    for x, title, sub in columns:
        s.text(x + 120, 30, title, size=13, weight="bold")
        s.text(x + 120, 48, sub, size=11, fill=MUTED, mono=True)
        _file(s, x, 64, 240, "data.parquet", "100 rows, row 7 still in it")

    _file(s, 20, 150, 240, "-deletes.parquet", "file_path, pos = 7")
    s.line(140, 146, 140, 114, stroke=ORANGE)
    s.text(140, 228, "a 2nd DELETE adds a 2nd file", size=11, fill=MUTED)

    _file(s, 290, 150, 240, "-deletes.puffin", "bitmap {7}, names data.parquet")
    s.line(410, 146, 410, 114, stroke=ORANGE)
    s.text(410, 228, "a 2nd DELETE merges: bitmap {7, 8}", size=11, fill=MUTED)
    s.text(410, 246, "one vector per data file", size=11, fill=MUTED)

    _file(s, 560, 150, 240, "new data.parquet", "99 rows")
    s.text(680, 228, "old file dropped from the snapshot,", size=11, fill=MUTED)
    s.text(680, 246, "not from the bucket", size=11, fill=MUTED)
    s.rect(560, 64, 240, 46, fill="none", stroke=RED, dashed=True)

    s.text(20, 296, "Who pays", size=13, anchor="start", weight="bold")
    s.note(20, 310, 780, [
        (("merge-on-read: ", INK), ("cheap write; every read applies the marks", MUTED)),
        (("copy-on-write: ", INK), ("rewrites the whole file; reads stay plain", MUTED)),
        (("all three:     ", INK), ("time travel to the first snapshot still finds row 7", RED)),
    ])
    s.text(20, 400, "DuckDB 2.0.1 picks by format version and write.delete.mode.", size=12,
           anchor="start", fill=MUTED)
    return s


def small_files():
    s = Svg(
        820,
        400,
        "Ten single-row inserts leave ten tiny data files, ten snapshots and eleven metadata "
        "files. Compaction writes one file and drops the delete file from the snapshot. Expiry "
        "drops old snapshots. The old files stay in the bucket until orphans are removed",
    )
    s.text(20, 30, "Ten inserts and one delete", size=13, anchor="start", weight="bold")
    for i in range(10):
        s.rect(20 + i * 34, 46, 28, 28, fill=FILL_ORANGE, stroke=ORANGE)
        s.text(34 + i * 34, 65, "1", size=11, mono=True)
    s.rect(360, 46, 28, 28, fill=FILL_RED, stroke=RED)
    s.text(374, 65, "d", size=11, mono=True)
    s.text(20, 94, "10 data files, 1 delete file, 11 snapshots", size=11, anchor="start",
           fill=MUTED)

    s.line(410, 60, 476, 60, stroke=INK)
    s.text(443, 50, "rewrite", size=10, mono=True)
    s.box(480, 40, 130, 40, "9 rows", fill=FILL_ORANGE, stroke=ORANGE, size=12,
          sub="1 data file")
    s.text(630, 65, "report (10, 1, 1)", size=11, anchor="start", mono=True)

    s.text(20, 146, "What the bucket still holds", size=13, anchor="start", weight="bold")
    rows = (
        ("after compaction", "12 Parquet files in data/", "snapshots: 12", ORANGE),
        ("after expiry", "12 Parquet files in data/", "snapshots: 1", ORANGE),
        ("after orphan removal", "1 Parquet file in data/", "snapshots: 1", GREEN),
    )
    for row, (step, data, snaps, color) in enumerate(rows):
        y = 172 + row * 50
        s.text(20, y + 20, step, size=12, anchor="start")
        s.box(220, y, 300, 36, data, fill=FILL_ORANGE if color == ORANGE else FILL_GREEN,
              stroke=color, size=12)
        s.text(540, y + 23, snaps, size=12, anchor="start", mono=True)

    s.note(20, 330, 780, [
        (("iceberg_expire_snapshots ", INK), ("edits metadata only in DuckDB 2.0.1", MUTED)),
        (("orphan = a file no remaining snapshot lists ", INK), ("you list and delete these", MUTED)),
    ], fill=FILL_YELLOW)
    return s


def erase():
    s = Svg(
        820,
        440,
        "Four steps erase a row: delete, rewrite, expire, remove orphans. After one round the "
        "current manifest still lists the old file as DELETED with its lower bound user0@ex.com, "
        "so the round runs twice",
    )
    s.text(20, 30, "Erasing user0@ex.com for good", size=13, anchor="start", weight="bold")
    steps = (
        ("1", "DELETE", "row is marked, still in data file"),
        ("2", "rewrite", "new file without it; old file kept"),
        ("3", "expire", "old snapshots leave the metadata"),
        ("4", "remove orphans", "files no snapshot lists are deleted"),
    )
    for row, (number, name, effect) in enumerate(steps):
        y = 48 + row * 50
        s.circle(36, y + 18, 14, fill=FILL_GREEN, stroke=GREEN)
        s.text(36, y + 23, number, size=12, weight="bold")
        s.text(62, y + 23, name, size=13, anchor="start", mono=True)
        s.text(220, y + 23, effect, size=12, anchor="start", fill=MUTED)

    s.text(20, 268, "Where the address is after each round", size=13, anchor="start",
           weight="bold")
    s.box(20, 284, 230, 56, "start", fill=FILL_GREY, size=12, sub="data file + manifest")
    s.box(290, 284, 230, 56, "after round 1", fill=FILL_RED, stroke=RED, size=12,
          sub="current manifest only")
    s.box(560, 284, 240, 56, "after round 2", fill=FILL_GREEN, stroke=GREEN, size=12,
          sub="nowhere")
    s.line(254, 312, 286, 312, stroke=INK)
    s.line(524, 312, 556, 312, stroke=INK)
    s.note(290, 352, 510, [
        (("status 2 (DELETED), lower_bounds: user0@ex.com", RED),),
        (("bounds keep at most 16 characters", MUTED),),
    ])
    s.text(20, 420, "Deletes are informational in a manifest, but the bytes are still there.",
           size=12, anchor="start", fill=MUTED)
    return s


PICTURES = (
    (
        "13_three_deletes.svg",
        "A position delete file, a deletion vector, or a rewritten file. Each leaves the old data "
        "file in the bucket.",
        three_deletes,
    ),
    (
        "13_small_files.svg",
        "Compaction and expiry change what the snapshot lists. Only removing orphans changes "
        "what the bucket holds.",
        small_files,
    ),
    (
        "13_erase.svg",
        "The erase checklist, and why it runs twice: the rewrite's own manifest still records the "
        "old file's bounds.",
        erase,
    ),
)
