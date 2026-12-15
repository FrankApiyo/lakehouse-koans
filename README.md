# Lakehouse koans

Koans for the pattern that keeps Postgres small: hot data stays in Postgres, cold data moves to
Iceberg files in object storage, and Postgres still queries it all. On the way there you meet
what the words mean (lake, swamp, lakehouse, catalog), how Postgres stores rows, how Parquet and
Iceberg store files, how change data capture reads the WAL, and how DuckDB queries all of it.

Every file in `koans/` is a chain of small pytest tests with a blank in each one. Fill the blank,
run, read the next meditation. Each chapter opens with a lesson, and `lessons/index.html` shows
every lesson with pictures. Open it in a browser beside your editor.

## The stack

The koans talk to real services in Docker, started for you the first time a chapter needs them:

| Service | Port | What it is | When it runs |
|---|---|---|---|
| pg | 55432 | Postgres 18 with pg_duckdb, pg_partman, pg_cron | always |
| s3 | 59000 (console 59001) | Silo, an S3-compatible store; bucket `lake` | always |
| lakekeeper | 58181 | Iceberg REST catalog | from the catalog chapters |
| lake-pg | 55433 | Postgres with pg_lake, and its DuckDB sidecar | chapters 18 to 20 |
| kafka, connect | 59094, 58083 | Kafka and Debezium Connect | chapter 21 |

Everything listens on 127.0.0.1 only, with throwaway passwords.

The stack is built to fit a 16 GB laptop: Docker needs about 2 GB of RAM for the usual chapters,
and DuckDB is capped at 1 GB inside Postgres and 2 GB in pg_lake's sidecar. The images take about
1.5 GB of disk. The pg_lake images take about 6 GB more, so they are downloaded only when you
reach chapter 18: run `./meditate --pull-lake`, which checks your free disk first.
`./meditate --remove-lake` prints the command that frees that space again afterwards.

## Setup

You need Docker, [uv](https://docs.astral.sh/uv/) and Python 3.13 or newer.

```sh
git clone https://github.com/FrankApiyo/lakehouse-koans.git
cd lakehouse-koans
uv venv
uv pip install -r pyproject.toml
./meditate
```

## The loop

`./meditate` runs the chapters in order and stops at the first koan that does not pass:

```
------------------------------- The master says --------------------------------
Meditate on koans/00_about_koans_test.py:34
    Replace __ with whatever makes the assertion true, save, run again.
0 of 8 koans answered.
Lesson and pictures: lessons/index.html#c00
```

Go to that line, read the meditation, fill the blank, save, run again. `./meditate 07` runs only
chapter 07. `./meditate --down` stops every container and deletes its data.

A plain `__` stands for a value. A `__()` on a line of its own stands for code you write, often a
SQL statement; the meditation says what it must do.

## Chapters

See `docs/superpowers/specs/2026-12-14-lakehouse-koans-design.md` for the whole plan.

## For maintainers

`source/` holds the answers. `python tools/generate.py` writes `koans/` and `solutions/`,
`python tools/diagrams.py` draws the pictures from `tools/pictures/`, and
`python tools/lessons.py` builds the lessons page. `pytest tests/` proves every blank fails alone
and every solution passes; it needs the whole stack, so CI runs it.

## Licence

Code under Apache 2.0 (`LICENSE`); lessons and pictures under CC BY 4.0 (`LICENSE-lessons`).
