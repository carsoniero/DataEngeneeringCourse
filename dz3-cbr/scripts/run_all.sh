#!/usr/bin/env bash
# Полный прогон fx_scorecard. Из корня репозитория: bash scripts/run_all.sh
set -euo pipefail
[ -f .env ] || cp .env.example .env
set -a; source .env; set +a
PSQL="docker compose exec -T -w /work db psql -U $POSTGRES_USER -d $POSTGRES_DB -v ON_ERROR_STOP=1"

docker compose up -d db
until docker compose exec -T db pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB" >/dev/null 2>&1; do sleep 1; done
if [ "${REAL_DATA:-0}" = "1" ]; then python3 scripts/fetch_cbr_rates.py; else python3 scripts/generate_fx_sample.py; fi
$PSQL -f sql/00_dds_schema.sql
$PSQL -f sql/01_load_sample.sql
$PSQL -1 -f sql/10_build_fx_daily.sql
$PSQL -1 -f sql/20_build_fx_scorecard.sql
$PSQL -1 -f sql/20_build_fx_scorecard.sql     # повтор на том же входе
$PSQL -f sql/30_show.sql | tee docs/build_output.log
python3 -m pytest -v tests | tee docs/pytest_output.log
