"""Chapter 14: DuckLake keeps its metadata in Postgres tables and only Parquet in the bucket."""

from diagrams import (
    BLUE,
    FILL_BLUE,
    FILL_GREEN,
    FILL_GREY,
    FILL_ORANGE,
    FILL_RED,
    GREEN,
    INK,
    MUTED,
    ORANGE,
    RED,
    Svg,
)

WHITE = "#ffffff"


def catalog_as_tables():
    s = Svg(
        820,
        520,
        "Left: an Iceberg table, as in chapter 10. The catalog holds one pointer, and the bucket "
        "holds four levels of files: metadata JSON, manifest lists, manifests, then data and "
        "delete files. Right: a DuckLake table. Postgres schema c14 holds the metadata as rows: "
        "ducklake_snapshot has one row per commit, ducklake_inlined_data_1_1 holds small "
        "inserts, and ducklake_data_file has one row per Parquet file. The bucket holds only "
        "the Parquet files",
    )
    s.text(205, 28, "Iceberg (chapter 10): metadata in files", size=13, weight="bold")
    s.box(20, 44, 370, 40, "catalog: one pointer", fill=FILL_GREEN, stroke=GREEN)
    s.line(205, 84, 205, 116, stroke=GREEN)
    s.rect(20, 120, 370, 360, fill=FILL_ORANGE, stroke=ORANGE)
    s.text(36, 142, "s3://lake/warehouse/<uuid>/", size=11, anchor="start", mono=True)
    levels = (
        ("metadata JSON × 4", "one per commit"),
        ("manifest lists × 3", "one per snapshot"),
        ("manifests × 3", "lists of files, with bounds"),
        ("data + delete × 3", "Parquet"),
    )
    for row, (label, sub) in enumerate(levels):
        y = 156 + row * 80
        s.box(40, y, 330, 50, label, fill=WHITE, stroke=ORANGE, size=12, sub=sub)
        if row:
            s.line(205, y - 30, 205, y - 4, stroke=ORANGE)

    s.text(615, 28, "DuckLake: metadata in Postgres tables", size=13, weight="bold")
    s.rect(430, 44, 370, 250, fill=FILL_BLUE, stroke=BLUE)
    s.text(446, 66, "Postgres, schema c14: 29 ducklake_* tables", size=11, anchor="start")
    s.note(446, 78, 338, [
        (("ducklake_snapshot", BLUE),),
        (("0  schemas_created", INK),),
        (("1  tables_created", INK),),
        (("2  tables_inserted_into", INK),),
        (("3  tables_inserted_into", INK),),
    ], fill=WHITE)
    s.note(446, 172, 338, [
        (("ducklake_inlined_data_1_1", BLUE),),
        (("rows of inserts of 10 rows or fewer", MUTED),),
    ], fill=WHITE)
    s.note(446, 222, 338, [
        (("ducklake_data_file", BLUE),),
        (("trips  100 rows  begin 2  end NULL", INK),),
        (("trips   50 rows  begin 3  end NULL", INK),),
    ], fill=WHITE)
    s.line(526, 277, 526, 400, stroke=BLUE)
    s.line(702, 277, 702, 400, stroke=BLUE)
    s.rect(430, 370, 370, 110, fill=FILL_ORANGE, stroke=ORANGE)
    s.text(446, 392, "s3://lake/c14/main/trips/", size=11, anchor="start", mono=True)
    s.box(446, 404, 160, 30, "ducklake-….parquet", fill=WHITE, stroke=ORANGE, size=10)
    s.box(622, 404, 160, 30, "ducklake-….parquet", fill=WHITE, stroke=ORANGE, size=10)
    s.text(615, 466, "only Parquet: data files and delete files", size=10, fill=MUTED)

    s.text(410, 508, "Iceberg finds the current state by reading files; DuckLake by a SQL query",
           size=11, fill=MUTED)
    return s


def tile(s, x, y, label, stroke=ORANGE, fill=WHITE, width=70):
    s.rect(x, y, width, 26, fill=fill, stroke=stroke, width=1)
    s.text(x + width / 2, y + 17, label, size=10, mono=True,
           fill=RED if stroke == RED else INK)


