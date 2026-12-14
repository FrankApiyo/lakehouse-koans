"""Chapter 00: the stack the koans run against."""

from diagrams import (
    BLUE,
    FILL_BLUE,
    FILL_GREEN,
    FILL_GREY,
    FILL_ORANGE,
    FILL_PURPLE,
    GREEN,
    MUTED,
    ORANGE,
    PURPLE,
    Svg,
)


def stack():
    s = Svg(
        820,
        380,
        "The koans run in Python on your machine and talk to containers: Postgres with DuckDB "
        "inside, an S3 bucket, an Iceberg catalog, and pg_lake for the last chapters",
    )
    s.box(20, 150, 170, 70, "pytest + koans", fill=FILL_GREY, sub="DuckDB runs in here too")

    s.box(300, 30, 220, 70, "pg  :55432", fill=FILL_BLUE, stroke=BLUE, sub="Postgres 18 + pg_duckdb")
    s.box(300, 155, 220, 70, "s3  :59000", fill=FILL_ORANGE, stroke=ORANGE, sub="bucket: lake")
    s.box(
        300, 280, 220, 70, "lakekeeper  :58181", fill=FILL_GREEN, stroke=GREEN,
        sub="Iceberg REST catalog",
    )
    s.box(
        620, 92, 180, 70, "lake-pg  :55433", fill=FILL_PURPLE, stroke=PURPLE,
        sub="pg_lake, chapters 18-20",
    )

    s.line(190, 170, 296, 70, stroke=BLUE)
    s.line(190, 185, 296, 190, stroke=ORANGE)
    s.line(190, 200, 296, 312, stroke=GREEN)
    s.line(410, 100, 410, 151, stroke=ORANGE)
    s.line(410, 280, 410, 229, stroke=ORANGE)
    s.line(710, 162, 524, 182, stroke=ORANGE)
    s.line(524, 300, 410, 104, stroke=MUTED, dashed=True, arrow=False)
    s.text(560, 250, "keeps its state in pg", size=11, fill=MUTED, anchor="start")

    s.text(110, 250, "always running: pg, s3", size=11, fill=MUTED)
    s.text(110, 266, "on demand: lakekeeper, lake-pg", size=11, fill=MUTED)
    return s


PICTURES = (
    (
        "00_stack.svg",
        "Each arrow is a connection a koan makes. pg and s3 always run; the catalog starts the "
        "first time a chapter asks for it, and pg_lake only from chapter 18.",
        stack,
    ),
)
