"""Chapter 06: the parts of a Parquet file, min/max ranges sorted and shuffled, and sizes."""

from diagrams import (
    BLUE,
    FILL_BLUE,
    FILL_GREY,
    FILL_ORANGE,
    FILL_RED,
    FILL_YELLOW,
    INK,
    MUTED,
    ORANGE,
    RED,
    Svg,
)

CHUNKS = (("id", 1), ("created_at", 1), ("city", 2))


def anatomy():
    s = Svg(
        820,
        470,
        "A Parquet file from top to bottom: the magic bytes PAR1, row groups that each hold one "
        "column chunk per column, chunks made of pages, then the footer with the schema and "
        "per-chunk statistics, the footer's length, and PAR1 again",
    )
    s.box(30, 16, 330, 26, "PAR1", fill=FILL_GREY, size=12)
    s.rect(30, 52, 330, 154, fill="#ffffff", stroke=ORANGE)
    s.text(42, 72, "row group 0: id 0 to 2047", size=12, anchor="start", weight="bold")
    for row, (column, pages) in enumerate(CHUNKS):
        y = 84 + row * 40
        s.rect(42, y, 306, 32, fill=FILL_ORANGE, stroke=ORANGE, width=1)
        s.text(52, y + 21, f"{column} chunk", size=12, anchor="start", mono=True)
        for page in range(pages):
            s.rect(250 + page * 48, y + 5, 42, 22, fill="#ffffff", stroke=INK, width=1)
            s.text(271 + page * 48, y + 21, "dict" if pages == 2 and page == 0 else "page",
                   size=10, mono=True)
    s.box(30, 216, 330, 34, "row group 1: id 2048 to 4095", fill=FILL_ORANGE, stroke=ORANGE,
          size=12)
    s.rect(30, 260, 330, 34, fill="#ffffff", stroke=ORANGE, dashed=True)
    s.text(195, 282, "row groups 2 to 4", size=12, fill=MUTED)
    s.box(30, 304, 330, 76, "footer", fill=FILL_YELLOW, size=14,
          sub="written last, read first")
    s.box(30, 390, 330, 26, "footer length: 4 bytes", fill=FILL_GREY, size=12)
    s.box(30, 426, 330, 26, "PAR1", fill=FILL_GREY, size=12)

    s.text(410, 40, "What the footer holds", size=13, anchor="start", weight="bold")
    s.note(
        410,
        56,
        390,
        [
            (("schema", INK),),
            (("  id          INT64", INK),),
            (("  created_at  INT64 + timestamp type", INK),),
            (("  city        BYTE_ARRAY + UTF8", INK),),
            (("num_rows 10000, 5 row groups", INK),),
            (("row group 0, 2048 rows", INK),),
            (("  id chunk: offset, size, SNAPPY", INK),),
            (("    min 0   max 2047   nulls 0", BLUE),),
            (("  created_at chunk: ...", INK),),
            (("  city chunk: PLAIN_DICTIONARY", INK),),
            (("row group 1, 2048 rows ...", INK),),
        ],
        size=12,
    )
    s.line(364, 342, 406, 250, stroke=MUTED)
    s.text(410, 270, "parquet_schema()       the schema", size=11, anchor="start", mono=True,
           fill=MUTED)
    s.text(410, 290, "parquet_file_metadata() rows, groups, sizes", size=11, anchor="start",
           mono=True, fill=MUTED)
    s.text(410, 310, "parquet_metadata()     one row per chunk", size=11, anchor="start",
           mono=True, fill=MUTED)
    s.text(410, 350, "A reader that needs id reads the footer,", size=12, anchor="start")
    s.text(410, 368, "then only the id chunks.", size=12, anchor="start")
    return s


AXIS_X = 150
AXIS_W = 590
SORTED = ((0, 2047), (2048, 4095), (4096, 6143), (6144, 8191), (8192, 9999))
SHUFFLED = ((0, 9998), (1, 9999), (3, 9996), (8, 9995), (9, 9985))
LOW, HIGH = 5000, 5100


