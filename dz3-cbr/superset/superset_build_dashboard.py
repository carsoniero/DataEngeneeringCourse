#!/usr/bin/env python3
"""Создаёт в Superset дашборд по витринам ЦБ через REST API (идемпотентно: пересоздаёт свои объекты):
  datasets -> 5 карточек -> дашборд с описанием метрик -> 2 фильтра -> сверка с SQL
Запуск из корня репозитория после setup_superset(_local).sh:  python3 scripts/superset_build_dashboard.py
Только стандартная библиотека. Настройки: .env (SUPERSET_PORT, SUPERSET_ADMIN_PASSWORD, POSTGRES_DB).
"""
import http.cookiejar
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SLUG = "cbr-fx"
TITLE = "Курсы валют ЦБ РФ"
CARD_NAMES = ["CBR: Последний курс, руб.", "CBR: Изменение с начала года, %", "CBR: Динамика курса и MA7, руб.",
              "CBR: Изменение с начала года по валютам, %", "CBR: Сводка по валютам"]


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
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.h = {"Content-Type": "application/json", "Referer": self.base}
        r = self.call("POST", "/api/v1/security/login",
                      {"username": user, "password": password, "provider": "db", "refresh": True})
        self.h["Authorization"] = "Bearer " + r["access_token"]
        self.h["X-CSRFToken"] = self.call("GET", "/api/v1/security/csrf_token/")["result"]

    def call(self, method, path, body=None, raw=False):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=self.h)
        try:
            with self.opener.open(req, timeout=120) as resp:
                content = resp.read()
                return content if raw else json.loads(content.decode() or "{}")
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{method} {path} -> HTTP {e.code}: {e.read().decode()[:800]}")

    def find(self, path, col, value):
        q = urllib.parse.quote(f"(filters:!((col:{col},opr:eq,value:'{value}')))", safe="()!:,'")
        return self.call("GET", f"{path}?q={q}").get("result", [])


def metric(expr, label):
    return {"expressionType": "SQL", "sqlExpression": expr, "label": label, "hasCustomLabel": True}


def base_query(**kw):
    q = {"filters": [], "extras": {"having": "", "where": ""}, "applied_time_extras": {}, "columns": [], "metrics": [],
         "annotation_layers": [], "series_limit": 0, "order_desc": True, "url_params": {}, "custom_params": {},
         "custom_form_data": {}}
    q.update(kw)
    return q


def pivot(index, labels):
    return [{"operation": "pivot", "options": {"index": [index], "columns": [],
                                               "aggregates": {l: {"operator": "mean"} for l in labels},
                                               "drop_missing_columns": False}},
            {"operation": "flatten"}]


SCORE_COLS = ["currency_code", "currency_name", "as_of_date", "last_rate_rub", "last_change_pct", "chg_7d_pct",
              "chg_30d_pct", "chg_ytd_pct", "chg_1y_pct", "min_52w_rub", "max_52w_rub", "pos_in_range_pct",
              "volatility_30d_pct", "obs_30d"]


