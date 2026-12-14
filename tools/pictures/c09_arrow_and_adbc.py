"""Chapter 09: rows against columns on the way out of Postgres, and what an Arrow array is."""

from diagrams import (
    BLUE,
    FILL_BLUE,
    FILL_GREY,
    FILL_YELLOW,
    INK,
    MUTED,
    RED,
    Svg,
)

COLUMNS = (
    ("id", "int32"),
    ("customer", "string"),
    ("amount", "string *"),
    ("placed_at", "timestamp UTC"),
)


def rows_and_columns():
    s = Svg(
        820,
        470,
        "Two ways out of Postgres. psycopg builds a Python tuple per row and an object per "
        "value. ADBC reads the result with COPY and builds one Arrow array per column; DuckDB "
        "scans those arrays where they are, and its answer goes back to Postgres through "
        "adbc_ingest as Arrow too",
    )
    s.text(20, 30, "Row by row: psycopg", size=13, anchor="start", weight="bold")
    s.box(20, 46, 150, 64, "Postgres", fill=FILL_BLUE, stroke=BLUE, sub="c09.both_ways")
    s.line(170, 78, 226, 78, stroke=BLUE)
    s.text(198, 70, "rows", size=11, fill=MUTED)
    for row, values in enumerate(
        (
            "(1, 'bo', Decimal('1.50'), datetime(...))",
            "(2, 'cy', Decimal('3.00'), datetime(...))",
            "(3, 'dee', Decimal('4.50'), datetime(...))",
        )
    ):
        s.rect(230, 42 + row * 26, 370, 22, fill=FILL_GREY, stroke=MUTED, width=1)
        s.text(240, 58 + row * 26, values, size=11, anchor="start", mono=True)
    s.text(620, 62, "1,000 tuples", size=12, anchor="start")
    s.text(620, 80, "4,000 Python objects", size=12, anchor="start", fill=RED)

    s.text(20, 160, "Column by column: ADBC", size=13, anchor="start", weight="bold")
    s.box(20, 176, 150, 64, "Postgres", fill=FILL_BLUE, stroke=BLUE, sub="c09.sales")
    s.line(170, 208, 226, 208, stroke=BLUE)
    s.text(198, 200, "COPY", size=11, fill=MUTED)
    s.rect(230, 172, 370, 128, fill="#ffffff", stroke=INK)
    s.text(240, 190, "Arrow record batch, one schema", size=11, anchor="start", fill=MUTED)
    for index, (name, kind) in enumerate(COLUMNS):
        x = 240 + index * 90
        s.rect(x, 198, 80, 92, fill=FILL_YELLOW, stroke=INK, width=1)
        s.text(x + 40, 216, name, size=11, mono=True)
        s.text(x + 40, 232, kind, size=10, fill=MUTED)
        for line in range(3):
            s.rect(x + 8, 242 + line * 14, 64, 10, fill="#ffffff", stroke=MUTED, rx=1, width=1)
    s.text(620, 196, "4 arrays, 1 chunk each", size=12, anchor="start")
    s.text(620, 214, "fetch_record_batch()", size=11, anchor="start", mono=True)
    s.text(620, 230, "streams batches", size=11, anchor="start", fill=MUTED)
    s.text(620, 262, "* numeric arrives as", size=11, anchor="start", fill=MUTED)
    s.text(620, 278, "  text: cast it", size=11, anchor="start", fill=MUTED)

    s.line(415, 300, 415, 336, stroke=INK)
    s.text(423, 324, "scanned in place", size=11, anchor="start", fill=MUTED)
    s.box(300, 340, 230, 60, "DuckDB", fill=FILL_YELLOW, sub="SELECT ... FROM sales GROUP BY")
    s.line(300, 370, 174, 370, stroke=BLUE)
    s.text(237, 362, "adbc_ingest", size=11, mono=True)
    s.box(20, 340, 150, 60, "Postgres", fill=FILL_BLUE, stroke=BLUE, sub="c09.totals")
    s.text(237, 390, "to_arrow_reader()", size=11, mono=True, fill=MUTED)
    s.text(410, 440, "Arrow from end to end: no Python object per value on the way.", size=12,
           fill=MUTED)
    return s


def buffers():
    s = Svg(
        820,
        330,
        "pa.array([1, None, 3], int32) is two buffers: a validity bitmap whose bits 1 0 1 say "
        "which values are present, and 12 bytes of values with a slot for the null. A slice of "
        "rows 100 to 109 points into its table's values buffer with offset 100",
    )
    s.text(20, 30, "pa.array([1, None, 3], pa.int32())", size=13, anchor="start", mono=True)
    s.text(20, 66, "validity", size=12, anchor="start", weight="bold")
    s.text(20, 82, "1 byte", size=11, anchor="start", fill=MUTED)
    for index, bit in enumerate("00000101"):
        s.box(140 + index * 30, 50, 28, 34, bit, fill=FILL_GREY if bit == "0" else FILL_YELLOW,
              size=12)
    s.text(390, 72, "0b101: values 0 and 2 present", size=11, anchor="start", fill=MUTED)

    s.text(20, 126, "values", size=12, anchor="start", weight="bold")
    s.text(20, 142, "12 bytes", size=11, anchor="start", fill=MUTED)
    for index, value in enumerate(("1", "?", "3")):
        s.box(140 + index * 124, 110, 120, 34, value, fill=FILL_YELLOW if value != "?" else
              FILL_GREY, size=12)
        s.text(200 + index * 124, 160, f"bytes {index * 4}-{index * 4 + 3}", size=10, fill=MUTED)
    s.text(530, 132, "the null still takes a slot", size=11, anchor="start", fill=MUTED)

    s.text(20, 208, "ids.slice(100, 10)", size=13, anchor="start", mono=True)
    s.rect(140, 222, 640, 34, fill=FILL_YELLOW, stroke=INK)
    s.text(150, 244, "values buffer of id: 1,000 x 8 bytes", size=11, anchor="start", mono=True)
    s.rect(460, 222, 64, 34, fill=FILL_BLUE, stroke=BLUE, width=2)
    s.line(492, 290, 492, 260, stroke=BLUE)
    s.text(780, 286, "same address, offset 100, length 10: nothing copied", size=11,
           anchor="end", fill=BLUE)
    return s


PICTURES = (
    (
        "09_rows_and_columns.svg",
        "psycopg hands over a tuple per row and a Python object per value. ADBC hands over "
        "Arrow arrays, DuckDB scans them in place, and its answer goes back into Postgres "
        "through adbc_ingest.",
        rows_and_columns,
    ),
    (
        "09_arrow_buffers.svg",
        "An Arrow array is a few contiguous buffers. A slice is a view into them.",
        buffers,
    ),
)
