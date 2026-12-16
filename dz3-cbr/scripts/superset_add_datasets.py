#!/usr/bin/env python3
"""Создаёт в Superset datasets для таблиц витрины через REST API (идемпотентно).
Запуск из корня репозитория после scripts/setup_superset.sh:
    python3 scripts/superset_add_datasets.py
Только стандартная библиотека. Настройки берутся из .env (SUPERSET_PORT, SUPERSET_ADMIN_PASSWORD).
"""
import http.cookiejar
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_NAME = None  # берётся из POSTGRES_DB в .env
SCHEMA = "mart"
TABLES = ["fx_scorecard", "fx_daily"]


def load_env():
    env = dict(os.environ)
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env.setdefault(k.strip(), v.strip())
    return env


class Superset:
    def __init__(self, base, user, password):
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.headers = {"Content-Type": "application/json", "Referer": self.base}
        r = self.call("POST", "/api/v1/security/login",
                      {"username": user, "password": password, "provider": "db", "refresh": True})
        self.headers["Authorization"] = "Bearer " + r["access_token"]
        # CSRF-токен нужен для POST (привязан к сессионной cookie)
        self.headers["X-CSRFToken"] = self.call("GET", "/api/v1/security/csrf_token/")["result"]

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=self.headers)
        try:
            with self.opener.open(req, timeout=30) as resp:
                return json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{method} {path} -> HTTP {e.code}: {e.read().decode()[:500]}")

    def rison_get(self, path, rison):
        return self.call("GET", f"{path}?q={urllib.parse.quote(rison, safe='()!:,')}")


def main():
    env = load_env()
    global DB_NAME
    DB_NAME = env.get("POSTGRES_DB", "cbr")
    base = f"http://localhost:{env.get('SUPERSET_PORT', '8088')}"
    s = Superset(base, "admin", env.get("SUPERSET_ADMIN_PASSWORD", "admin"))

    dbs = s.rison_get("/api/v1/database/", f"(filters:!((col:database_name,opr:eq,value:{DB_NAME})))")
    if not dbs.get("result"):
        raise SystemExit(f"База '{DB_NAME}' не найдена в Superset. Сначала запустите scripts/setup_superset.sh")
    db_id = dbs["result"][0]["id"]

    for table in TABLES:
        found = s.rison_get(
            "/api/v1/dataset/",
            f"(filters:!((col:table_name,opr:eq,value:{table}),(col:schema,opr:eq,value:{SCHEMA})))")
        if found.get("count", 0) > 0:
            print(f"уже есть: {SCHEMA}.{table} (id={found['result'][0]['id']})")
            continue
        r = s.call("POST", "/api/v1/dataset/", {"database": db_id, "schema": SCHEMA, "table_name": table})
        print(f"создан:   {SCHEMA}.{table} (id={r.get('id')})")


if __name__ == "__main__":
    main()
