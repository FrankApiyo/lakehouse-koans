"""Chapter 10: every file of cat.c10.trips, and what a reader learns from each."""

from diagrams import (
    FILL_GREEN,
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

WHITE = "#ffffff"


def tree():
    s = Svg(
        820,
        620,
        "The tree of files behind cat.c10.trips after create, two inserts and a delete. The "
        "catalog points at metadata file 00003, which lists three snapshots. Each snapshot "
        "names a manifest list; the lists hold one, two and three manifests, reusing the older "
        "ones. Two manifests list data files with their bounds; the third lists a position "
        "delete file that points at row 1 of the first data file",
    )
    s.box(20, 20, 200, 56, "catalog", fill=FILL_GREEN, stroke=GREEN, sub="trips: 00003-....json")
    s.line(220, 48, 296, 48, stroke=GREEN)
    s.text(258, 40, "pointer", size=10, fill=GREEN)

    s.rect(300, 16, 500, 168, fill=FILL_ORANGE, stroke=ORANGE)
    s.text(316, 38, "00003-....gz.metadata.json", size=12, anchor="start", mono=True,
           weight="bold")
    s.text(784, 38, "level 1: metadata", size=11, anchor="end", fill=MUTED)
    s.text(316, 60, "schemas: 1 id int, 2 city string", size=11, anchor="start", mono=True)
    s.text(316, 78, "metadata-log: 00000, 00001, 00002", size=11, anchor="start", mono=True,
           fill=MUTED)
    snapshots = (("S1 append", 340), ("S2 append", 500), ("S3 delete", 660))
    for label, x in snapshots:
        current = label.startswith("S3")
        s.rect(x - 10, 96, 130, 36, fill=WHITE, stroke=INK if current else MUTED,
               width=2 if current else 1)
        s.text(x + 55, 119, label, size=12, mono=True)
    s.line(470, 114, 488, 114, stroke=MUTED)
    s.line(630, 114, 648, 114, stroke=MUTED)
    s.text(316, 162, "current-snapshot-id = S3", size=11, anchor="start", mono=True)
    s.text(784, 162, "each snapshot names a list", size=11, anchor="end", fill=MUTED)

    lists = ((395, "snap-S1.avro", "1 manifest"), (555, "snap-S2.avro", "2 manifests"),
             (715, "snap-S3.avro", "3 manifests"))
    for x, name, sub in lists:
        s.line(x, 132, x, 214, stroke=ORANGE)
        s.box(x - 70, 218, 140, 50, name, fill=FILL_YELLOW, stroke=ORANGE, size=11, sub=sub)
    s.text(20, 248, "level 2: manifest lists", size=11, anchor="start", fill=MUTED)

    manifests = ((140, "...-m0.avro", "content 0, added by S1"),
                 (395, "...-m0.avro", "content 0, added by S2"),
                 (650, "...-m0.avro", "content 1, added by S3"))
    for x, name, sub in manifests:
        s.box(x - 80, 318, 160, 50, name, fill=WHITE, stroke=ORANGE, size=12, sub=sub)
    s.text(20, 300, "level 3: manifests", size=11, anchor="start", fill=MUTED)
    s.line(715, 268, 650, 314, stroke=ORANGE)
    s.line(705, 268, 400, 314, stroke=ORANGE)
    s.line(695, 268, 150, 314, stroke=ORANGE)
    s.line(545, 268, 395, 314, stroke=MUTED, dashed=True)
    s.line(535, 268, 145, 314, stroke=MUTED, dashed=True)
    s.line(385, 268, 140, 314, stroke=MUTED, dashed=True)

    s.text(20, 404, "level 4: data and delete files", size=11, anchor="start", fill=MUTED)
    s.line(140, 368, 140, 414, stroke=ORANGE)
    s.line(395, 368, 395, 414, stroke=ORANGE)
    s.line(650, 368, 650, 414, stroke=ORANGE)
    s.note(
        40, 418, 210,
        [
            (("data file 1, 3 rows", INK),),
            (("id    1 .. 3", MUTED),),
            (("city  Kisumu .. Nairobi", MUTED),),
            (("pos 0 Kisumu", INK),),
            (("pos 1 Nairobi", RED),),
            (("pos 2 Mombasa", INK),),
        ],
        fill=WHITE,
    )
    s.note(
        290, 418, 210,
        [
            (("data file 2, 2 rows", INK),),
            (("id    10 .. 11", MUTED),),
            (("city  Eldoret .. Nakuru", MUTED),),
            (("pos 0 Eldoret", INK),),
            (("pos 1 Nakuru", INK),),
        ],
        fill=WHITE,
    )
    s.note(
        545, 418, 255,
        [
            (("...-deletes.parquet, 1 row", INK),),
            (("file_path = data file 1", RED),),
            (("pos       = 1", RED),),
        ],
        fill=FILL_RED,
    )
    s.line(672, 473, 672, 536, stroke=RED, dashed=True, arrow=False)
    s.line(672, 536, 145, 536, stroke=RED, dashed=True, arrow=False)
    s.line(145, 536, 145, 522, stroke=RED, dashed=True)
    s.text(410, 530, "row 1 of data file 1 is deleted; the file itself is unchanged", size=11,
           fill=RED)
    s.text(410, 566, "Solid: the current snapshot's list. Dashed: older lists share the same "
           "manifests.", size=11, fill=MUTED)
    s.text(410, 598, "Nothing was rewritten: 4 metadata files, 3 lists, 3 manifests, 2 data, "
           "1 delete", size=12)
    return s


def bounds():
    s = Svg(
        820,
        300,
        "How a reader uses bounds. For id = 10 only data file 2 has a range that holds 10, so "
        "file 1 is skipped. For city = 'Lamu' both ranges hold the word, so both files are "
        "opened, and neither has the row. Bounds say maybe, never yes",
    )
    s.text(20, 32, "WHERE id = 10", size=13, anchor="start", mono=True, weight="bold")
    s.rect(140, 50, 120, 30, fill=FILL_YELLOW, stroke=MUTED, width=1)
    s.text(200, 70, "file 1: 1 .. 3", size=11, mono=True)
    s.rect(560, 50, 160, 30, fill=FILL_YELLOW, stroke=ORANGE, width=2)
    s.text(640, 70, "file 2: 10 .. 11", size=11, mono=True)
    s.line(20, 104, 800, 104, stroke=MUTED, arrow=False)
    s.line(600, 120, 600, 88, stroke=GREEN)
    s.text(600, 136, "10", size=12, mono=True, fill=GREEN)
    s.text(200, 136, "skipped", size=12, fill=MUTED)
    s.text(640, 154, "opened: 1 file", size=12, fill=GREEN)

    s.text(20, 190, "WHERE city = 'Lamu'", size=13, anchor="start", mono=True, weight="bold")
    s.rect(140, 206, 580, 30, fill=FILL_YELLOW, stroke=ORANGE, width=2)
    s.text(290, 226, "file 2: Eldoret .. Nakuru", size=11, mono=True)
    s.rect(330, 246, 310, 30, fill=FILL_YELLOW, stroke=ORANGE, width=2)
    s.text(545, 266, "file 1: Kisumu .. Nairobi", size=11, mono=True)
    s.line(440, 200, 440, 290, stroke=GREEN, dashed=True, arrow=False)
    s.text(450, 196, "Lamu", size=12, anchor="start", mono=True, fill=GREEN)
    s.text(800, 196, "opened: 2 files, 0 rows", size=12, anchor="end", fill=ORANGE)
    return s


PICTURES = (
    (
        "10_metadata_tree.svg",
        "Every file of cat.c10.trips, top to bottom: the catalog's pointer, the metadata file "
        "with its snapshots, one manifest list per snapshot, the manifests they share, and the "
        "data and delete files. The delete file names a data file and a row position.",
        tree,
    ),
    (
        "10_bounds.svg",
        "A manifest stores each file's lower and upper bound per column. A reader skips a file "
        "whose range cannot hold the value; a range that holds it only means the row may be "
        "there.",
        bounds,
    ),
)
