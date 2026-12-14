"""Chapter 11: a commit swaps one pointer, and every engine reads that pointer."""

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


def compare_and_swap():
    s = Svg(
        820,
        520,
        "Two writers on cat.c11.tickets. Writer B loads the table at snapshot S1. Writer A, "
        "DuckDB, puts its files in the bucket and commits; the catalog checks that main is "
        "still S1, writes metadata 00002 and swaps the pointer. B then commits with main == S1 "
        "and gets 409, and nothing changes. B loads again, sees S2, commits with main == S2, "
        "and the pointer moves to 00003",
    )
    a, cat, b = 130, 410, 690
    s.lifeline(a, 20, 470, "writer A", "DuckDB: INSERT")
    s.lifeline(b, 20, 470, "writer B", "koan: set owner")
    s.box(cat - 95, 20, 190, 44, "catalog", fill=FILL_GREEN, stroke=GREEN, size=12,
          sub="Lakekeeper")
    s.line(cat, 64, cat, 470, stroke=MUTED, arrow=False, dashed=True, width=1)

    s.message(b, cat, 96, (("GET tickets", INK),))
    s.message(cat, b, 120, (("main = S1, 00001", MUTED),), stroke=MUTED)
    s.text(b + 8, 140, "B keeps S1", size=11, anchor="start", fill=MUTED)

    s.rect(a - 110, 150, 220, 34, fill=FILL_ORANGE, stroke=ORANGE, width=1)
    s.text(a, 172, "PUT data, manifest, list", size=11, mono=True, fill=ORANGE)
    s.message(a, cat, 212, (("POST commit: main == S1", INK),))
    s.note(cat - 92, 224, 184, [(("check: main is S1", GREEN),), (("write 00002", INK),),
                                (("swap 00001 → 00002", GREEN),)], fill=FILL_GREEN)
    s.message(cat, a, 296, (("200", GREEN),), stroke=GREEN)

    s.message(b, cat, 320, (("POST set owner: main == S1", INK),))
    s.rect(cat - 92, 330, 184, 34, fill=FILL_RED, stroke=RED, width=1)
    s.text(cat, 352, "main is S2: refuse", size=11, mono=True, fill=RED)
    s.message(cat, b, 382, (("409 CatalogCommitConflicts", RED),), stroke=RED)

    s.message(b, cat, 412, (("GET tickets  → main = S2", INK),))
    s.message(b, cat, 440, (("POST set owner: main == S2", INK),))
    s.message(cat, b, 464, (("200, pointer → 00003", GREEN),), stroke=GREEN)

    s.note(20, 380, 220, [(("tabular.metadata_location", BLUE),),
                          (("00001 → 00002 → 00003", INK),)], fill=FILL_BLUE)
    s.text(20, 500, "the pointer: one row in Lakekeeper's Postgres, changed only by "
           "compare-and-swap", size=11, anchor="start", fill=MUTED)
    return s


def one_pointer():
    s = Svg(
        820,
        470,
        "Left: DuckDB in pytest and DuckDB inside Postgres both ask the same catalog for "
        "cat.c11.events, at two addresses, and read the same files in the bucket with no copy. "
        "Right: the table's folder alone has metadata files 00000 to 00002 and a stray 00009 "
        "that nobody committed. iceberg_scan refuses to pick one; told to guess, it takes 00009",
    )
    s.text(210, 28, "with a catalog: one current file", size=13, weight="bold")
    s.box(20, 44, 170, 56, "pytest DuckDB", fill=FILL_GREY, sub="writes 600, then 400")
    s.box(230, 44, 170, 56, "pg: pg_duckdb", fill=FILL_BLUE, stroke=BLUE,
          sub="reads 600, then 1000")
    s.box(110, 160, 200, 56, "catalog", fill=FILL_GREEN, stroke=GREEN, sub="events → 00002")
    s.line(105, 100, 170, 156, stroke=GREEN)
    s.line(315, 100, 250, 156, stroke=GREEN)
    s.text(60, 136, "127.0.0.1:58181", size=10, mono=True, fill=MUTED)
    s.text(360, 136, "lakekeeper:8181", size=10, mono=True, fill=MUTED)

    s.rect(20, 260, 380, 180, fill=FILL_ORANGE, stroke=ORANGE)
    s.text(36, 282, "s3://lake/warehouse/<uuid>/", size=11, anchor="start", mono=True)
    for row, (name, live) in enumerate((("00000-....metadata.json", False),
                                         ("00001-....metadata.json", False),
                                         ("00002-....metadata.json", True))):
        s.rect(40, 296 + row * 40, 340, 30, fill=WHITE, stroke=ORANGE if live else MUTED,
               dashed=not live)
        s.text(210, 316 + row * 40, name, size=11, mono=True, fill=INK if live else MUTED)
    s.line(310, 188, 395, 188, stroke=GREEN, arrow=False)
    s.line(395, 188, 395, 391, stroke=GREEN, arrow=False)
    s.line(395, 391, 383, 391, stroke=GREEN)
    s.text(210, 430, "data and manifests: read in place, never copied", size=10, fill=MUTED)

    s.text(615, 28, "without a catalog: which file?", size=13, weight="bold")
    s.rect(430, 44, 370, 220, fill=FILL_ORANGE, stroke=ORANGE)
    s.text(446, 66, "the same folder, read alone", size=11, anchor="start")
    for row, name in enumerate(("00000-....metadata.json", "00001-....metadata.json",
                                "00002-....metadata.json")):
        s.rect(450, 80 + row * 40, 330, 30, fill=WHITE, stroke=MUTED)
        s.text(615, 100 + row * 40, name, size=11, mono=True, fill=MUTED)
    s.rect(450, 200, 330, 30, fill=FILL_RED, stroke=RED)
    s.text(615, 220, "00009-stray.gz.metadata.json", size=11, mono=True, fill=RED)
    s.text(615, 254, "written by a writer whose commit failed", size=10, fill=RED)

    s.note(430, 290, 370, [(("iceberg_scan('<folder>')", INK),),
                           (("refused: no version-hint could be found", RED),)], fill=WHITE)
    s.note(430, 350, 370, [(("SET unsafe_enable_version_guessing", INK),),
                           (("reads 00009: 1 row; the catalog says 2", RED),)], fill=WHITE)
    s.text(615, 430, "a lake with no pointer is back to chapter 01's swamp", size=11, fill=MUTED)
    return s


PICTURES = (
    (
        "11_compare_and_swap.svg",
        "A commit states what the writer saw, and the catalog swaps the pointer only if that is "
        "still true. The loser gets 409, changes nothing, loads the table again and retries.",
        compare_and_swap,
    ),
    (
        "11_one_pointer.svg",
        "Every engine that asks the catalog reads the same current file. The folder alone has "
        "no current file: DuckDB refuses to guess, and a guess can pick a file nobody "
        "committed.",
        one_pointer,
    ),
)
