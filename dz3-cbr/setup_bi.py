#!/usr/bin/env python3
"""
setup_bi.py — подключение Superset к витринам mart.fx_daily / mart.fx_scorecard
и сборка дашборда «Курсы валют — сводка».

Требует:
  - запущенный Superset (http://localhost:8088)
  - витрины mart.fx_daily и mart.fx_scorecard уже построены в Postgres
  - pip install requests

Переменные окружения (см. .env.example):
  SUPERSET_URL               — адрес Superset (default http://localhost:8088)
  SUPERSET_ADMIN_USERNAME    — логин админа Superset (default admin)
  SUPERSET_ADMIN_PASSWORD    — пароль админа Superset (default admin)
  SUPERSET_DB_URI            — SQLAlchemy URI до Postgres с витринами

Идемпотентен по именам: повторный запуск переиспользует существующие объекты.
"""

import json
import os
import sys
import uuid
import requests

# --- Настройки входа ---
BASE = os.getenv("SUPERSET_URL", "http://localhost:8088")
USER = os.getenv("SUPERSET_ADMIN_USERNAME", "admin")
PASS = os.getenv("SUPERSET_ADMIN_PASSWORD", "admin")

# --- Подключение к Postgres с витринами ---
# Если Superset в docker-compose вместе с Postgres — host = db, port = 5432.
# Если Superset отдельным контейнером и порт опубликован как 5440 —
#   host = host.docker.internal (Docker Desktop) или IP хоста, port = 5440.
DB_URI = os.getenv(
    "SUPERSET_DB_URI",
    "postgresql+psycopg2://analytics:analytics@db:5432/cbr",
)
DB_NAME = "cbr"
DASHBOARD_TITLE = "Курсы валют — сводка"


