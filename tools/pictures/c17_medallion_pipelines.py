"""Chapter 17: bronze, silver, gold and a mart, the tests at each arrow, and the watermark."""

from diagrams import (
    BLUE,
    FILL_BLUE,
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


def layers():
    s = Svg(
        820,
        392,
        "Bronze keeps every line as it landed. Silver parses, deduplicates, unnests and casts it. "
        "Gold sums revenue per day. The mart is one Parquet file for one team. Each arrow has "
        "its data tests and a row-count check",
    )
    boxes = (
        (20, "bronze", "8 raw lines", "append only, per load"),
        (225, "silver", "one row per item", "typed, no email"),
        (430, "gold", "revenue per day", "per currency"),
        (635, "mart", "sales_ke.parquet", "KES only, any engine"),
    )
    for x, name, sub, note in boxes:
        fill, stroke = (FILL_ORANGE, ORANGE) if name == "mart" else (FILL_GREEN, GREEN)
        s.box(x, 40, 165, 56, name, fill=fill, stroke=stroke, size=14, sub=sub)
        s.text(x + 82, 116, note, size=11, fill=MUTED)
    for x in (185, 390, 595):
        s.line(x + 2, 68, x + 38, 68, stroke=INK)

    s.text(20, 28, "Iceberg tables in cat.c17", size=12, anchor="start", fill=GREEN)
    s.text(800, 28, "files in the bucket", size=12, anchor="end", fill=ORANGE)

    s.text(20, 156, "Tests at each arrow", size=13, anchor="start", weight="bold")
    s.note(20, 168, 380, [
        (("bronze -> silver", INK),),
        (("json_valid, first copy per event_id", MUTED),),
        (("try_cast qty and price, else reject", MUTED),),
        (("reconcile: 4 lines in = 3 out + 1 rejected", GREEN),),
    ], fill=FILL_YELLOW)
    s.note(420, 168, 380, [
        (("silver -> gold", INK),),
        (("unique(event_id, sku)       -> []", MUTED),),
        (("not_null(order_id)          -> []", MUTED),),
        (("accepted_values(currency)   -> []", MUTED),),
    ], fill=FILL_YELLOW)
    s.text(20, 262, "The same tests on bronze fail:", size=12, anchor="start")
    s.note(20, 272, 380, [
        (("unique(event_id)            -> [('e2', 2)]", RED),),
        (("accepted_values(currency)   -> [('kes',)]", RED),),
    ], fill=FILL_RED)
    s.text(420, 262, "Rebuild = overwrite, one commit:", size=12, anchor="start")
    s.note(420, 272, 380, [
        (("BEGIN; DELETE FROM gold; INSERT ...; COMMIT", INK),),
        (("run twice -> the same table", GREEN),),
    ], fill=FILL_BLUE)
    s.rect(420, 272, 380, 40, fill="none", stroke=BLUE, width=1)

    s.text(20, 352, "A data test is a query that returns failing rows. No rows: it passes.",
           size=12, anchor="start", fill=MUTED)
    s.text(20, 372, "INSERT INTO twice doubles gold. CREATE OR REPLACE is refused on Iceberg.",
           size=12, anchor="start", fill=MUTED)
    return s


def watermark():
    s = Svg(
        820,
        360,
        "Load 2 brings order 4 from 2 December and order 5, which happened at 08:00 on 1 "
        "December. A watermark on event time sits at 11:00 on 1 December and skips order 5. A "
        "watermark on load time takes all of load 2, and gold recomputes 1 December",
    )
    s.text(20, 28, "Event time", size=13, anchor="start", weight="bold")
    s.line(20, 80, 800, 80, stroke=MUTED, width=1)
    points = ((90, "08:00", "order 5", RED), (250, "09:00", "order 1", INK),
              (410, "11:00", "order 2", INK), (690, "2 Dec 10:00", "order 4", INK))
    for x, at, label, color in points:
        s.circle(x, 80, 6, fill=FILL_GREEN if color == INK else FILL_RED,
                 stroke=GREEN if color == INK else RED)
        s.text(x, 64, label, size=11, mono=True, fill=color)
        s.text(x, 100, at, size=10, fill=MUTED)
    s.line(450, 46, 450, 112, stroke=RED, arrow=False, dashed=True, width=2)
    s.text(456, 122, "event-time watermark: order 5 skipped", size=11, anchor="start",
           fill=RED, mono=True)

    s.text(20, 168, "Load time", size=13, anchor="start", weight="bold")
    s.rect(40, 186, 330, 44, fill=FILL_GREEN, stroke=GREEN)
    s.text(205, 212, "load 1 (2 Dec 01:00): e1 e2 e2 e3 oops", size=11, mono=True)
    s.rect(430, 186, 350, 44, fill=FILL_GREEN, stroke=GREEN)
    s.text(605, 212, "load 2 (3 Dec 01:00): e4 e5 e2", size=11, mono=True)
    s.line(400, 176, 400, 240, stroke=GREEN, arrow=False, dashed=True, width=2)
    s.text(406, 252, "load-time watermark: all of load 2", size=11, anchor="start",
           fill=GREEN, mono=True)

    s.note(20, 280, 780, [
        (("e2 again: ", INK), ("skip event ids already in silver", MUTED)),
        (("e5 is for 1 December: ", INK), ("delete and rebuild every gold day the new rows touch",
                                          MUTED)),
        (("1 Dec KES: 2 orders, 20.50 -> 3 orders, 34.50", GREEN),),
    ], fill=FILL_YELLOW)
    return s


PICTURES = (
    (
        "17_layers.svg",
        "Bronze, silver, gold and a mart, with the data tests that run at each arrow and the "
        "overwrite that makes a rebuild idempotent.",
        layers,
    ),
    (
        "17_watermark.svg",
        "The same two loads on two clocks. Only a load-time watermark catches the late order, and "
        "gold must recompute the old day it lands in.",
        watermark,
    ),
)
