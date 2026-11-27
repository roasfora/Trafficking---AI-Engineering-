#!/bin/bash
# Corre UMA vez, quando o volume nasce: cria as bases `airflow` (metadados) e `ci_test` (testes)
# e aplica sql/*.sql na base da PoC (`ci`).
set -e
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -c "CREATE DATABASE airflow;"
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -c "CREATE DATABASE ci_test;"
for f in /sql/01_source_schema.sql /sql/02_ml_schema.sql /sql/03_views.sql /sql/04_seed.sql; do
  echo "applying $f"
  psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f "$f"
done
