"""Chapter 15: the WAL as a tape, a slot as a bookmark on it, and what a forgotten slot keeps."""

from diagrams import (
    BLUE,
    FILL_BLUE,
    FILL_GREY,
    FILL_RED,
    GREEN,
    INK,
    MUTED,
    RED,
    Svg,
)

WHITE = "#ffffff"


def cells(s, x, y, labels, stroke=BLUE, fill=WHITE, width=70, fade=False):
    for i, label in enumerate(labels):
        s.rect(x + i * (width + 5), y, width, 30, fill=fill, stroke=MUTED if fade else stroke,
               width=1)
        s.text(x + i * (width + 5) + width / 2, y + 20, label, size=11, mono=True,
               fill=MUTED if fade else INK)


def bookmark(s, x, top, bottom):
    s.line(x, top, x, bottom, stroke=GREEN, width=2.5)


def wal_tape():
    s = Svg(
        820,
        420,
        "Top: the WAL as a tape cut into 16 MB segments, with LSNs 0/1000000, 0/2000000 and "
        "0/3000000 at the boundaries. Records BEGIN, INSERT, COMMIT follow one another; "
        "pg_current_wal_lsn() is where Postgres writes next. A slot is a green bookmark on the "
        "tape. Bottom left: peek reads the three lines after the bookmark twice and the "
        "bookmark stays. Bottom right: get reads them once and the bookmark moves past COMMIT, "
        "so a second get returns nothing",
    )
    s.text(410, 24, "The WAL is a tape; a slot is a bookmark on it", size=13, weight="bold")
    s.line(296, 38, 296, 78, stroke=GREEN, width=2.5)
    s.text(304, 48, "slot c15_peek", size=11, anchor="start", mono=True, fill=GREEN)
    s.line(768, 38, 768, 78)
    s.text(760, 48, "pg_current_wal_lsn()", size=11, anchor="end", mono=True)
    for centre in (156, 410, 663):
        s.text(centre, 70, "16 MB segment", size=10, fill=MUTED)

    s.rect(30, 80, 760, 60, fill=FILL_BLUE, stroke=BLUE)
    for x in (283, 536):
        s.line(x, 80, x, 140, stroke=BLUE, arrow=False, dashed=True, width=1)
    cells(s, 45, 95, ("BEGIN", "UPDATE", "COMMIT"), fade=True)
    cells(s, 300, 95, ("BEGIN", "INSERT", "COMMIT"))
    cells(s, 545, 95, ("BEGIN", "INSERT", "COMMIT"), fade=True)
    for x, lsn in ((30, "0/1000000"), (283, "0/2000000"), (536, "0/3000000")):
        s.text(x, 158, lsn, size=10, anchor="start", mono=True, fill=BLUE)
    s.text(790, 158, "an LSN is a byte offset, in hex", size=10, anchor="end", fill=MUTED)

    panels = (
        (30, "peek: read, the bookmark stays", 62,
         ("1st peek → 3 lines", "2nd peek → 3 lines")),
        (420, "get: read, the bookmark moves", 298, ("1st get → 3 lines", "2nd get → 0 lines")),
    )
    for left, title, mark, results in panels:
        s.rect(left, 190, 370, 210, fill=WHITE, stroke=MUTED, width=1)
        s.text(left + 185, 214, title, size=12, weight="bold")
        cells(s, left + 70, 236, ("BEGIN", "INSERT", "COMMIT"))
        bookmark(s, left + mark, 228, 274)
        for row, line in enumerate(results):
            s.text(left + 185, 300 + row * 20, line, size=11, mono=True)
    s.text(215, 380, "pg_logical_slot_peek_changes", size=10, mono=True, fill=MUTED)
    s.text(605, 380, "pg_logical_slot_get_changes", size=10, mono=True, fill=MUTED)
    return s


def segments(s, y, count, kept, label_kept, fill_kept):
    for i in range(count):
        x = 30 + i * 95
        held = i < kept
        s.rect(x, y, 85, 44, fill=fill_kept if held else FILL_GREY,
               stroke=RED if held and fill_kept == FILL_RED else MUTED, width=1)
        s.text(x + 42, y + 27, "16 MB", size=10, mono=True, fill=INK if held else MUTED)
    s.text(30, y + 64, label_kept, size=11, anchor="start", fill=MUTED)


