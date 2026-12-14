"""Chapter 07: keys that look like folders, how a request names the bucket and picks a secret,
and why nothing in a bucket is changed in place."""

from diagrams import (
    BLUE,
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

KEYS = (
    "c07/tree/logs/2026/12/01/a.parquet",
    "c07/tree/logs/2026/12/02/b.parquet",
    "c07/tree/logs/readme.parquet",
)
TREE = (
    ("tree/", 0),
    ("logs/", 1),
    ("2026/", 2),
    ("12/", 3),
    ("01/", 4),
    ("a.parquet", 5),
    ("02/", 4),
    ("b.parquet", 5),
    ("readme.parquet", 2),
)


def keys():
    s = Svg(
        820,
        420,
        "Left, what the bucket stores: three keys in one flat, sorted list. Right, the folders a "
        "tool draws by cutting keys at each slash. Below, which keys each glob pattern matches",
    )
    s.text(20, 30, "what bucket lake stores", size=13, anchor="start", weight="bold")
    s.rect(20, 44, 370, 150, fill=FILL_ORANGE, stroke=ORANGE)
    for row, key in enumerate(KEYS):
        s.box(34, 58 + row * 44, 342, 32, key, fill="#ffffff", stroke=ORANGE, size=12)
    s.text(20, 216, "one flat list; a slash is just a character", size=12, anchor="start",
           fill=MUTED)

    s.text(450, 30, "what a tool shows", size=13, anchor="start", weight="bold")
    s.rect(450, 44, 350, 186, fill=FILL_GREY, stroke=MUTED, dashed=True)
    for row, (name, depth) in enumerate(TREE):
        folder = name.endswith("/")
        s.text(466 + depth * 22, 64 + row * 19, name, size=12, anchor="start", mono=True,
               fill=MUTED if folder else INK)
    s.text(450, 250, "grey folders exist only while a key starts with them", size=12,
           anchor="start", fill=MUTED)

    s.text(20, 290, "glob pattern", size=12, anchor="start", fill=MUTED)
    s.text(330, 290, "matches", size=12, anchor="start", fill=MUTED)
    for row, (pattern, result) in enumerate(
        (
            ("c07/tree/logs/*", "readme.parquet: a * stops at a slash"),
            ("c07/tree/logs/**", "all three keys: ** crosses slashes"),
            ("c07/tree/*", "nothing: no key ends right after tree/"),
            ("folders_in(c07/tree/logs)", "2026: the parts before the next slash"),
        )
    ):
        y = 316 + row * 26
        s.text(20, y, pattern, size=12, anchor="start", mono=True, fill=BLUE)
        s.text(330, y, result, size=12, anchor="start")
    return s


def requests():
    s = Svg(
        820,
        420,
        "Top, the same object named path style and virtual-host style; the second needs DNS for "
        "the bucket's host name. Bottom, three nested secret scopes; for each path the longest "
        "matching scope wins",
    )
    s.text(20, 30, "How a request names the bucket", size=13, anchor="start", weight="bold")
    s.text(20, 62, "path", size=12, anchor="start", weight="bold")
    s.spans(110, 62, (("http://127.0.0.1:59000", MUTED), ("/lake", ORANGE),
                      ("/c07/style/hello.parquet", INK)), size=13, anchor="start", mono=True)
    s.text(110, 82, "host, then bucket, then key", size=11, anchor="start", fill=MUTED)
    s.text(20, 118, "vhost", size=12, anchor="start", weight="bold")
    s.spans(110, 118, (("http://", MUTED), ("lake.", ORANGE), ("127.0.0.1:59000", MUTED),
                       ("/c07/vhost/hello.parquet", INK)), size=13, anchor="start", mono=True)
    s.text(110, 138, "bucket in the host name: Could not resolve hostname", size=11,
           anchor="start", fill=RED)

    s.text(20, 184, "Which secret signs a request", size=13, anchor="start", weight="bold")
    s.rect(20, 196, 450, 200, fill=FILL_GREY, stroke=MUTED)
    s.text(32, 216, "koans_s3   scope s3://", size=12, anchor="start", mono=True)
    s.rect(44, 230, 410, 150, fill=FILL_ORANGE, stroke=ORANGE)
    s.text(56, 250, "chapter   scope s3://lake/c07", size=12, anchor="start", mono=True)
    s.rect(68, 266, 370, 98, fill=FILL_GREEN, stroke=GREEN)
    s.text(80, 286, "raw_only   scope s3://lake/c07/raw", size=12, anchor="start", mono=True)

    for row, (path, winner) in enumerate(
        (
            ("s3://lake/elsewhere/a.parquet", "koans_s3"),
            ("s3://lake/c07/a.parquet", "chapter"),
            ("s3://lake/c07/raw/a.parquet", "raw_only"),
        )
    ):
        y = 230 + row * 56
        s.text(500, y, path, size=12, anchor="start", mono=True)
        s.text(500, y + 20, f"which_secret() -> {winner}", size=12, anchor="start", mono=True,
               fill=BLUE)
    return s


def _object(s, x, y, label, sub, gone=False):
    fill, stroke = (FILL_RED, RED) if gone else (FILL_ORANGE, ORANGE)
    s.rect(x, y, 170, 44, fill=fill, stroke=stroke, dashed=gone)
    s.text(x + 85, y + 19, label, size=12, mono=True)
    s.text(x + 85, y + 35, sub, size=10, fill=MUTED)


def no_change_in_place():
    s = Svg(
        820,
        470,
        "Three ways a bucket changes. A PUT replaces the whole object. A rename is a copy, then "
        "a delete, and in between a reader sees both. An Iceberg update keeps every old file and "
        "adds new ones, then the catalog points at new metadata",
    )
    s.text(20, 30, "A PUT replaces the whole object", size=13, anchor="start", weight="bold")
    _object(s, 20, 44, "orders.parquet", "1,000 rows", gone=True)
    s.line(194, 66, 296, 66)
    s.text(245, 58, "PUT", size=11, mono=True)
    _object(s, 300, 44, "orders.parquet", "10 rows")
    s.text(490, 72, "same key; the old body is gone", size=12, anchor="start", fill=MUTED)

    s.text(20, 134, "A rename is a copy, then a delete", size=13, anchor="start", weight="bold")
    _object(s, 20, 148, "draft.parquet", "300 rows")
    s.line(194, 170, 296, 170)
    s.text(245, 162, "copy", size=11, mono=True)
    _object(s, 300, 148, "final.parquet", "300 rows")
    s.line(474, 170, 576, 170)
    s.text(525, 162, "delete", size=11, mono=True)
    _object(s, 580, 148, "draft.parquet", "gone", gone=True)
    s.text(20, 222, "in between, a reader of rename/* sees 2 objects and 600 rows", size=12,
           anchor="start", fill=RED)

    s.text(20, 262, "Iceberg adds files and never changes one", size=13, anchor="start",
           weight="bold")
    _object(s, 20, 276, "data file 1", "unchanged")
    _object(s, 20, 330, "00001.metadata", "unchanged")
    s.text(290, 294, "UPDATE adds", size=12, mono=True, fill=MUTED)
    s.text(290, 312, "+ manifests", size=11, mono=True, fill=MUTED)
    for row, (label, sub) in enumerate(
        (("data file 2", "new version of row 1"), ("deletes file", "marks old row 1"),
         ("00002.metadata", "new snapshot"))
    ):
        _object(s, 380, 276 + row * 52, label, sub)
    s.box(630, 330, 170, 44, "catalog", fill=FILL_GREEN, stroke=GREEN, size=12,
          sub="00001 -> 00002")
    s.line(626, 360, 554, 398, stroke=GREEN)
    s.text(20, 456, "The swap of one pointer is the commit. Readers of 00001 still see a whole "
           "table.", size=12, anchor="start", fill=MUTED)
    return s


PICTURES = (
    (
        "07_keys.svg",
        "The bucket stores keys, not folders. Folders are drawn by tools that cut keys at a "
        "slash, the delimiter.",
        keys,
    ),
    (
        "07_requests.svg",
        "Every request names the bucket somewhere and is signed by one secret: the one whose "
        "scope is the longest prefix of the path.",
        requests,
    ),
    (
        "07_no_change_in_place.svg",
        "Objects are replaced whole, never edited. That is why Iceberg only ever adds files and "
        "commits by moving one pointer.",
        no_change_in_place,
    ),
)
