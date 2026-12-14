# Lakehouse koans: design

Date: 2026-12-14. Repo: `~/gitrepos/lakehouse-koans`, public on GitHub as
FrankApiyo/lakehouse-koans.

## Intent

Koans that teach the pattern "Postgres + DuckDB + Iceberg keeps Postgres small: hot data stays in
Postgres, cold data moves to Iceberg files in object storage, and Postgres still queries it all",
and the modern-data-stack ideas around it: what a lake, warehouse, lakehouse and catalog are, how
change data capture works, and how table formats keep files consistent.

Success means that after the course a learner can:
- say exactly what "data lake", "lakehouse", "data swamp", "catalog" and similar words mean, and
  which piece turns one into the next;
- open an Iceberg table in a bucket and explain every file in it;
- explain how a row moves from a Postgres heap page to a Parquet file, and how a query finds it;
- build hot/cold tiering with pg_lake and say what makes the move atomic;
- read a WAL change stream by hand and explain what Debezium or Estuary do on top of it.

## Format

Same shape as oidc-koans:
- Python and pytest. `source/` holds the answers, written `_a(value)` for a value and
  `# >>> answer` / `# <<<` for code. `tools/generate.py` writes `koans/` with blanks and
  `solutions/` with answers.
- `__` is a value blank. `__()` is a code blank. A code blank here is often a SQL string the
  learner writes, run against the real stack.
- The runner stops at the first failure and prints "The master says" with the file, line and
  meditation.
- Each chapter opens with a lesson that ends in "Read more" links. Source videos are linked with
  timestamps. `lessons/index.html` gathers every lesson.
- Refusal koans sit beside acceptance koans, so a check that refuses everything still fails.
- Pictures keep the course engaging (the learner asked for them): every chapter has at least one
  SVG that shows the mechanism it teaches, drawn from `tools/pictures/cNN_*.py`. The lessons page
  shows them beside the lesson, and the runner's footer links the chapter's section.

Unlike oidc-koans, the course is not offline. The point is to watch real Postgres, DuckDB and
Iceberg behave, so the koans talk to containers.

## The stack

One `compose.yaml` with profiles. Each chapter starts only what it needs, and `./meditate` starts
the right profile.

| Profile | Services | Images, arm64 |
|---|---|---|
| core | Postgres 18 + pg_duckdb, Silo (S3), bucket init | `pgduckdb/pgduckdb:18-v1.2.3`, `pgsty/silo` |
| catalog | core + Lakekeeper (its state in the core Postgres) | `quay.io/lakekeeper/catalog:v0.15.3` |
| lake | pg_lake Postgres + pgduck_server + Silo | `ghcr.io/frankapiyo/pg_lake`, `ghcr.io/frankapiyo/pgduck-server`, built by `.github/workflows/pg_lake-image.yml` |
| cdc (optional) | core + Kafka (KRaft) + Debezium | only for the Debezium bonus chapter |

DuckDB itself runs in the test process through the `duckdb` Python package.

Smoke-tested on 2026-12-14: the core and catalog profiles started, Postgres wrote 10,000 rows to
S3 as Parquet and read them back, and Lakekeeper created a warehouse on the bucket.

### Resource limits

The learner's machine has 16 GB of RAM, 8 GB of it given to Docker, and little free disk.
- Only one profile runs at a time. `./meditate` stops the previous one.
- DuckDB memory is capped: `duckdb.memory_limit=1GB` in pg_duckdb, `--memory_limit=2GB` for
  pgduck_server.
- Data sets stay small, in the tens of thousands of rows. The lessons are about mechanics, not
  scale.
- No StarRocks, Spark, Trino or Polaris. They are JVM-heavy, and other engines cover the same ideas.
- `./meditate --down` stops everything and removes volumes. The README says how much disk the
  images take.
- The pg_lake pair is about 6 GB on disk (an upstream developer build with debug symbols and
  assertions), and only chapters 18 to 20 use it. It is pulled on demand: the first time a learner
  reaches chapter 18, `./meditate` says how big the download is, checks free disk, and asks
  before pulling. After chapter 20 it prints the `docker rmi` line that frees the space again.
  The images stay as upstream builds them; they are not slimmed.

## Curriculum

Five parts and 21 chapters, planned as seven mornings.

### Part I: Postgres and the words

