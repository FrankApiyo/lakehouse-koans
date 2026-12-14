"""Chapter 16: where the snapshot meets the stream, and the apply loop with its crash points."""

from diagrams import (
    BLUE,
    FILL_BLUE,
    FILL_GREEN,
    FILL_GREY,
    FILL_RED,
    FILL_YELLOW,
    GREEN,
    INK,
    MUTED,
    RED,
    Svg,
)


def _timeline(s, y, title, sub):
    s.text(20, y, title, size=13, anchor="start", weight="bold")
    s.text(20, y + 16, sub, size=11, anchor="start", fill=MUTED, mono=True)
    s.line(20, y + 64, 800, y + 64, stroke=MUTED, arrow=True, width=1)
    for x, label in ((150, "row 1, 2"), (420, "row 3"), (650, "row 4")):
        s.line(x, y + 58, x, y + 70, stroke=MUTED, arrow=False, width=1)
        s.text(x, y + 84, label, size=10, fill=MUTED, mono=True)


def snapshot_and_stream():
    s = Svg(
        820,
        470,
        "Three ways to start a capture on a WAL timeline. Snapshot then slot loses row 3. Slot "
        "then snapshot copies row 3 twice. One transaction that makes the slot with SNAPSHOT "
        "use reads the snapshot at the consistent point, and the stream starts there",
    )
    _timeline(s, 26, "Snapshot, then slot", "SELECT * ... ; pg_create_logical_replication_slot")
    s.rect(30, 52, 250, 24, fill=FILL_BLUE, stroke=BLUE)
    s.text(155, 69, "snapshot: 1, 2", size=11, mono=True)
    s.rect(560, 52, 230, 24, fill=FILL_GREEN, stroke=GREEN)
    s.text(675, 69, "stream: 4", size=11, mono=True)
    s.rect(300, 52, 240, 24, fill=FILL_RED, stroke=RED, dashed=True)
    s.text(420, 69, "row 3: in neither", size=11, mono=True, fill=RED)

    _timeline(s, 166, "Slot, then snapshot", "pg_create_logical_replication_slot ; SELECT * ...")
    s.rect(30, 192, 500, 24, fill=FILL_BLUE, stroke=BLUE)
    s.text(200, 209, "snapshot: 1, 2, 3", size=11, mono=True)
    s.rect(300, 220, 490, 20, fill=FILL_GREEN, stroke=GREEN)
    s.text(545, 234, "stream: 3, 4", size=11, mono=True)
    s.text(420, 209, "row 3 twice", size=11, mono=True, fill=RED)

    _timeline(s, 306, "One transaction", "BEGIN ... READ ONLY; CREATE_REPLICATION_SLOT ... (SNAPSHOT 'use')")
    s.rect(30, 332, 260, 24, fill=FILL_BLUE, stroke=BLUE)
    s.text(160, 349, "snapshot: 1, 2", size=11, mono=True)
    s.rect(290, 332, 500, 24, fill=FILL_GREEN, stroke=GREEN)
    s.text(540, 349, "stream: 3, 4", size=11, mono=True)
    s.line(290, 328, 290, 392, stroke=INK, arrow=False, width=2)
    s.text(296, 405, "consistent point", size=11, mono=True, anchor="start")

    s.note(20, 418, 780, [
        (("the snapshot holds every row committed before the point; ", INK),
         ("the stream holds every commit after it", MUTED)),
        (("each row arrives once ", INK), ("whatever is written while the copy runs", MUTED)),
    ], fill=FILL_YELLOW)
    return s


def _step(s, x, y, number, title, sub, fill=FILL_GREY, stroke=INK):
    s.box(x, y, 170, 52, title, fill=fill, stroke=stroke, size=12, sub=sub)
    s.circle(x, y, 11, fill="#ffffff", stroke=stroke)
    s.text(x, y + 4, number, size=11, weight="bold")


def _loop(s, y, steps, crash_after, crash_label, outcome, good):
    xs = (30, 230, 430, 630)
    for x, (number, title, sub, fill, stroke) in zip(xs, steps):
        _step(s, x, y, number, title, sub, fill, stroke)
    for left in xs[:-1]:
        s.line(left + 172, y + 26, left + 196, y + 26, stroke=INK)
    crash_x = xs[crash_after] + 184
    s.line(crash_x, y - 12, crash_x, y + 64, stroke=RED, arrow=False, dashed=True, width=2)
    s.text(crash_x, y + 82, crash_label, size=11, fill=RED, mono=True)
    s.text(20, y + 106, outcome, size=12, anchor="start", fill=GREEN if good else RED)


def apply_loop():
    s = Svg(
        820,
        420,
        "The apply loop: read a batch from the slot, apply it and record its commit LSN in one "
        "Iceberg commit, then confirm the slot. Confirm first and a crash loses the batch. "
        "Confirm last and a crash replays it, and the recorded LSN skips it",
    )
    read = ("1", "read batch", "peek_changes", FILL_BLUE, BLUE)
    confirm = ("4", "confirm slot", "slot_advance(lsn)", FILL_BLUE, BLUE)
    apply = ("2", "apply", "one MERGE", FILL_GREEN, GREEN)
    record = ("3", "record LSN", "checkpoints", FILL_GREEN, GREEN)

    s.text(20, 28, "Confirm first", size=13, anchor="start", weight="bold")
    _loop(
        s, 54, (read, (confirm[0], *confirm[1:]), apply, record), 1, "crash",
        "restart: the slot sends nothing, the target never gets the batch. Lost.", good=False,
    )

    s.text(20, 218, "Confirm last", size=13, anchor="start", weight="bold")
    _loop(
        s, 244, (read, apply, record, confirm), 2, "crash",
        "restart: the slot sends the batch again; commit_lsn <= last_applied, so it is skipped.",
        good=True,
    )
    s.rect(222, 232, 380, 76, fill="none", stroke=GREEN, dashed=True)
    s.text(415, 324, "one Iceberg commit: data + checkpoint", size=11, fill=GREEN, mono=True)
    s.text(20, 404, "Mark progress with the commit LSN: the stream comes in commit order.",
           size=12, anchor="start", fill=MUTED)
    return s


PICTURES = (
    (
        "16_snapshot_and_stream.svg",
        "Where the copy and the change stream meet. Only the one-transaction start puts every row "
        "in exactly one of them.",
        snapshot_and_stream,
    ),
    (
        "16_apply_loop.svg",
        "The apply loop with its crash points. Confirming the slot last turns a crash into a "
        "replay, and the checkpoint turns the replay into a no-op.",
        apply_loop,
    ),
)
