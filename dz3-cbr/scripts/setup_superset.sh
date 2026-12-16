#!/usr/bin/env bash
# Настройка Superset через docker compose exec. Запускать из корня после scripts/run_all.sh.
set -euo pipefail
[ -f .env ] || cp .env.example .env
# дописать недостающие переменные Superset в старый .env
grep -q '^SUPERSET_PORT=' .env           || echo 'SUPERSET_PORT=8088' >> .env
grep -q '^SUPERSET_ADMIN_PASSWORD=' .env || echo 'SUPERSET_ADMIN_PASSWORD=admin' >> .env
if ! grep -Eq '^SUPERSET_SECRET_KEY=.+' .env; then
  sed -i '/^SUPERSET_SECRET_KEY=/d' .env
  echo "SUPERSET_SECRET_KEY=$(python3 -c 'import secrets;print(secrets.token_urlsafe(48))')" >> .env
fi
set -a; source .env; set +a
EXEC="docker compose exec -T superset"

docker compose up -d --build --force-recreate superset
sleep 15
$EXEC superset db upgrade
$EXEC superset fab create-admin --username admin --firstname Admin --lastname Admin \
      --email admin@example.com --password "$SUPERSET_ADMIN_PASSWORD" || true   # повтор: админ уже есть
$EXEC superset init
# подключение к витрине (внутри docker-сети: host db, порт 5432)
$EXEC superset set-database-uri -d "$POSTGRES_DB" \
      -u "postgresql+psycopg2://$POSTGRES_USER:$POSTGRES_PASSWORD@db:5432/$POSTGRES_DB"
echo "Superset: http://localhost:${SUPERSET_PORT:-8088}  (admin / \$SUPERSET_ADMIN_PASSWORD)"
