#!/usr/bin/env bash
# Демонстрация: пять запусков DAG на фиксированных входных пакетах + проверки после каждого.
# Запускать из корня проекта после `docker compose up -d` (см. README).
set -euo pipefail

run_dag() {   # $1 = batch_id
  echo; echo "################ batch_id=$1"
  docker compose exec -T airflow-scheduler \
    airflow dags test cbr_rates_incremental --conf "{\"batch_id\": \"$1\"}"
}

check() {     # печатает состояние всех слоёв
  docker compose exec -T warehouse-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < sql/check_layers.sql
}

docker compose exec -T airflow-scheduler airflow dags unpause cbr_rates_incremental >/dev/null 2>&1 || true

for b in batch_1 batch_2 batch_2 batch_3 batch_3; do
  run_dag "$b"
  check
done
