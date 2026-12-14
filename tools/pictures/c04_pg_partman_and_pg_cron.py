"""Chapter 04: the maintenance loop, and a future row that stalls it."""

from diagrams import (
    BLUE,
    FILL_BLUE,
    FILL_GREY,
    FILL_PURPLE,
    FILL_RED,
    INK,
    MUTED,
    PURPLE,
    RED,
    Svg,
)


def _month(s, x, y, name, filled, crossed=False):
    s.rect(
        x, y, 140, 56, fill=FILL_BLUE if filled else "#ffffff", stroke=RED if crossed else BLUE,
        dashed=not filled,
    )
    s.text(x + 70, y + 33, name, size=12, mono=True, fill=INK if filled else MUTED)
    if crossed:
        s.line(x + 6, y + 6, x + 134, y + 50, stroke=RED, arrow=False)
        s.line(x + 134, y + 6, x + 6, y + 50, stroke=RED, arrow=False)


def loop():
    s = Svg(
        820,
        380,
        "pg_cron runs partman.run_maintenance on a schedule. It reads premake from "
        "partman.part_config and keeps four empty partitions ahead of the newest partition with "
        "rows. Retention is crossed out: it removes old partitions without copying them, so the "
        "capstone archives them with its own procedure instead.",
    )
    s.box(20, 30, 200, 64, "cron.job", fill=FILL_BLUE, stroke=BLUE, sub="schedule '0 3 1 * *'")
    s.line(220, 62, 296, 62, stroke=BLUE)
    s.text(258, 54, "runs", size=11, fill=MUTED)
    s.box(
        300, 30, 260, 64, "partman.run_maintenance()", fill=FILL_BLUE, stroke=BLUE,
        sub="makes only what is missing",
    )
    s.line(560, 62, 616, 62, stroke=MUTED, arrow=False, dashed=True)
    s.text(588, 54, "reads", size=11, fill=MUTED)
    s.box(620, 30, 180, 64, "partman.part_config", fill=FILL_GREY, sub="premake = 4")

    s.line(430, 94, 430, 150, stroke=BLUE)
    names = ("ahead_p20990101", "ahead_p20990201", "ahead_p20990301", "ahead_p20990401",
             "ahead_p20990501")
    for index, name in enumerate(names):
        _month(s, 20 + 156 * index, 156, name, filled=index == 0)
    s.text(90, 232, "newest row: 2099-01-15", size=11, fill=MUTED)
    s.text(488, 232, "premade: four empty partitions, dashed", size=11, fill=MUTED)

    s.rect(20, 270, 370, 80, fill=FILL_RED, stroke=RED)
    s.text(205, 302, "retention = '3 years'", size=13, mono=True)
    s.text(205, 324, "detaches or drops old partitions, never copies them", size=11, fill=RED)
    s.line(30, 276, 380, 344, stroke=RED, arrow=False, width=2)
    s.line(380, 276, 30, 344, stroke=RED, arrow=False, width=2)

    s.line(394, 310, 436, 310, stroke=PURPLE)
    s.text(415, 302, "instead", size=11, fill=MUTED)
    s.box(
        440, 270, 360, 80, "CALL archive_app_events()", fill=FILL_PURPLE, stroke=PURPLE,
        sub="chapter 19: copy to Iceberg, then DROP",
    )
    return s


def stalled():
    s = Svg(
        820,
        240,
        "An event for March 2099 sits in stalled_default. Maintenance wants February to May; "
        "March cannot be created over that row, so partman skips the whole table with a "
        "WARNING and creates none of them.",
    )
    names = ("stalled_p20990101", "stalled_p20990201", "stalled_p20990301", "stalled_p20990401",
             "stalled_p20990501")
    for index, name in enumerate(names):
        _month(s, 20 + 156 * index, 30, name, filled=index == 0, crossed=index == 2)
    s.text(90, 106, "event 2: 2099-01-15", size=11, fill=MUTED)
    s.text(560, 106, "wanted by maintenance, none created", size=11, fill=MUTED)

    s.rect(332, 150, 140, 56, fill=FILL_BLUE, stroke=BLUE)
    s.text(402, 174, "stalled_default", size=12, mono=True)
    s.text(402, 192, "event 1: 2099-03-15", size=10, fill=RED)
    s.line(402, 150, 402, 90, stroke=RED)
    s.text(410, 132, "blocks", size=11, fill=RED, anchor="start")

    s.note(
        490,
        150,
        310,
        [
            (("WARNING: pg_partman maintenance", RED),),
            (("skipped partition set ...", RED),),
            (("would be violated by some row", RED),),
        ],
    )
    s.text(20, 182, "partman.check_default()", size=11, mono=True, anchor="start")
    s.text(20, 198, "lists stalled_default: 1 row", size=11, fill=MUTED, anchor="start")
    return s


PICTURES = (
    (
        "04_maintenance_loop.svg",
        "pg_cron calls run_maintenance on a schedule. partman keeps premake empty partitions "
        "ahead of the newest partition with rows. Retention would remove old partitions without "
        "copying them; the capstone archives them with its own procedure instead.",
        loop,
    ),
    (
        "04_stalled_default.svg",
        "A March 2099 event lands in the default before March exists. Maintenance cannot create "
        "March over it, so it skips the table with a WARNING and creates nothing.",
        stalled,
    ),
)