class Superset:
    def __init__(self):
        self.s = requests.Session()
        self._login()

    def _login(self):
        r = self.s.post(
            f"{BASE}/api/v1/security/login",
            json={
                "username": USER,
                "password": PASS,
                "provider": "db",
                "refresh": True,
            },
        )
        r.raise_for_status()
        self.s.headers.update(
            {"Authorization": f"Bearer {r.json()['access_token']}"}
        )
        r = self.s.get(f"{BASE}/api/v1/security/csrf_token/")
        r.raise_for_status()
        self.s.headers.update(
            {"X-CSRFToken": r.json()["result"], "Referer": BASE}
        )

    def get(self, path, **params):
        r = self.s.get(f"{BASE}{path}", params=params)
        r.raise_for_status()
        return r.json()

    def post(self, path, payload):
        r = self.s.post(f"{BASE}{path}", json=payload)
        if not r.ok:
            raise RuntimeError(f"POST {path} {r.status_code}: {r.text}")
        return r.json()

    def put(self, path, payload):
        r = self.s.put(f"{BASE}{path}", json=payload)
        if not r.ok:
            raise RuntimeError(f"PUT {path} {r.status_code}: {r.text}")
        return r.json()

    # ---------- domain ----------
    def ensure_database(self):
        for it in self.get("/api/v1/database/", q="(page_size:100)")["result"]:
            if it["database_name"] == DB_NAME:
                print(f"[db] exists id={it['id']}")
                return it["id"]
        out = self.post("/api/v1/database/", {
            "database_name": DB_NAME,
            "sqlalchemy_uri": DB_URI,
            "expose_in_sqllab": True,
        })
        print(f"[db] created id={out['id']}")
        return out["id"]

    def ensure_dataset(self, db_id, schema, table):
        q = f"(filters:!((col:table_name,opr:eq,value:'{table}')),(page_size:100))"
        for it in self.get("/api/v1/dataset/", q=q)["result"]:
            if it["table_name"] == table and it["schema"] == schema:
                print(f"[dataset] exists {schema}.{table} id={it['id']}")
                return it["id"]
        out = self.post("/api/v1/dataset/", {
            "database": db_id,
            "schema": schema,
            "table_name": table,
        })
        print(f"[dataset] created {schema}.{table} id={out['id']}")
        return out["id"]

    def set_metrics(self, ds_id, metrics):
        cur = self.get(f"/api/v1/dataset/{ds_id}")["result"]
        self.put(f"/api/v1/dataset/{ds_id}", {
            "metrics": metrics,
            "columns": cur.get("columns", []),
            "main_dttm_col": cur.get("main_dttm_col"),
            "default_endpoint": cur.get("default_endpoint"),
        })
        print(f"[metrics] ds={ds_id}: {[m['metric_name'] for m in metrics]}")

    def ensure_chart(self, name, ds_id, viz_type, params):
        q = f"(filters:!((col:slice_name,opr:eq,value:'{name}')),(page_size:100))"
        for it in self.get("/api/v1/chart/", q=q)["result"]:
            if it["slice_name"] == name:
                print(f"[chart] exists {name} id={it['id']}")
                return it["id"]
        out = self.post("/api/v1/chart/", {
            "slice_name": name,
            "datasource_id": ds_id,
            "datasource_type": "table",
            "viz_type": viz_type,
            "params": json.dumps(params, ensure_ascii=False),
        })
        print(f"[chart] created {name} id={out['id']}")
        return out["id"]

    def ensure_dashboard(self, title):
        for it in self.get("/api/v1/dashboard/", q="(page_size:100)")["result"]:
            if it["dashboard_title"] == title:
                print(f"[dashboard] exists id={it['id']}")
                return it["id"]
        out = self.post("/api/v1/dashboard/", {
            "dashboard_title": title,
            "position_json": json.dumps({}),
            "json_metadata": json.dumps({}),
        })
        print(f"[dashboard] created id={out['id']}")
        return out["id"]

    def update_dashboard(self, dash_id, chart_ids, native_filters):
        pos = {
            "DASHBOARD_VERSION_KEY": "v2",
            "ROOT_ID": {"type": "ROOT", "id": "ROOT_ID", "children": ["GRID_ID"]},
            "GRID_ID": {
                "type": "GRID",
                "id": "GRID_ID",
                "children": [],
                "parents": ["ROOT_ID"],
            },
            "HEADER_ID": {
                "type": "HEADER",
                "id": "HEADER_ID",
                "meta": {"text": DASHBOARD_TITLE},
            },
        }
        for cid in chart_ids:
            key = f"CHART-{cid}"
            pos["GRID_ID"]["children"].append(key)
            pos[key] = {
                "type": "CHART",
                "id": key,
                "children": [],
                "parents": ["ROOT_ID", "GRID_ID"],
                "meta": {"chartId": cid, "width": 6, "height": 50},
            }
        self.put(f"/api/v1/dashboard/{dash_id}", {
            "position_json": json.dumps(pos),
            "json_metadata": json.dumps({
                "chart_configuration": {},
                "native_filter_configuration": native_filters,
            }),
        })
        print(f"[dashboard] updated id={dash_id}")

    def export_dashboard(self, dash_id, out_path):
        r = self.s.get(
            f"{BASE}/api/v1/dashboard/export/",
            params={"q": f"!(id:{dash_id})"},
        )
        r.raise_for_status()
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        with open(out_path, "wb") as f:
            f.write(r.content)
        print(f"[export] {out_path} ({len(r.content)} bytes)")
        return out_path


def native_filter(ds_id, name, column, default, excluded_ids):
    """
    Native-фильтр по колонке датасета.
    excluded_ids — чарты, которые фильтр НЕ затрагивает.
    Остальные чарты этого датасета — затрагивает.
    """
    return {
        "id": f"NATIVE_FILTER-{uuid.uuid4().hex[:8]}",
        "name": name,
        "filterType": "filter_select",
        "targets": [{"datasetId": ds_id, "column": {"name": column}}],
        "defaultDataMask": {
            "filterState": {"value": [default], "selectedValues": [default]}
        },
        "scope": {"rootPath": ["ROOT_ID"], "excluded": excluded_ids},
        "controlValues": {
            "multiSelect": False,
            "enableEmptyFilter": False,
            "inverseSelection": False,
        },
    }


