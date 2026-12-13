"""
DAG cbr_rates_incremental: инкрементальная загрузка курсов ЦБ РФ, слои RAW → CLEAN.

    start ─┬─ init_schemas ───────────────────────────────────────────┐
           └─ read_watermark ─ list_source_items ─ fetch_item[×N] ─ plan_changes ─ load_raw
                                                                                   │
                                                                                   │
              apply_clean ─ verify_clean ─ save_progress ◀─────────────────────────────┘
                                                │
              end ◀─ dbt_test ◀─ dbt_run_dwh ◀─ dbt_run_staging      (dbt: STG view → SCD2 dim + incremental fact)

Где реализован инкремент:
  plan_changes  — отбор нового и изменённого: сравнение хеша версии пакета с тем, что уже лежит в RAW;
  load_raw      — накопление принятых версий в RAW (append-only, ON CONFLICT DO NOTHING);
  apply_clean   — применение только непримененных версий к CLEAN: upsert изменившихся строк и удаление пропавших;
  save_progress — граница загрузки (watermark) и журнал запуска сохраняются лишь после успешной проверки.
Затем dbt строит модели поверх CLEAN: staging (view), dim_currency_scd2 (SCD2), fct_currency_rate_daily
(incremental), rate_enriched (view) и запускает тесты.
"""
from __future__ import annotations

import logging
import os
from datetime import date, timedelta
from pathlib import Path

import pendulum
from airflow.decorators import dag, task
from airflow.exceptions import AirflowFailException
from airflow.models.param import Param
from airflow.operators.bash import BashOperator
from airflow.operators.empty import EmptyOperator
from airflow.utils.trigger_rule import TriggerRule

import cbr_etl as etl

log = logging.getLogger(__name__)

# Ошибки, при которых повтор бессмысленен (неверные настройки, невалидные данные): падаем сразу, без retry.
NON_RETRYABLE = (etl.CbrConfigError, etl.CbrDataError)

default_args = {
    "owner": "data-eng",
    "retries": 2,
    "retry_delay": timedelta(minutes=1),
    "retry_exponential_backoff": True,    # 1 → 2 → 4 мин: не долбим источник, когда он недоступен
    "max_retry_delay": timedelta(minutes=10),
    "execution_timeout": timedelta(minutes=5),
}

# dbt: бинарь и проект. В Docker dbt стоит в отдельном venv (см. Dockerfile), чтобы не конфликтовать с зависимостями Airflow.
DBT_BIN = os.environ.get("DBT_BIN", "dbt")
DBT_DIR = os.environ.get("DBT_PROJECT_DIR", str(Path(__file__).resolve().parents[1] / "dbt"))
# Параметры подключения dbt берёт из Airflow Connection warehouse через шаблоны Jinja: в коде и в git секретов нет.
DBT_ENV = {
    "DBT_HOST": "{{ conn.warehouse.host }}",
    "DBT_PORT": "{{ conn.warehouse.port or 5432 }}",
    "DBT_USER": "{{ conn.warehouse.login }}",
    "DBT_PASSWORD": "{{ conn.warehouse.password }}",
    "DBT_DBNAME": "{{ conn.warehouse.schema }}",
    "DBT_TARGET_PATH": "/tmp/dbt_target",   # каталог проекта может быть read-only
    "DBT_LOG_PATH": "/tmp/dbt_logs",
    "DBT_SEND_ANONYMOUS_USAGE_STATS": "false",
}


def dbt_task(task_id: str, args: str) -> BashOperator:
    return BashOperator(
        task_id=task_id,
        bash_command=f"{DBT_BIN} {args} --project-dir {DBT_DIR} --profiles-dir {DBT_DIR} --no-use-colors",
        env=DBT_ENV,
        append_env=True,   # добавить к окружению процесса, а не заменить его (нужен PATH)
        retries=1,
    )


# После mapped-задачи с нулём экземпляров (нечего скачивать) следующие задачи не должны «скипаться».
AFTER_MAPPED = TriggerRule.NONE_FAILED


def _fail_fast(e: Exception) -> None:
    raise AirflowFailException(str(e)) from e


