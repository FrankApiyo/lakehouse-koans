"""Chapter 01: the words, the swamp against the lakehouse, and the medallion layers."""

from diagrams import (
    BLUE,
    FILL_BLUE,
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

FILL_BRONZE = "#f3dcc6"

LADDER = (
    ("database", FILL_BLUE, BLUE, "Postgres heap pages", "rows stored whole; transactions"),
    ("warehouse", FILL_BLUE, BLUE, "DuckDB, Snowflake, BigQuery",
     "own columnar storage; big scans"),
    ("lake", FILL_ORANGE, ORANGE, "Parquet files in S3",
     "any engine reads; no schema, no transactions"),
    ("swamp", FILL_RED, RED, "a lake nobody governs", "nothing: which file is current?"),
    ("lakehouse", FILL_GREEN, GREEN, "lake + table format + catalog",
     "snapshots, atomic commits, schema rules"),
)


def ladder():
    s = Svg(
        820,
        450,
        "Five words side by side: where each keeps its bytes and what it adds. A swamp is a lake "
        "nobody governs; a lakehouse is a lake with a table format and a catalog",
    )
    s.text(95, 32, "word", size=12, fill=MUTED)
    s.text(190, 32, "where the bytes live", size=12, fill=MUTED, anchor="start")
    s.text(450, 32, "what it adds", size=12, fill=MUTED, anchor="start")
    for row, (word, fill, stroke, where, adds) in enumerate(LADDER):
        y = 48 + row * 72
        s.box(20, y, 150, 56, word, fill=fill, stroke=stroke, size=14)
        s.text(190, y + 33, where, size=12, anchor="start")
        s.text(450, y + 33, adds, size=12, anchor="start", fill=RED if word == "swamp" else INK)
    s.note(
        20,
        400,
        780,
        [(("pond, puddle: slang for a small lake one team owns. Not standard terms.", MUTED),)],
    )
    return s


def swamp_and_lakehouse():
    s = Svg(
        820,
        360,
        "Left, a swamp: three files claim to be customer 1 and the reader cannot tell which is "
        "current. Right, an Iceberg table: the catalog names one metadata file, 00002",
    )
    s.text(205, 28, "lake, no table format", size=13, weight="bold")
    s.rect(20, 44, 370, 180, fill=FILL_ORANGE, stroke=ORANGE)
    s.text(36, 66, "s3://lake/c01/crm/", size=12, anchor="start", mono=True)
    for row, name in enumerate(
        ("customers-2026-12-01.parquet", "customers-final.parquet", "customers-final-v2.parquet")
    ):
        s.box(40, 82 + row * 44, 330, 34, name, fill="#ffffff", stroke=ORANGE, size=12)
    s.box(80, 262, 250, 56, "reader", fill=FILL_GREY, sub="id = 1: three emails. Which one?")
    s.line(205, 258, 205, 228, stroke=RED)

    s.text(615, 28, "lakehouse: Iceberg table accounts", size=13, weight="bold")
    s.box(610, 44, 180, 56, "catalog", fill=FILL_GREEN, stroke=GREEN, sub="accounts: 00002")
    s.rect(430, 124, 370, 180, fill=FILL_ORANGE, stroke=ORANGE)
    s.text(446, 146, "metadata/ in the bucket", size=12, anchor="start")
    for row, (name, live) in enumerate(
        (("00002-....metadata.json", True), ("00001-....metadata.json", False),
         ("00000-....metadata.json", False))
    ):
        s.rect(450, 160 + row * 44, 330, 34, fill="#ffffff", stroke=ORANGE if live else MUTED,
               dashed=not live)
        s.text(615, 182 + row * 44, name, size=12, mono=True, fill=INK if live else MUTED)
    s.line(700, 100, 700, 156, stroke=GREEN)
    s.text(615, 330, "older files stay, but nobody reads them as the table", size=11, fill=MUTED)
    return s


def medallion():
    s = Svg(
        820,
        200,
        "Bronze keeps raw rows, silver cleans them, gold sums them per region; the sales team's "
        "mart reads gold",
    )
    stages = (
        ("bronze", FILL_BRONZE, "5 rows, as they came"),
        ("silver", FILL_GREY, "3 rows, deduplicated, typed"),
        ("gold_sales_by_region", FILL_YELLOW, "2 rows, one per region"),
    )
    for column, (name, fill, sub) in enumerate(stages):
        x = 20 + column * 205
        s.box(x, 50, 180, 64, name, fill=fill, sub=sub, size=12)
        if column:
            s.line(x - 25, 82, x - 4, 82)
    s.line(610, 82, 631, 82)
    s.box(
        635, 50, 165, 64, "sales mart", fill=FILL_YELLOW, stroke=MUTED, sub="gold tables, one team"
    )
    s.text(410, 160, "one duplicate and one bad amount drop out between bronze and silver",
           size=12, fill=MUTED)
    return s


PICTURES = (
    (
        "01_words.svg",
        "Each word names where the bytes live and what keeps them in order. The swamp is not a "
        "step up: it is a lake that lost track of its files.",
        ladder,
    ),
    (
        "01_swamp_and_lakehouse.svg",
        "The swamp koan and the catalog koan side by side. Without a table format, file names are "
        "all a reader has. With Iceberg, the catalog points at one metadata file.",
        swamp_and_lakehouse,
    ),
    (
        "01_medallion.svg",
        "The medallion koan: each layer is a table made from the one before it.",
        medallion,
    ),
)