def inline_flush_checkpoint():
    s = Svg(
        820,
        470,
        "Top: three inserts of 2 rows each go into the Postgres table ducklake_inlined_data_1_1 "
        "and write no file. ducklake_flush_inlined_data writes the 6 rows to one Parquet file "
        "and empties the table; version 3 still shows 4 rows. Bottom: CHECKPOINT runs six "
        "steps in order: flush inlined data, expire snapshots, merge adjacent files, rewrite "
        "data files, clean up old files, delete orphaned files. Four files, three inlined rows "
        "and a stray file become one file",
    )
    s.text(150, 28, "inserts of 10 rows or fewer", size=13, weight="bold")
    s.rect(30, 44, 240, 90, fill=FILL_BLUE, stroke=BLUE)
    s.text(40, 62, "ducklake_inlined_data_1_1", size=11, anchor="start", mono=True, fill=BLUE)
    for row, text in enumerate(("rows 0, 1   snapshot 2", "rows 2, 3   snapshot 3",
                                "rows 4, 5   snapshot 4")):
        s.text(40, 84 + row * 18, text, size=11, anchor="start", mono=True)
    s.rect(30, 150, 240, 50, fill=FILL_ORANGE, stroke=ORANGE)
    s.text(150, 180, "s3://lake/c14/: no file", size=11, mono=True)

    s.line(278, 110, 332, 110)
    s.text(305, 100, "flush", size=11, mono=True)

    s.text(470, 28, "ducklake_flush_inlined_data", size=13, weight="bold", mono=True)
    s.rect(340, 44, 260, 90, fill=FILL_BLUE, stroke=BLUE)
    s.text(350, 62, "ducklake_inlined_data_1_1", size=11, anchor="start", mono=True, fill=BLUE)
    s.text(470, 102, "0 rows", size=11, mono=True, fill=MUTED)
    s.rect(340, 150, 260, 50, fill=FILL_ORANGE, stroke=ORANGE)
    tile(s, 395, 162, "1 file, 6 rows", width=150)

    s.note(620, 44, 180, [(("history is kept:", INK),), (("AT (VERSION => 3)", INK),),
                          (("still 4 rows", GREEN),)], fill=WHITE)
    s.note(620, 150, 180, [(("11 rows or more", INK),), (("go straight to a file", MUTED),)],
           fill=WHITE)

    s.text(410, 244, "CHECKPOINT runs six steps, in this order", size=13, weight="bold")
    steps = (("flush", "inlined data"), ("expire", "snapshots"), ("merge", "adjacent files"),
             ("rewrite", "data files"), ("cleanup", "old files"), ("orphans", "deleted"))
    for i, (label, sub) in enumerate(steps):
        x = 20 + i * 132
        s.box(x, 258, 116, 50, label, fill=FILL_GREY, size=12, sub=sub)
        if i:
            s.line(x - 14, 283, x - 2, 283)

    s.rect(20, 330, 380, 120, fill=FILL_ORANGE, stroke=ORANGE)
    s.text(36, 352, "before: 4 files, 3 inlined rows, a stray", size=11, anchor="start")
    for i in range(4):
        tile(s, 36 + i * 76, 366, "20 rows")
    tile(s, 36, 404, "stray", stroke=RED, fill=FILL_RED)
    s.text(116, 421, "+ 3 rows in Postgres", size=10, anchor="start", mono=True, fill=BLUE)

    s.line(406, 390, 434, 390)
    s.rect(440, 330, 360, 120, fill=FILL_ORANGE, stroke=ORANGE)
    s.text(456, 352, "after: 1 file, 0 inlined rows", size=11, anchor="start")
    tile(s, 456, 366, "83 rows", width=90)
    s.text(456, 418, "snapshots left:", size=10, anchor="start", fill=MUTED)
    s.text(456, 436, "flushed_inlined, merge_adjacent", size=10, anchor="start", mono=True)
    return s


def sorted_stats():
    s = Svg(
        820,
        250,
        "The same 20,000 shuffled ids written twice, about five files each. Shuffled, every "
        "file's min and max span 0 to 19999, so a reader looking for id 10000 opens all five. "
        "With SET SORTED BY (id), each file covers its own range, and only one file can hold "
        "10000",
    )
    s.text(410, 26, "WHERE id = 10000: which files must a reader open?", size=13, weight="bold")
    rows = (
        ("shuffled", ("0..19999",) * 5, (True,) * 5, "opens 5 files"),
        ("SET SORTED BY (id)", ("0..4095", "4096..8191", "8192..12287", "12288..16383",
                                "16384..19999"), (False, False, True, False, False),
         "opens 1 file"),
    )
    for r, (label, ranges, hits, verdict) in enumerate(rows):
        y = 56 + r * 90
        s.text(20, y + 24, label, size=12, anchor="start", mono=True)
        for i, (span, hit) in enumerate(zip(ranges, hits)):
            x = 180 + i * 104
            s.rect(x, y, 96, 40, fill=FILL_RED if hit else WHITE, stroke=RED if hit else ORANGE,
                   width=1.5 if hit else 1)
            s.text(x + 48, y + 25, span, size=10, mono=True)
        s.text(800, y + 25, verdict, size=12, anchor="end", fill=RED, weight="bold")
    s.text(410, 236, "min/max per file and column: ducklake_file_column_stats, in Postgres",
           size=11, fill=MUTED)
    return s


PICTURES = (
    (
        "14_catalog_as_tables.svg",
        "Iceberg keeps its metadata in a tree of files in the bucket. DuckLake keeps it as rows "
        "in Postgres tables, and the bucket holds only Parquet.",
        catalog_as_tables,
    ),
    (
        "14_inline_flush_checkpoint.svg",
        "Small inserts wait as rows in Postgres until a flush writes them to one file. "
        "CHECKPOINT flushes, expires, merges, rewrites, cleans up and deletes orphans, in "
        "that order.",
        inline_flush_checkpoint,
    ),
    (
        "14_sorted_stats.svg",
        "A sorted table writes files with narrow min/max ranges, so a reader skips all but "
        "one.",
        sorted_stats,
    ),
)
