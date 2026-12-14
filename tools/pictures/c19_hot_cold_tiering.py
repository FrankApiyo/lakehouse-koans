"""Chapter 19: partitions flow into Iceberg, queries fan out, and Postgres gets small."""

from diagrams import (
    BLUE,
    FILL_BLUE,
    FILL_GREEN,
    FILL_GREY,
    FILL_ORANGE,
    FILL_PURPLE,
    FILL_RED,
    GREEN,
    INK,
    MUTED,
    ORANGE,
    PURPLE,
    RED,
    Svg,
)

WHITE = "#ffffff"
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul …")
ROWS = ("1488", "1344", "1488", "1440", "1488", "1440", "premade")


def timeline():
    s = Svg(
        880,
        560,
        "The hot table tiered is a heap with a partition per month of 2026 and a default. The "
        "cutoff is 1 April. The procedure moves January, February and March, one transaction "
        "each: lock, insert into the Iceberg archive, drop, commit. A late row for 15 February "
        "lands in the default and the next run moves it with DELETE ... RETURNING. pg_cron "
        "runs the archive monthly and partman's maintenance hourly; partman's retention stays "
        "off",
    )
    s.text(20, 30, "tiered: heap, PARTITION BY RANGE (event_time), made by pg_partman",
           size=13, anchor="start", weight="bold")
    for index, (month, rows) in enumerate(zip(MONTHS, ROWS)):
        x = 20 + 100 * index
        old = index < 3
        s.rect(x, 46, 92, 62, fill=FILL_GREY if old else FILL_BLUE,
               stroke=MUTED if old else BLUE, dashed=old)
        s.text(x + 46, 72, month, size=13, mono=True, fill=MUTED if old else INK)
        s.text(x + 46, 94, rows, size=11, fill=MUTED)
    s.rect(730, 46, 130, 62, fill=FILL_BLUE, stroke=BLUE)
    s.text(795, 72, "tiered_default", size=11, mono=True)
    s.text(795, 94, "late: Feb 15", size=11, fill=RED)

    s.line(316, 36, 316, 300, stroke=RED, arrow=False, dashed=True, width=2)
    s.text(322, 132, "cutoff 2026-04-01", size=11, anchor="start", mono=True, fill=RED)
    s.text(322, 148, "child_end_time <= cutoff", size=10, anchor="start", fill=MUTED)

    for index in range(3):
        x = 66 + 100 * index
        s.line(x, 110, x, 236, stroke=PURPLE)
    s.note(
        420,
        150,
        300,
        [
            (("per partition, one transaction:", MUTED),),
            (("LOCK TABLE p IN SHARE MODE", INK),),
            (("INSERT INTO archive SELECT *", INK),),
            (("DROP TABLE p", INK),),
            (("COMMIT", GREEN),),
        ],
        fill=WHITE,
    )
    s.line(795, 110, 795, 236, stroke=RED)
    s.text(803, 176, "DELETE ...", size=10, anchor="start", mono=True, fill=RED)
    s.text(803, 190, "RETURNING", size=10, anchor="start", mono=True, fill=RED)

    s.rect(20, 240, 840, 100, fill=FILL_PURPLE, stroke=PURPLE)
    s.text(36, 264, "tiered_archive: Iceberg, partition_by = 'month(event_time)', in the bucket",
           size=13, anchor="start", weight="bold")
    for index, month in enumerate(("2026-01", "2026-02", "2026-03")):
        x = 40 + 160 * index
        s.box(x, 278, 148, 48, f"month={month}", fill=FILL_ORANGE, stroke=ORANGE, size=11,
              sub="data_0.parquet")
    s.box(540, 278, 300, 48, "+ late rows, next run", fill=FILL_ORANGE, stroke=ORANGE, size=11,
          sub="lands in month=2026-02")

    s.text(20, 376, "pg_cron, in cron.job", size=13, anchor="start", weight="bold")
    s.note(
        20,
        388,
        410,
        [
            (("c19-archive      ", INK), ("0 3 1 * *", BLUE)),
            (("  CALL c19.archive_tiered(", INK),),
            (("    date_trunc('month', now() - '2 months'))", INK),),
            (("c19-maintenance  ", INK), ("@hourly", BLUE)),
            (("  CALL partman.run_maintenance_proc()", INK),),
        ],
        fill=FILL_GREEN,
    )
    s.note(
        450,
        388,
        410,
        [
            (("partman.part_config.retention = NULL", INK),),
            (("retention would DROP or DETACH old", RED),),
            (("partitions without copying them", RED),),
            (("(chapter 04)", MUTED),),
        ],
        fill=FILL_RED,
    )
    s.text(20, 530, "A failed DROP rolls back that partition's INSERT too: each row is in the "
           "heap or the archive, never both.", size=11, anchor="start", fill=MUTED)
    return s


