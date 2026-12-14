FROM pgduckdb/pgduckdb:18-v1.2.3
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends postgresql-18-partman=5.5.1-1.pgdg12+1 postgresql-18-cron=1.6.8-2.pgdg12+1 \
 && rm -rf /var/lib/apt/lists/*
USER postgres