def chart_specs():
    """name, dataset, viz_type, form_data (без datasource), query"""
    m_last = metric("MAX(last_rate_rub)", "Последний курс, руб.")
    m_ytd = metric("MAX(chg_ytd_pct)", "Изменение с начала года, %")
    m_rate, m_ma = metric("AVG(rate_rub)", "Курс, руб."), metric("AVG(ma7_rub)", "MA7, руб.")
    return [
        dict(name=CARD_NAMES[0], ds="fx_scorecard", viz="big_number_total",
             desc="Последний курс выбранной валюты, руб. за 1 единицу (номинал учтён). Фильтр: валюта.",
             form=dict(metric=m_last, adhoc_filters=[], y_axis_format=",.4f", subheader="руб. за 1 ед. валюты",
                       header_font_size=0.4, subheader_font_size=0.15),
             query=base_query(metrics=[m_last])),
        dict(name=CARD_NAMES[1], ds="fx_scorecard", viz="big_number_total",
             desc="(последний курс / курс на конец прошлого года - 1) * 100, %. Фильтр: валюта.",
             form=dict(metric=m_ytd, adhoc_filters=[], y_axis_format=",.2f", subheader="% с начала года",
                       header_font_size=0.4, subheader_font_size=0.15),
             query=base_query(metrics=[m_ytd])),
        dict(name=CARD_NAMES[2], ds="fx_daily", viz="echarts_timeseries_line",
             desc="Курс и скользящее среднее за 7 дат, руб. за 1 ед. Фильтры: валюта, период.",
             form=dict(x_axis="rate_date", time_grain_sqla="P1D", x_axis_sort_asc=True, metrics=[m_rate, m_ma],
                       groupby=[], adhoc_filters=[], order_desc=True, row_limit=10000, show_legend=True,
                       legendType="scroll", legendOrientation="top", zoomable=True, rich_tooltip=True,
                       y_axis_format=",.2f", y_axis_title="руб. за 1 ед.", x_axis_title="Дата", y_axis_bounds=[None, None],
                       comparison_type="values", annotation_layers=[], seriesType="line", markerEnabled=False),
             query=base_query(metrics=[m_rate, m_ma], row_limit=10000, post_processing=pivot("rate_date", ["Курс, руб.", "MA7, руб."]),
                              columns=[{"timeGrain": "P1D", "columnType": "BASE_AXIS", "sqlExpression": "rate_date",
                                        "label": "rate_date", "expressionType": "SQL"}])),
        dict(name=CARD_NAMES[3], ds="fx_scorecard", viz="echarts_timeseries_bar",
             desc="Сравнение валют: изменение курса с начала года, %. Не зависит от фильтров.",
             form=dict(x_axis="currency_code", x_axis_force_categorical=True, metrics=[m_ytd], groupby=[],
                       adhoc_filters=[], order_desc=True, row_limit=100, orientation="vertical", show_legend=False,
                       y_axis_format=",.2f", y_axis_title="% с начала года", x_axis_title="Валюта", show_value=True,
                       comparison_type="values", annotation_layers=[], seriesType="bar"),
             query=base_query(metrics=[m_ytd], row_limit=100, post_processing=pivot("currency_code", ["Изменение с начала года, %"]),
                              columns=[{"columnType": "BASE_AXIS", "sqlExpression": "currency_code",
                                        "label": "currency_code", "expressionType": "SQL"}])),
        dict(name=CARD_NAMES[4], ds="fx_scorecard", viz="table",
             desc="Все показатели fx_scorecard по валютам. Единицы: *_rub - руб., *_pct - %, obs_30d - шт.",
             form=dict(query_mode="raw", all_columns=SCORE_COLS, adhoc_filters=[], row_limit=1000, order_desc=True,
                       include_search=False, page_length=0, show_cell_bars=False, color_pn=False),
             query=base_query(columns=SCORE_COLS, orderby=[["currency_code", True]], row_limit=1000)),
    ]


def qcontext(ds_id, form, query):
    return {"datasource": {"id": ds_id, "type": "table"}, "force": False, "queries": [query], "form_data": form,
            "result_format": "json", "result_type": "full"}


MD = """### Как читать дашборд
**Единицы:** курсы в руб. за 1 единицу валюты (`rate_rub = value / nominal`, у JPY и KZT номинал 100 учтён); изменения в %; `obs_30d` в шт.

**Расчёт:** изменение с начала года = (последний курс / последний курс прошлого года − 1) · 100. MA7 = среднее курса за 7 последних дат.
Курсы не суммируются, проценты не усредняются по валютам и периодам.

**Фильтры:** *Валюта* меняет KPI и график динамики (сводка и сравнение валют показывают все валюты). *Период* меняет только график динамики."""


