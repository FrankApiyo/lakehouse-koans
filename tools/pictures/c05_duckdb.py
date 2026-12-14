"""Chapter 05: DuckDB inside the process, the CSV sniffer's sample, and the at keyword."""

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


def in_process():
    s = Svg(
        820,
        400,
        "DuckDB runs inside the Python process. It reads local files by name, attaches Postgres "
        "with the postgres extension, and reads the bucket with httpfs and a secret",
    )
    s.rect(250, 30, 320, 330, fill=FILL_GREY, stroke=MUTED, dashed=True)
    s.text(410, 54, "one Python process (pytest)", size=12, fill=MUTED)
    s.box(290, 70, 240, 64, "duck = duckdb.connect()", fill="#ffffff", size=12,
          sub="no server, no port")
    s.box(290, 170, 240, 150, "DuckDB", fill=FILL_GREEN, stroke=GREEN, size=15)
    s.text(410, 270, "columnar engine", size=11, fill=MUTED)
    s.text(410, 288, "in memory, or a .duckdb file", size=11, fill=MUTED)
    s.line(410, 134, 410, 166)

    s.text(110, 54, "files on your disk", size=12, weight="bold")
    for row, (name, how) in enumerate(
        (
            ("sales.csv", "delimiter and types sniffed"),
            ("people.json", "nested lists kept"),
            ("visits.parquet", "schema in the footer"),
        )
    ):
        y = 76 + row * 82
        s.box(20, y, 180, 56, name, fill="#ffffff", size=12, sub=how)
        s.line(204, y + 28, 286, 200 + row * 40)

    s.box(620, 70, 180, 90, "pg  :55432", fill=FILL_BLUE, stroke=BLUE, size=13,
          sub="ATTACH ... (TYPE postgres)")
    s.text(710, 140, "schema c05", size=11, fill=MUTED)
    s.line(534, 210, 616, 120, stroke=BLUE)
    s.text(578, 152, "postgres", size=11, fill=BLUE, anchor="end")

    s.box(620, 240, 180, 90, "s3  :59000", fill=FILL_ORANGE, stroke=ORANGE, size=13,
          sub="bucket lake")
    s.text(710, 310, "httpfs + CREATE SECRET", size=11, fill=MUTED)
    s.line(534, 280, 616, 285, stroke=ORANGE)
    s.text(575, 272, "httpfs", size=11, fill=ORANGE)

    s.text(410, 386, "One query can join all three: FROM 'orders.csv' JOIN pg.customers",
           size=12, mono=True)
    return s


def sniffer():
    s = Svg(
        820,
        300,
        "late.csv has 3,000 numbers and one n/a on its last line. A 1,000-row sample misses it "
        "and guesses BIGINT, so reading amount fails late. The default sample covers the whole "
        "file and guesses VARCHAR",
    )
    s.text(20, 34, "late.csv", size=13, anchor="start", weight="bold", mono=True)
    s.rect(120, 16, 660, 30, fill=FILL_BLUE, stroke=BLUE)
    s.text(450, 36, "id,amount   1,1   2,2   ...   3000,3000", size=12, mono=True)
    s.rect(740, 16, 40, 30, fill=FILL_RED, stroke=RED)
    s.text(760, 60, "3001,n/a", size=11, mono=True, fill=RED)

    rows = (
        ("sample_size = 1000", (120, 380, 640), "BIGINT", "sum(amount): Conversion Error", RED),
        ("default: 20,480", (120,), "VARCHAR", "the n/a was in the sample", INK),
    )
    for index, (label, starts, kind, outcome, color) in enumerate(rows):
        y = 100 + index * 96
        s.text(120, y - 8, label, size=12, anchor="start", mono=True)
        width = 660 if len(starts) == 1 else 60
        for x in starts:
            s.rect(x, y, width, 30, fill=FILL_YELLOW, stroke=INK, width=1)
        s.text(120, y + 50, f"guessed type of amount: {kind}", size=12, anchor="start", mono=True)
        s.text(780, y + 50, outcome, size=12, anchor="end", fill=color)
    s.text(410, 290, "Yellow: rows the sniffer looked at. Fix: nullstr = 'n/a', or types = {...}",
           size=11, fill=MUTED)
    return s


def quotes():
    s = Svg(
        820,
        420,
        "A Postgres query quotes at. pg_duckdb writes the query out again for DuckDB and quotes "
        "only Postgres keywords, so at reaches DuckDB bare and the COPY fails. Renaming the "
        "column avoids it",
    )
    steps = (
        ("you, in Postgres", 'COPY (SELECT id, "at" FROM exports) TO \'....parquet\'', FILL_BLUE,
         BLUE),
        ("pg_duckdb re-writes it", "COPY (SELECT id, at FROM pgduckdb.c05.exports) TO ...",
         FILL_GREY, INK),
        ("DuckDB parses it", 'Parser Error: syntax error at or near "FROM"', FILL_RED, RED),
    )
    for row, (who, sql, fill, stroke) in enumerate(steps):
        y = 20 + row * 80
        s.text(20, y + 30, who, size=12, anchor="start", weight="bold")
        s.box(200, y, 600, 46, sql, fill=fill, stroke=stroke, size=12)
        if row:
            s.line(500, y - 32, 500, y - 4)

    s.text(20, 290, "word", size=12, anchor="start", fill=MUTED)
    s.text(200, 290, "Postgres pg_get_keywords()", size=12, anchor="start", fill=MUTED)
    s.text(500, 290, "DuckDB duckdb_keywords()", size=12, anchor="start", fill=MUTED)
    for row, (word, in_pg, in_duck, color) in enumerate(
        (
            ("at", "unreserved", "type_function: not a column", RED),
            ("pivot", "not a keyword", "reserved", RED),
            ("time", "unreserved", "column_name: fine as a column", INK),
        )
    ):
        y = 316 + row * 26
        s.text(20, y, word, size=12, anchor="start", mono=True)
        s.text(200, y, in_pg, size=12, anchor="start")
        s.text(500, y, in_duck, size=12, anchor="start", fill=color)
    s.text(20, 404, 'In DuckDB itself, "at" or t.at works. Through pg_duckdb, rename the column.',
           size=11, anchor="start", fill=MUTED)
    return s


PICTURES = (
    (
        "05_in_process.svg",
        "DuckDB is a library in your process, not a server. The same connection reads files, "
        "an attached Postgres, and the bucket.",
        in_process,
    ),
    (
        "05_sniffer.svg",
        "The sniffer guesses from a sample. A value it never saw can break the guess at read "
        "time.",
        sniffer,
    ),
    (
        "05_quotes.svg",
        "Why a column called at breaks a pg_duckdb COPY: the quotes are lost between Postgres "
        "and DuckDB.",
        quotes,
    ),
)