- **00 About koans.** How a blank, the runner and the stack work.
- **01 Words people use.** Database (OLTP), warehouse (OLAP), lake, swamp, lakehouse, catalog,
  mart, medallion layers, and "pond" or "puddle" as slang, not a standard. Koans give a setup and
  ask which word it is, and what is missing to make it the next one.
- **02 Rows, pages and bloat.** Heap pages, MVCC, dead tuples, VACUUM,
  `pg_total_relation_size`. Why a big table hurts.
- **03 Partitioning.** Range partitions, pruning in `EXPLAIN`, `DETACH`/`DROP` against
  `DELETE`, the default partition.
- **04 pg_partman and pg_cron.** `create_parent`, premake, maintenance, scheduled jobs. Why
  partman's own retention would lose data in the capstone.

### Part II: DuckDB, files and object storage

- **05 DuckDB.** Querying files directly, `ATTACH` to Postgres, reserved words such as `at`.
- **06 Parquet.** Row groups, min/max statistics, compression, sort order and predicate
  pushdown. Size against the heap.
- **07 Object storage.** The S3 API on Silo: buckets, prefixes, path style, DuckDB secrets.
- **08 pg_duckdb.** `read_parquet` and `COPY ... TO 's3://...'` from Postgres, and pushdown in
  `EXPLAIN`. Why one transaction cannot write both a heap table and a DuckDB table.
- **09 Arrow and ADBC.** Columnar transport from Postgres into DuckDB without row conversion.

### Part III: Table formats

- **10 Iceberg anatomy.** The metadata JSON, then the manifest list, then manifests with column
  stats, then data files. Every file is opened from the bucket.
- **11 Catalogs.** The pointer swap is the commit. The Lakekeeper REST catalog, two engines on
  one table, and why files without a catalog are a swamp.
- **12 Snapshots.** Time travel, rollback, schema evolution by field ID, partition evolution.
- **13 Deletes and maintenance.** Positional deletes, deletion vectors, copy-on-write against
  merge-on-read, expiring snapshots, orphan files, small files and compaction. Erasing data for
  real.
- **14 DuckLake.** The catalog as Postgres tables, inlining of small inserts, `CHECKPOINT`, and
  sorted tables. Compared with Iceberg.

### Part IV: Moving data

- **15 The WAL and logical decoding.** `wal_level=logical`, publications, replication slots,
  `pg_logical_slot_get_changes`, and why a forgotten slot fills a disk.
- **16 CDC by hand.** A small consumer turns the change stream into Parquet or DuckLake: the
  initial snapshot plus the stream, keys, ordering, idempotency, deletes. Data contracts and
  dropping PII in flight, which is what Estuary derivations do.
- **17 Medallion pipelines.** Bronze, silver and gold layers in DuckDB SQL, with assertions as
  data tests.

### Part V: The pattern

- **18 pg_lake.** `USING iceberg`, the Postgres/pgduck_server split, query pushdown, and
  transactional writes with the Postgres-backed catalog.
- **19 Capstone: hot/cold tiering.** pg_lake's archive recipe end to end: partitions, the atomic
  move, late rows from the default partition, pg_cron, and queries over hot, cold and both.
- **20 Mirror, don't move.** pg_incremental, pg_mooncake, and external CDC. Trade-offs against
  chapter 19.

Optional bonus: **21 Debezium**, the same change stream as chapter 15, now through Kafka.

## Sources

The research behind this design is the "Research notes" section of this spec's appendix. Lessons
link the primary docs and these videos:
- The Full Data Stack: https://www.youtube.com/@thefulldatastack. It covers DuckLake, Estuary CDC,
  DuckDB, Arrow/ADBC and lakehouse round tables. It does not cover Debezium, pg_duckdb or pg_lake.
- Iceberg local lakehouse: https://www.youtube.com/watch?v=a-yQ_-xKaKQ
- Iceberg from Parquet to catalog: https://www.youtube.com/watch?v=y_uSHuQyWQk
- pg_lake archiving recipe:
  https://github.com/Snowflake-Labs/pg_lake/blob/main/docs/use-case-archiving.md

pg_durable (https://www.youtube.com/watch?v=4Lmqvn_yz-c) is out of scope. It is about durable
workflows, not storage tiering, and its image is amd64 only.

## Anti-goals

- Lessons that state tool behaviour from memory. Every claim is checked against current docs or a
  run against the stack.
- Koans that depend on timing, or on files listed in an order nobody fixed.
- Teaching a vendor's SaaS. Estuary, MotherDuck and Snowflake are named and explained, but every
  koan runs locally.