def _x(value):
    return AXIS_X + value * AXIS_W / 10000


def _ranges(s, top, title, ranges):
    s.text(20, top, title, size=13, anchor="start", weight="bold")
    for row, (low, high) in enumerate(ranges):
        y = top + 14 + row * 24
        hit = low <= HIGH and high >= LOW
        fill, stroke = (FILL_BLUE, BLUE) if hit else (FILL_GREY, MUTED)
        s.text(AXIS_X - 10, y + 13, f"row group {row}", size=11, anchor="end", mono=True)
        s.rect(_x(low), y, _x(high) - _x(low), 18, fill=fill, stroke=stroke, rx=2, width=1)
        s.text(760, y + 13, "read" if hit else "skip", size=11, anchor="start",
               fill=BLUE if hit else MUTED)


def min_max():
    s = Svg(
        820,
        400,
        "Each bar is one row group's id range, min to max, from the footer. The red band is "
        "WHERE id BETWEEN 5000 AND 5100. Sorted, only row group 2 can match and four are "
        "skipped; shuffled, every range covers the band and all five are read",
    )
    s.rect(_x(LOW) - 2, 34, _x(HIGH) - _x(LOW) + 4, 316, fill=FILL_RED, stroke=RED, width=1)
    s.text(_x(LOW), 24, "WHERE id BETWEEN 5000 AND 5100", size=12, mono=True, fill=RED)
    _ranges(s, 56, "written sorted by id", SORTED)
    _ranges(s, 210, "written shuffled", SHUFFLED)
    s.line(AXIS_X, 360, AXIS_X + AXIS_W, 360, stroke=MUTED, arrow=False)
    for value in (0, 5000, 9999):
        s.line(_x(value), 356, _x(value), 364, stroke=MUTED, arrow=False)
        s.text(_x(value), 380, str(value), size=11, mono=True, fill=MUTED)
    s.text(AXIS_X + AXIS_W + 10, 364, "id", size=11, anchor="start", fill=MUTED)
    return s


SIZES = (
    ("Postgres heap", 475_136, "464 KB  pg_total_relation_size", FILL_BLUE, BLUE),
    ("Parquet, none", 160_393, "157 KB  COMPRESSION uncompressed", FILL_ORANGE, ORANGE),
    ("Parquet, snappy", 101_333, "99 KB  the default", FILL_ORANGE, ORANGE),
    ("Parquet, zstd", 49_878, "49 KB", FILL_ORANGE, ORANGE),
)


def sizes():
    s = Svg(
        820,
        250,
        "The same 10,000 (id, created_at) rows: 464 KB as a Postgres heap, 157 KB as an "
        "uncompressed Parquet file, 99 KB with snappy and 49 KB with zstd",
    )
    s.text(20, 28, "10,000 rows of (id bigint, created_at timestamp)", size=13, anchor="start",
           weight="bold")
    scale = 420 / SIZES[0][1]
    for row, (label, size, note, fill, stroke) in enumerate(SIZES):
        y = 50 + row * 46
        s.text(160, y + 20, label, size=12, anchor="end")
        s.rect(170, y, size * scale, 30, fill=fill, stroke=stroke, rx=2, width=1)
        s.text(180 + size * scale, y + 20, note, size=11, anchor="start", mono=True)
    s.text(20, 240, "Measured with Postgres 18 and DuckDB 2.0.1. Your sizes may differ a little.",
           size=11, anchor="start", fill=MUTED)
    return s


PICTURES = (
    (
        "06_anatomy.svg",
        "The parts of the files the koans write. The footer is the map: a reader reads it first "
        "and then fetches only the chunks it needs.",
        anatomy,
    ),
    (
        "06_min_max.svg",
        "The same 10,000 rows, written sorted and shuffled. Sorting makes each row group's "
        "min/max range narrow, so a filter can skip most of them.",
        min_max,
    ),
    (
        "06_sizes.svg",
        "Size of the same rows in a Postgres heap and in Parquet files with three codecs.",
        sizes,
    ),
)