def forgotten_slot():
    s = Svg(
        820,
        330,
        "Top: slot c15_forgotten has restart_lsn at the left. Postgres keeps every 16 MB "
        "segment from there to pg_current_wal_lsn(), and the run grows with every write because "
        "nobody reads the slot. max_slot_wal_keep_size is -1, so nothing caps it, and "
        "safe_wal_size is NULL. Bottom: after pg_drop_replication_slot, the old segments are "
        "free to be recycled at a checkpoint",
    )
    s.text(410, 24, "A slot nobody reads pins the WAL", size=13, weight="bold")
    s.line(30, 38, 30, 66, stroke=GREEN, width=2.5)
    s.text(38, 50, "restart_lsn of c15_forgotten", size=11, anchor="start", mono=True,
           fill=GREEN)
    s.line(780, 38, 780, 66)
    s.text(772, 50, "pg_current_wal_lsn()", size=11, anchor="end", mono=True)
    segments(s, 70, 8, 8, "kept: pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn) grows with "
             "every write", FILL_RED)
    s.note(30, 150, 760, [
        (("max_slot_wal_keep_size = -1", INK), ("   no limit, so the disk fills", RED)),
        (("safe_wal_size = NULL", INK), ("            Postgres sets no bound", RED)),
    ], fill=WHITE)

    s.text(30, 220, "pg_drop_replication_slot('c15_forgotten')", size=11, anchor="start",
           mono=True, fill=BLUE)
    segments(s, 232, 8, 0, "nothing holds them: a checkpoint can recycle the old segments",
             FILL_RED)
    return s


def commit_order():
    s = Svg(
        820,
        360,
        "Transaction A inserts first. Transaction B inserts and commits. A commits last. A "
        "third transaction inserts and rolls back. The stream on the right shows B whole, "
        "BEGIN to COMMIT, then A whole, and nothing from the rollback",
    )
    a, b, c = 110, 312, 514
    s.lifeline(a, 20, 300, "transaction A", "first connection")
    s.lifeline(b, 20, 300, "transaction B", "pg, autocommit")
    s.lifeline(c, 20, 300, "transaction C", "rolls back")
    s.note(a - 90, 86, 180, [(("INSERT 'A begun first'", INK),)], fill=WHITE)
    s.note(b - 90, 126, 180, [(("INSERT 'B begun second'", INK),)], fill=WHITE)
    s.note(b - 90, 166, 180, [(("COMMIT", GREEN),)], fill=WHITE)
    s.note(a - 90, 206, 180, [(("COMMIT", GREEN),)], fill=WHITE)
    s.note(c - 90, 126, 180, [(("INSERT 'never'", MUTED),)], fill=WHITE)
    s.note(c - 90, 166, 180, [(("ROLLBACK", RED),)], fill=WHITE)

    s.rect(624, 20, 176, 280, fill=FILL_BLUE, stroke=BLUE)
    s.text(712, 42, "the slot's stream", size=12, weight="bold")
    lines = (("BEGIN", MUTED), ("INSERT B", INK), ("COMMIT", MUTED), ("BEGIN", MUTED),
             ("INSERT A", INK), ("COMMIT", MUTED))
    for row, (text, colour) in enumerate(lines):
        s.text(640, 74 + row * 26, text, size=12, anchor="start", mono=True, fill=colour)
    s.text(712, 248, "C never appears", size=11, fill=RED)
    s.text(410, 336, "changes arrive whole, in commit order, not in the order they were made",
           size=11, fill=MUTED)
    return s


PICTURES = (
    (
        "15_wal_tape.svg",
        "The WAL is one tape of 16 MB segments, and an LSN is a byte offset on it. A slot is a "
        "bookmark: peek reads without moving it, get moves it past what it read.",
        wal_tape,
    ),
    (
        "15_commit_order.svg",
        "Logical decoding sends each transaction whole, in commit order. A rolled-back "
        "transaction never reaches the stream.",
        commit_order,
    ),
    (
        "15_forgotten_slot.svg",
        "Postgres keeps every WAL segment from a slot's restart_lsn on. With no reader and no "
        "max_slot_wal_keep_size, the kept WAL grows until the disk is full.",
        forgotten_slot,
    ),
)