def main():
    env = load_env()
    s = Superset(f"http://localhost:{env.get('SUPERSET_PORT', '8088')}", "admin", env.get("SUPERSET_ADMIN_PASSWORD", "admin"))
    dbname = env.get("POSTGRES_DB", "cbr")
    dbs = s.find("/api/v1/database/", "database_name", dbname)
    if not dbs:
        raise SystemExit(f"База '{dbname}' не найдена в Superset. Сначала запустите setup_superset*.sh")
    db_id = dbs[0]["id"]

    # 1. datasets
    ds = {}
    for t in ("fx_scorecard", "fx_daily"):
        found = s.find("/api/v1/dataset/", "table_name", t)
        found = [d for d in found if d.get("schema") == "mart"]
        ds[t] = found[0]["id"] if found else s.call("POST", "/api/v1/dataset/",
                                                    {"database": db_id, "schema": "mart", "table_name": t})["id"]
        print(f"dataset mart.{t}: id={ds[t]}")

    # 2. очистка прошлой версии (идемпотентность)
    for d in s.find("/api/v1/dashboard/", "slug", SLUG):
        s.call("DELETE", f"/api/v1/dashboard/{d['id']}")
    for n in CARD_NAMES:
        for c in s.find("/api/v1/chart/", "slice_name", n):
            s.call("DELETE", f"/api/v1/chart/{c['id']}")

    # 3. карточки
    specs, ids = chart_specs(), []
    for sp in specs:
        form = dict(sp["form"], viz_type=sp["viz"], datasource=f"{ds[sp['ds']]}__table")
        r = s.call("POST", "/api/v1/chart/", {
            "slice_name": sp["name"], "viz_type": sp["viz"], "datasource_id": ds[sp["ds"]], "datasource_type": "table",
            "description": sp["desc"], "params": json.dumps(form),
            "query_context": json.dumps(qcontext(ds[sp["ds"]], form, sp["query"]))})
        ids.append(r["id"])
        sp["id"] = r["id"]
        print(f"карточка id={r['id']}: {sp['name']}")

    # 4. дашборд: раскладка + фильтры
    dash = s.call("POST", "/api/v1/dashboard/", {"dashboard_title": TITLE, "slug": SLUG, "published": True})["id"]
    for cid in ids:
        s.call("PUT", f"/api/v1/chart/{cid}", {"dashboards": [dash]})

    def chart(n, cid, w, h, row):
        return {"type": "CHART", "id": f"CHART-{n}", "children": [], "parents": ["ROOT_ID", "GRID_ID", row],
                "meta": {"width": w, "height": h, "chartId": cid, "sliceName": specs[n]["name"]}}

    rows = {"ROW-1": ["CHART-0", "CHART-1", "MARKDOWN-1"], "ROW-2": ["CHART-2", "CHART-3"], "ROW-3": ["CHART-4"]}
    pos = {"DASHBOARD_VERSION_KEY": "v2",
           "ROOT_ID": {"type": "ROOT", "id": "ROOT_ID", "children": ["GRID_ID"]},
           "GRID_ID": {"type": "GRID", "id": "GRID_ID", "children": list(rows), "parents": ["ROOT_ID"]},
           "HEADER_ID": {"id": "HEADER_ID", "type": "HEADER", "meta": {"text": TITLE}},
           "MARKDOWN-1": {"type": "MARKDOWN", "id": "MARKDOWN-1", "children": [], "parents": ["ROOT_ID", "GRID_ID", "ROW-1"],
                          "meta": {"width": 6, "height": 50, "code": MD}}}
    for r, ch in rows.items():
        pos[r] = {"type": "ROW", "id": r, "children": ch, "parents": ["ROOT_ID", "GRID_ID"],
                  "meta": {"background": "BACKGROUND_TRANSPARENT"}}
    pos["CHART-0"] = chart(0, ids[0], 3, 50, "ROW-1")
    pos["CHART-1"] = chart(1, ids[1], 3, 50, "ROW-1")
    pos["CHART-2"] = chart(2, ids[2], 7, 60, "ROW-2")
    pos["CHART-3"] = chart(3, ids[3], 5, 60, "ROW-2")
    pos["CHART-4"] = chart(4, ids[4], 12, 60, "ROW-3")

    # Валюта: KPI + динамика (сравнение и таблица всегда показывают все валюты). Период: только динамика.
    ctl = {"enableEmptyFilter": False, "defaultToFirstItem": False, "multiple": False, "searchAllOptions": False,
           "inverseSelection": False}
    f_cur = {"id": "NATIVE_FILTER-currency", "name": "Валюта", "filterType": "filter_select", "type": "NATIVE_FILTER",
             "targets": [{"datasetId": ds["fx_scorecard"], "column": {"name": "currency_code"}}],
             "defaultDataMask": {"extraFormData": {"filters": [{"col": "currency_code", "op": "IN", "val": ["USD"]}]},
                                 "filterState": {"value": ["USD"]}},
             "controlValues": ctl, "cascadeParentIds": [], "description": "",
             "scope": {"rootPath": ["ROOT_ID"], "excluded": [ids[3], ids[4]]}}
    f_per = {"id": "NATIVE_FILTER-period", "name": "Период", "filterType": "filter_time", "type": "NATIVE_FILTER",
             "targets": [{}], "defaultDataMask": {"extraFormData": {}, "filterState": {}},
             "controlValues": {}, "cascadeParentIds": [], "description": "",
             "scope": {"rootPath": ["ROOT_ID"], "excluded": [ids[0], ids[1], ids[3], ids[4]]}}
    meta = {"native_filter_configuration": [f_cur, f_per], "show_native_filters": True, "refresh_frequency": 0,
            "color_scheme": "", "expanded_slices": {}, "label_colors": {}, "timed_refresh_immune_slices": [],
            "default_filters": "{}", "chart_configuration": {}, "filter_scopes": {}}
    s.call("PUT", f"/api/v1/dashboard/{dash}", {"position_json": json.dumps(pos), "json_metadata": json.dumps(meta),
                                                 "published": True})
    print(f"дашборд id={dash}: {s.base}/superset/dashboard/{SLUG}/")

    # 5. какие карточки меняет каждый фильтр (по конфигурации scope)
    print("\nВлияние фильтров (по scope):")
    print(f"{'карточка':<52}{'Валюта':<9}{'Период'}")
    for i, sp in enumerate(specs):
        print(f"{sp['name']:<52}{'да' if ids[i] not in f_cur['scope']['excluded'] else 'нет':<9}"
              f"{'да' if ids[i] not in f_per['scope']['excluded'] else 'нет'}")

    # 6. сверка карточки BI с SQL при одинаковом фильтре (валюта = USD)
    sp = specs[0]
    q = dict(sp["query"], filters=[{"col": "currency_code", "op": "IN", "val": ["USD"]}])
    form = dict(sp["form"], viz_type=sp["viz"], datasource=f"{ds[sp['ds']]}__table")
    res = s.call("POST", "/api/v1/chart/data", qcontext(ds[sp["ds"]], form, q))["result"][0]["data"]
    bi_value = list(res[0].values())[0]
    sql = "SELECT last_rate_rub FROM mart.fx_scorecard WHERE currency_code = 'USD'"
    sq = s.call("POST", "/api/v1/sqllab/execute/", {"database_id": db_id, "sql": sql, "runAsync": False, "schema": "mart"})
    sql_value = sq["data"][0]["last_rate_rub"]
    ok = abs(float(bi_value) - float(sql_value)) < 1e-6
    print(f"\nСверка: карточка BI (валюта=USD) = {bi_value}; SQL = {sql_value}; {'СОВПАДАЕТ' if ok else 'РАСХОЖДЕНИЕ'}")

    # 7. переносимая конфигурация
    out = ROOT / "superset" / "export"
    out.mkdir(exist_ok=True)
    zbytes = s.call("GET", f"/api/v1/dashboard/export/?q=!({dash})", raw=True)
    (out / "dashboard_cbr_export.zip").write_bytes(zbytes)
    print(f"экспорт: {out / 'dashboard_cbr_export.zip'} ({len(zbytes)} байт)")
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
