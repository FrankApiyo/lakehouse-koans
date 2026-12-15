"""Chapter 21: the Debezium pipeline, the change event envelope, and chapter 16's parts mapped."""

from diagrams import (
    BLUE,
    FILL_BLUE,
    FILL_GREEN,
    FILL_GREY,
    FILL_YELLOW,
    GREEN,
    INK,
    MUTED,
    Svg,
)

WHITE = "#ffffff"


def _postgres(s):
    s.rect(20, 50, 190, 200, fill=FILL_BLUE, stroke=BLUE)
    s.text(115, 70, "Postgres", size=13, weight="bold")
    s.rect(35, 84, 160, 28, fill=WHITE, stroke=BLUE, width=1)
    s.text(115, 102, "WAL: B I U C B D C", size=10, mono=True)
    s.box(35, 126, 160, 44, "slot c21_parts", fill=FILL_GREEN, stroke=GREEN, size=11,
          sub="confirmed_flush_lsn")
    s.box(35, 190, 160, 44, "publication c21_parts", fill=WHITE, stroke=BLUE, size=11,
          sub="table c21.buses")


def _connect(s):
    s.rect(265, 50, 200, 200, fill=FILL_GREY, stroke=INK)
    s.text(365, 70, "Kafka Connect", size=13, weight="bold")
    s.text(365, 86, "JVM 1, REST API on :8083", size=10, fill=MUTED)
    s.box(280, 100, 170, 52, "Debezium task 0", fill=WHITE, size=11, sub="snapshot r, then c u d")
    s.box(280, 172, 170, 52, "POST /connectors", fill=WHITE, size=11, sub="the connector is JSON config")


def _broker(s):
    s.rect(535, 50, 265, 300, fill=FILL_YELLOW, stroke=MUTED)
    s.text(667, 70, "Kafka broker", size=13, weight="bold")
    s.text(667, 86, "JVM 2", size=10, fill=MUTED)
    s.text(550, 110, "c21_parts.c21.buses", size=11, anchor="start", mono=True)
    for row, (first, second) in enumerate(((1, 4), (2, 5), (3, 6))):
        y = 122 + row * 32
        s.text(550, y + 16, f"p{row}", size=11, anchor="start", mono=True)
        cells = [f"{key}{op}" for key in (first, second) for op in "cuu"]
        for i, label in enumerate(cells):
            s.rect(578 + i * 34, y, 30, 22, fill=WHITE, stroke=MUTED, width=1)
            s.text(593 + i * 34, y + 15, label, size=10, mono=True)
    s.text(667, 238, "one key, one partition, in order", size=10, fill=MUTED)
    s.rect(550, 266, 235, 70, fill=WHITE, stroke=MUTED, width=1)
    s.text(667, 286, "koans_connect_offsets", size=11, mono=True)
    s.text(667, 303, "cleanup.policy=compact", size=10, mono=True, fill=MUTED)
    s.text(667, 322, '{"lsn": ..., "lsn_commit": ...}', size=10, mono=True)


def pipeline():
    s = Svg(
        820,
        470,
        "Postgres keeps WAL for the slot c21_parts. The Debezium task inside Kafka Connect reads "
        "the slot with pgoutput and writes events to topic partitions on the Kafka broker, one key "
        "per partition in order. Connect flushes the last LSN to the compacted topic "
        "koans_connect_offsets every 60 seconds and on stop, and Debezium then confirms the slot. "
        "Consumer groups a and b read the same partitions and each commits its own offsets",
    )
    s.text(410, 26, "Debezium: three bookmarks between Postgres and your consumer", size=13,
           weight="bold")
    _postgres(s)
    _connect(s)
    _broker(s)
    s.line(197, 140, 278, 140)
    s.text(237, 133, "pgoutput", size=10, mono=True)
    s.line(278, 160, 197, 160, stroke=GREEN, dashed=True)
    s.text(237, 176, "confirm", size=10, mono=True, fill=GREEN)
    s.line(452, 126, 562, 126)
    s.text(500, 119, "events", size=10, mono=True)
    s.line(365, 250, 365, 300, arrow=False)
    s.line(365, 300, 548, 300)
    s.text(456, 294, "offset flush", size=10, mono=True)
    s.text(456, 316, "every 60 s, and on stop", size=10, fill=MUTED)
    s.line(548, 330, 300, 330, stroke=GREEN, arrow=False, dashed=True)
    s.line(300, 330, 300, 252, stroke=GREEN, dashed=True)
    s.text(424, 346, "the flushed LSN is what Debezium confirms", size=10, fill=GREEN)

    for x, name, sub in ((535, "group a", "commits its offsets"), (675, "group b", "its own offsets")):
        s.line(x + 62, 350, x + 62, 376)
        s.box(x, 378, 125, 50, name, fill=WHITE, size=11, sub=sub)

    s.note(20, 362, 480, [
        (("slot: ", GREEN), ("what Debezium confirmed (chapter 15)", MUTED)),
        (("offsets topic: ", INK), ("the LSN Connect last flushed", MUTED)),
        (("group offsets: ", INK), ("what each consumer group committed", MUTED)),
        (("a crash between them replays; it never skips", INK),),
    ])
    return s


HEAD_Y = 62
COLUMNS = (
    (20, 90, "key"),
    (120, 40, "op"),
    (170, 200, "before, DEFAULT"),
    (380, 210, "before, FULL"),
    (600, 200, "after"),
)


