
############## Appended by lakehouse-koans: pg_partman ##############
FROM pg_lake_builder AS partman_builder
ARG PARTMAN_VERSION
RUN git clone --depth 1 --branch ${PARTMAN_VERSION} https://github.com/pgpartman/pg_partman.git /tmp/pg_partman && \
    make -C /tmp/pg_partman install DESTDIR=/tmp/partman-out

FROM pg_lake_postgres AS pg_lake_koans
COPY --from=partman_builder --chown=postgres:postgres /tmp/partman-out/ /