def main():
    ss = Superset()

    db_id = ss.ensure_database()
    ds_score = ss.ensure_dataset(db_id, "mart", "fx_scorecard")
    ds_daily = ss.ensure_dataset(db_id, "mart", "fx_daily")

    # Метрики с семантикой агрегаций.
    # MAX — потому что last_rate_rub / chg_ytd_pct / pos_in_range_pct
    # неаддитивны (курсы разных валют несравнимы, проценты не суммируются);
    # при одной строке на валюту (PK currency_code) MAX = значение валюты.
    ss.set_metrics(ds_score, [
        {"metric_name": "Курс, ₽ за 1 ед.",
         "expression": "MAX(last_rate_rub)",
         "verbose_name": "Курс, ₽ за 1 ед. (last_rate_rub)"},
        {"metric_name": "Изменение YTD, %",
         "expression": "MAX(chg_ytd_pct)",
         "verbose_name": "Изменение YTD, % (chg_ytd_pct)"},
        {"metric_name": "Позиция в 52н. диапазоне, %",
         "expression": "MAX(pos_in_range_pct)",
         "verbose_name": "Позиция в 52н. диапазоне, % (pos_in_range_pct)"},
        {"metric_name": "Валют с ростом YTD, шт.",
         "expression": "COUNT(DISTINCT currency_code)",
         "verbose_name": "Валют с ростом YTD, шт. (distinct currency_code)"},
    ])
    ss.set_metrics(ds_daily, [
        {"metric_name": "Курс, ₽ за 1 ед.",
         "expression": "MAX(rate_rub)",
         "verbose_name": "Курс, ₽ за 1 ед. (rate_rub)"},
        {"metric_name": "MA7, ₽ за 1 ед.",
         "expression": "MAX(ma7_rub)",
         "verbose_name": "MA7, ₽ за 1 ед. (среднее по 7 имеющимся датам)"},
    ])

    # --- Карточка 1: KPI — последний курс выбранной валюты (Big Number) ---
    c1 = ss.ensure_chart("KPI: последний курс", ds_score, "big_number", {
        "metric": "Курс, ₽ за 1 ед.",
        "y_axis_format": "SMART_NUMBER",
        "subheader": "₽ за 1 ед. валюты",
    })

    # --- Карточка 2: Динамика — курс и MA7 (Line) ---
    c2 = ss.ensure_chart("Динамика: курс и MA7", ds_daily, "line", {
        "x_axis": "rate_date",
        "metrics": ["Курс, ₽ за 1 ед.", "MA7, ₽ за 1 ед."],
        "groupby": [],
        "row_limit": 5000,
        "y_axis_format": "SMART_NUMBER",
        "y_axis_label": "₽ за 1 ед.",
    })

    # --- Карточка 3: Сравнение валют по YTD (Bar, horizontal) ---
    c3 = ss.ensure_chart("Сравнение YTD", ds_score, "bar", {
        "groupby": ["currency_code"],
        "metrics": ["Изменение YTD, %"],
        "orientation": "horizontal",
        "order_desc": True,
        "row_limit": 100,
        "y_axis_format": "SMART_NUMBER",
        "x_axis_label": "Изменение YTD, %",
    })

    # --- Карточка 4: Детальная таблица (Table, raw records) ---
    c4 = ss.ensure_chart("Детальная таблица", ds_score, "table", {
        "query_mode": "raw",
        "all_columns": [
            "currency_code", "currency_name", "as_of_date",
            "last_rate_rub", "chg_ytd_pct", "pos_in_range_pct",
            "rate_min_52w", "rate_max_52w",
        ],
        "row_limit": 200,
        "order_by_cols": ['["currency_code", true]'],
    })

    # --- Карточка 5: Счётчик — distinct-count валют с ростом YTD (Big Number) ---
    c5 = ss.ensure_chart("Счётчик: валюты с ростом YTD", ds_score, "big_number", {
        "metric": "Валют с ростом YTD, шт.",
        "y_axis_format": "SMART_NUMBER",
        "subheader": "шт. валют с ростом YTD",
        "adhoc_filters": [{
            "clause": "WHERE",
            "expressionType": "SIMPLE",
            "subject": "chg_ytd_pct",
            "operator": ">",
            "comparator": 0,
        }],
    })

    chart_ids = [c1, c2, c3, c4, c5]
    dash_id = ss.ensure_dashboard(DASHBOARD_TITLE)

    # --- Фильтры ---
    # В Superset фильтр привязан к датасету -> два native-фильтра.
    # Scoping: фильтр влияет ТОЛЬКО на KPI (c1) и Динамику (c2);
    # Bar (c3), Table (c4), Count (c5) — не затрагивает,
    # иначе теряется смысл сравнения/обзора.
    filters = [
        native_filter(ds_score, "Валюта", "currency_code", "USD",
                      excluded_ids=[c3, c4, c5]),
        native_filter(ds_daily, "Валюта (динамика)", "currency_code", "USD",
                      excluded_ids=[c1, c3, c4, c5]),
    ]

    ss.update_dashboard(dash_id, chart_ids, filters)
    ss.export_dashboard(dash_id, "exports/fx_scorecard_dashboard.zip")

    print("\nГотово.")
    print(f"Дашборд: {BASE}/superset/dashboard/{dash_id}/")
    print("Скриншоты: 2 шт — filter=USD и filter=EUR.")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)