@dag(
    dag_id="cbr_rates_incremental",
    description="Курсы ЦБ: инкремент по хешам версий, RAW (накопление) → CLEAN (upsert)",
    start_date=pendulum.datetime(2024, 1, 1, tz="Europe/Moscow"),
    schedule="30 12 * * *",
    catchup=False,
    max_active_runs=1,
    default_args=default_args,
    params={
        "batch_id": Param("batch_1", type="string", minLength=1,
                          description="files: каталог data/batches/<batch_id>; http: произвольная метка"),
        "lookback_days": Param(7, type="integer", minimum=0, maximum=60,
                               description="http: на сколько дней назад от границы перечитывать источник"),
        "start_date": Param(None, type=["null", "string"],
                            description="http: с какой даты делать первую загрузку (YYYY-MM-DD)"),
    },
    tags=["cbr", "etl", "postgres", "incremental"],
)
def cbr_rates_incremental():
    start = EmptyOperator(task_id="start")
    end = EmptyOperator(task_id="end")

    @task
    def init_schemas() -> None:
        """DDL слоёв RAW, CLEAN, META и уникальный индекс. Идемпотентно (IF NOT EXISTS)."""
        try:
            etl.init_schemas()
        except NON_RETRYABLE as e:
            _fail_fast(e)

    @task
    def read_watermark() -> str | None:
        """Граница загрузки из cbr_meta.load_state (None до первой загрузки)."""
        try:
            wm = etl.get_watermark()
        except NON_RETRYABLE as e:
            _fail_fast(e)
        log.info("Граница загрузки: %s", wm or "не задана, первая загрузка")
        return wm.isoformat() if wm else None

    @task
    def list_source_items(watermark: str | None, params: dict | None = None) -> list[dict]:
        """Пакеты, которые нужно прочитать в этом запуске."""
        p = params or {}
        try:
            items = etl.list_source_items(
                batch_id=p.get("batch_id"),
                watermark=date.fromisoformat(watermark) if watermark else None,
                lookback_days=int(p.get("lookback_days", 7)),
                start_date=p.get("start_date"),
            )
        except NON_RETRYABLE as e:
            _fail_fast(e)
        log.info("Пакетов к чтению: %d", len(items))
        return items

    @task(retries=4)  
    def fetch_item(item: dict) -> dict:
        try:
            return etl.fetch_item(item)
        except NON_RETRYABLE as e:
            _fail_fast(e)

    @task(retries=0, trigger_rule=AFTER_MAPPED)  
    def plan_changes(fetched: list[dict], watermark: str | None) -> dict:
        """Что в этом запуске новое, опоздавшее, пересмотренное и неизменное."""
        try:
            # при нуле пакетов mapped-задача не создаёт экземпляров, и вместо списка приходит None
            plan = etl.plan_changes(list(fetched or []), date.fromisoformat(watermark) if watermark else None)
        except NON_RETRYABLE as e:
            _fail_fast(e)
        log.info("План: %s", plan["stats"])
        return plan

    @task(trigger_rule=AFTER_MAPPED)
    def load_raw(plan: dict, params: dict | None = None) -> int:
        """RAW: добавляем только версии, которых там ещё нет."""
        try:
            inserted = etl.load_raw(plan["to_load"], (params or {})["batch_id"])
        except NON_RETRYABLE as e:
            _fail_fast(e)
        log.info("RAW: записано новых версий: %d", inserted)
        return inserted

    @task(trigger_rule=AFTER_MAPPED)
    def apply_clean(raw_inserted: int) -> dict:
        """RAW → CLEAN: применяем непримененные версии (в том числе оставшиеся от прерванного запуска)."""
        try:
            result = etl.apply_pending()
        except NON_RETRYABLE as e:
            _fail_fast(e)
        log.info("Вставлено: %d, обновлено: %d, удалено: %d (дат применено: %d)",
                 result["clean_inserted"], result["clean_updated"], result["clean_deleted"], result["dates_applied"])
        return result

    @task(retries=0, trigger_rule=AFTER_MAPPED)
    def verify_clean(applied: dict) -> dict:
        """Нет дублей ключа, нет непримененных версий, CLEAN совпадает с последней версией каждой даты в RAW."""
        try:
            result = etl.verify_consistency()
        except NON_RETRYABLE as e:
            _fail_fast(e)
        log.info("Проверка пройдена: %s", result)
        return result

    @task(trigger_rule=AFTER_MAPPED)
    def save_progress(plan: dict, raw_inserted: int, applied: dict, verified: dict,
                      params: dict | None = None, run_id: str | None = None) -> None:
        """Граница и журнал запуска сохраняются только после успешной проверки."""
        stats = {**plan["stats"], "raw_inserted": raw_inserted,
                 **{k: applied[k] for k in ("clean_inserted", "clean_updated", "clean_deleted")}}
        try:
            wm = etl.save_progress(run_id or "manual", (params or {})["batch_id"], stats)
        except NON_RETRYABLE as e:
            _fail_fast(e)
        log.info("Прогресс сохранён: граница=%s, итоги запуска: %s", wm, stats)

    # --- зависимости ---
    schemas = init_schemas()
    watermark = read_watermark()
    items = list_source_items(watermark)
    fetched = fetch_item.expand(item=items)            # fan-out: по задаче на пакет
    plan = plan_changes(fetched, watermark)            # fan-in
    raw_inserted = load_raw(plan)
    applied = apply_clean(raw_inserted)
    verified = verify_clean(applied)
    saved = save_progress(plan, raw_inserted, applied, verified)

    dbt_staging = dbt_task("dbt_run_staging", "run --select tag:staging")
    dbt_dwh = dbt_task("dbt_run_dwh", "run --select tag:dwh")
    dbt_tests = dbt_task("dbt_test", "test")

    start >> schemas >> watermark                      # DDL раньше чтения границы
    saved >> dbt_staging >> dbt_dwh >> dbt_tests >> end


cbr_rates_incremental()