def fan_out():
    s = Svg(
        860,
        440,
        "Left: a query on the UNION ALL view runs in Postgres. HashAggregate and Append are "
        "Postgres nodes; each heap partition and the default is a Seq Scan; the archive is a "
        "Foreign Scan whose reading runs in DuckDB. Right: a query on the archive alone is one "
        "Custom Scan (Query Pushdown) node that DuckDB runs whole, opening one of three month "
        "files",
    )
    s.text(20, 30, "SELECT event_type, count(*) FROM fanned_all GROUP BY 1", size=12,
           anchor="start", mono=True, fill=BLUE)
    s.box(20, 46, 220, 40, "HashAggregate", fill=FILL_BLUE, stroke=BLUE, size=12)
    s.box(20, 106, 220, 40, "Append", fill=FILL_BLUE, stroke=BLUE, size=12)
    s.line(130, 86, 130, 102, stroke=BLUE)
    names = ("Seq Scan on fanned_p20260401", "Seq Scan on … p20260601 …", "Seq Scan on default")
    for index, name in enumerate(names):
        y = 166 + 46 * index
        s.box(60, y, 280, 36, name, fill=FILL_BLUE, stroke=BLUE, size=11)
        s.line(40, y + 18, 56, y + 18, stroke=BLUE)
    s.line(40, 146, 40, 320, stroke=BLUE, arrow=False)
    s.rect(60, 302, 340, 104, fill=FILL_PURPLE, stroke=PURPLE)
    s.text(76, 324, "Foreign Scan on fanned_archive", size=12, anchor="start", mono=True)
    s.text(76, 344, "Engine: DuckDB", size=11, anchor="start", mono=True, fill=PURPLE)
    s.box(76, 356, 300, 36, "READ_PARQUET", fill=FILL_ORANGE, stroke=ORANGE, size=11)
    s.line(40, 320, 56, 320, stroke=PURPLE)
    s.text(352, 190, "Postgres", size=11, anchor="start", fill=BLUE)
    s.text(352, 206, "runs these", size=11, anchor="start", fill=BLUE)

    s.line(470, 40, 470, 420, stroke=MUTED, arrow=False, dashed=True, width=1)

    s.text(490, 30, "… FROM fanned_archive", size=12, anchor="start", mono=True, fill=PURPLE)
    s.text(490, 48, "WHERE event_time < '2026-02-01'", size=12, anchor="start", mono=True,
           fill=PURPLE)
    s.rect(490, 62, 350, 200, fill=FILL_PURPLE, stroke=PURPLE)
    s.text(506, 86, "Custom Scan (Query Pushdown)", size=12, anchor="start", mono=True)
    s.text(506, 106, "Engine: DuckDB", size=11, anchor="start", mono=True, fill=PURPLE)
    s.text(506, 124, "Data Files Scanned: 1", size=11, anchor="start", mono=True, fill=PURPLE)
    s.box(506, 136, 318, 34, "HASH_GROUP_BY", fill=WHITE, stroke=PURPLE, size=11)
    s.box(506, 180, 318, 34, "READ_PARQUET", fill=FILL_ORANGE, stroke=ORANGE, size=11)
    s.text(506, 238, "DuckDB groups and reads", size=11, anchor="start", fill=PURPLE)
    for index, month in enumerate(("01", "02", "03")):
        x = 500 + 116 * index
        hit = month == "01"
        s.box(x, 290, 104, 40, f"month={month}", fill=FILL_ORANGE if hit else FILL_GREY,
              stroke=ORANGE if hit else MUTED, size=11)
        s.text(x + 52, 348, "read" if hit else "skipped", size=11, fill=ORANGE if hit else MUTED)
    s.note(490, 370, 350, [(("WHERE event_time >= '2026-05-01'", INK),),
                           (("archive side: EMPTY_RESULT", PURPLE),)], fill=WHITE)
    return s


def sizes():
    s = Svg(
        860,
        330,
        "Bytes measured in a local run of test_postgres_gets_small. The heap partitions with "
        "their indexes take 1,622,016 bytes before and 901,120 after archiving January to "
        "March, 720,896 less. The archive's files in the bucket add 117,234 bytes, data and "
        "metadata together. The archive takes 0 bytes in Postgres",
    )
    s.text(20, 30, "Keep Postgres small, measured", size=14, anchor="start", weight="bold")
    scale = 600 / 1622016
    bars = (
        ("heap before", 1622016, FILL_BLUE, BLUE, "1,622,016 B"),
        ("heap after", 901120, FILL_BLUE, BLUE, "901,120 B"),
        ("bucket growth", 117234, FILL_ORANGE, ORANGE, "117,234 B"),
    )
    for index, (label, size, fill, stroke, text) in enumerate(bars):
        y = 60 + 60 * index
        s.text(140, y + 26, label, size=12, anchor="end")
        s.rect(150, y, size * scale, 40, fill=fill, stroke=stroke)
        s.text(160 + size * scale, y + 26, text, size=11, anchor="start", mono=True, fill=stroke)
    freed = 1622016 - 901120
    s.rect(150 + 901120 * scale, 120, freed * scale, 40, fill=FILL_GREEN, stroke=GREEN,
           dashed=True)
    s.text(150 + (901120 + freed / 2) * scale, 145, "freed 720,896 B", size=11, fill=GREEN)
    s.note(
        20,
        250,
        820,
        [
            (("3 months: 4,320 rows. In the heap: tuples, line pointers, an index. "
              "In Parquet: ", MUTED),),
            (("columns, compressed, plus manifests and metadata.json files. pg_total_relation_size"
              "('archive') = 0", MUTED),),
        ],
        fill=WHITE,
    )
    return s


PICTURES = (
    (
        "19_timeline.svg",
        "Months older than the cutoff leave the heap one partition at a time, each in its own "
        "transaction, and become month partitions of one Iceberg table. Late rows wait in the "
        "default for the next run. pg_cron runs both jobs.",
        timeline,
    ),
    (
        "19_fan_out.svg",
        "Over hot and cold, Postgres does the grouping and DuckDB only reads the archive. Over "
        "the archive alone, DuckDB runs the whole query and skips months it does not need.",
        fan_out,
    ),
    (
        "19_sizes.svg",
        "The tweet's claim, measured: archiving three months frees about six times more bytes "
        "in Postgres than it adds to the bucket.",
        sizes,
    ),
)