def _row(s, y, cells, fills):
    for (x, w, _), text, fill in zip(COLUMNS, cells, fills):
        s.rect(x, y, w, 34, fill=fill, stroke=MUTED, width=1)
        s.text(x + w / 2, y + 21, text, size=10, mono=True, fill=MUTED if text == "null" else INK)


def envelope():
    s = Svg(
        820,
        420,
        "The messages for one row of c21.towns: insert, rename, delete. Each has a key, the "
        "primary key, and a value with op, before and after. With REPLICA IDENTITY DEFAULT the "
        "update's before is null and the delete's before holds only the key; with FULL both hold "
        "the old row. After the delete comes a tombstone: the same key with a null value",
    )
    s.text(410, 26, "The change event envelope, and what REPLICA IDENTITY changes", size=13,
           weight="bold")
    for x, w, label in COLUMNS:
        s.text(x + w / 2, HEAD_Y, label, size=11, weight="bold")
    key = '{"id": 1}'
    kisumu = '{"id": 1, "name": "Kisumu"}'
    lamu = '{"id": 1, "name": "Lamu"}'
    plain = (WHITE, WHITE, FILL_BLUE, FILL_GREEN, WHITE)
    _row(s, 74, (key, "c", "null", "null", kisumu), plain)
    _row(s, 116, (key, "u", "null", kisumu, lamu), plain)
    _row(s, 158, (key, "d", '{"id": 1, "name": null}', lamu, "null"), plain)
    s.rect(20, 200, 90, 34, fill=WHITE, stroke=MUTED, width=1)
    s.text(65, 221, key, size=10, mono=True)
    s.rect(120, 200, 680, 34, fill=FILL_GREY, stroke=MUTED, width=1, dashed=True)
    s.text(460, 221, "value = null: a tombstone, so log compaction can drop key 1", size=10,
           mono=True)

    s.text(20, 266, "Every value also carries source and ts_ms:", size=12, anchor="start",
           weight="bold")
    s.note(20, 276, 780, [
        (("source.lsn      ", INK), ("WAL byte position as a number; rises within the stream", MUTED)),
        (("source.txId     ", INK), ("the same for every row of one transaction", MUTED)),
        (('source.snapshot ', INK), ('"first", "true", "last" for op r; "false" after', MUTED)),
        (("ts_ms           ", INK), ("when Connect handled it; never assert on it", MUTED)),
    ], fill=WHITE)
    s.text(20, 368, "UPDATE ... SET id = 3 WHERE id = 1 sends three messages:", size=12,
           anchor="start", weight="bold")
    s.text(20, 390, 'd (key 1, header __debezium.newkey), tombstone (key 1), c (key 3)', size=11,
           anchor="start", mono=True)
    return s


PAIRS = (
    (("start_capture()", "slot and snapshot in one transaction"),
     ("snapshot.mode initial", "op r rows, all at one source.lsn")),
    (("changes(): test_decoding", "text lines parsed by columns()"),
     ("pgoutput + JSON envelope", "before, after, op, source")),
    (("cat.c16.checkpoints", "last applied commit LSN"),
     ("koans_connect_offsets", "lsn and lsn_commit per connector")),
    (("confirm(): slot_advance", "only after the batch is safe"),
     ("confirmed_flush_lsn", "moved by Debezium after an offset flush")),
    (("apply_batch(): one MERGE", "by key, skips commit LSNs already applied"),
     ("your consumer", "upsert by key: an event can come twice")),
    (("_deleted = true row", "a soft delete kept in the target"),
     ("tombstone message", "same key, null value, for compaction")),
    (("one Python process", "reads the slot with SQL"),
     ("Kafka broker + Connect", "two JVMs, about 1 GB of RAM here")),
)


def by_hand():
    s = Svg(
        820,
        440,
        "Chapter 16's hand-built parts on the left, Debezium's on the right. start_capture becomes "
        "snapshot.mode initial; test_decoding parsing becomes the JSON envelope; the checkpoints "
        "table becomes the koans_connect_offsets topic; confirming the slot happens after an "
        "offset flush; the MERGE by key becomes your consumer's upsert; the soft-delete row "
        "becomes a tombstone message; one Python process becomes a broker and a Connect worker",
    )
    s.text(205, 30, "Chapter 16, by hand", size=13, weight="bold")
    s.text(615, 30, "Debezium", size=13, weight="bold")
    for row, (left, right) in enumerate(PAIRS):
        y = 46 + row * 54
        s.box(20, y, 370, 44, left[0], fill=FILL_BLUE, stroke=BLUE, size=11, sub=left[1])
        s.box(430, y, 370, 44, right[0], fill=FILL_GREY, stroke=INK, size=11, sub=right[1])
        s.line(392, y + 22, 428, y + 22)
    return s


PICTURES = (
    (
        "21_pipeline.svg",
        "The pipeline: the slot feeds the Debezium task in Kafka Connect, the task writes topic "
        "partitions, groups read them. The offsets topic is what lets Debezium confirm the slot.",
        pipeline,
    ),
    (
        "21_envelope.svg",
        "One row's messages, c, u, d and the tombstone, and what REPLICA IDENTITY puts in before.",
        envelope,
    ),
    (
        "21_by_hand.svg",
        "Chapter 16's hand-built steps, and the Debezium part that does each one.",
        by_hand,
    ),
)
