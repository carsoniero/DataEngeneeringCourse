#!/usr/bin/env bash
# Superset БЕЗ Docker: venv + pip. Рекомендуется Python 3.10 или 3.11. Запуск из корня:
#   bash scripts/setup_superset_local.sh        # ставит, настраивает и запускает на http://localhost:8088
# Остановить: Ctrl+C. Повторный запуск безопасен.
set -euo pipefail
[ -f .env ] || cp .env.example .env
grep -q '^SUPERSET_PORT=' .env           || echo 'SUPERSET_PORT=8088' >> .env
grep -q '^SUPERSET_ADMIN_PASSWORD=' .env || echo 'SUPERSET_ADMIN_PASSWORD=admin' >> .env
if ! grep -Eq '^SUPERSET_SECRET_KEY=.+' .env; then
  sed -i.bak '/^SUPERSET_SECRET_KEY=/d' .env && rm -f .env.bak
  echo "SUPERSET_SECRET_KEY=$(python3 -c 'import secrets;print(secrets.token_urlsafe(48))')" >> .env
fi
set -a; source .env; set +a

PYTHON="${PYTHON:-python3}"
"$PYTHON" -c 'import sys; v=sys.version_info[:2]; sys.exit(0 if (3,9)<=v<=(3,11) else 1)' \
  || { echo "Нужен Python 3.9-3.11 (Superset 4.1 не ставится на 3.12). Запустите: PYTHON=python3.11 bash $0"; exit 1; }
[ -d .venv-superset ] || "$PYTHON" -m venv .venv-superset
source .venv-superset/bin/activate
pip install -q -U pip setuptools wheel
pip show apache-superset >/dev/null 2>&1 || pip install "apache-superset==4.1.1" psycopg2-binary "marshmallow<4" "setuptools<81"   # marshmallow 4 несовместим с Superset 4.1

export SUPERSET_CONFIG_PATH="$PWD/superset/superset_config.py" SUPERSET_HOME="$PWD/.superset_home" FLASK_APP=superset
mkdir -p "$SUPERSET_HOME"
superset db upgrade
superset fab create-admin --username admin --firstname Admin --lastname Admin \
    --email admin@example.com --password "$SUPERSET_ADMIN_PASSWORD" || true
superset init
superset set-database-uri -d "$POSTGRES_DB" \
    -u "postgresql+psycopg2://$POSTGRES_USER:$POSTGRES_PASSWORD@127.0.0.1:${POSTGRES_PORT:-5432}/$POSTGRES_DB"

echo "Superset: http://localhost:${SUPERSET_PORT}  (admin / $SUPERSET_ADMIN_PASSWORD)"
echo "Datasets можно создать из второго терминала: python3 scripts/superset_add_datasets.py"
superset run -p "$SUPERSET_PORT" --with-threads
