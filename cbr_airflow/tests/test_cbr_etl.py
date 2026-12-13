"""
Запуск: pytest -v

Тесты логики работают без БД. Сценарий на Postgres выполняется, только если заданы PG_HOST, PG_DB, PG_USER,
PG_PASSWORD и CBR_TEST_ALLOW_DROP=1 (тест пересоздаёт схемы cbr, cbr_raw, cbr_meta, поэтому
указывайте ТОЛЬКО тестовую БД).
"""
import copy
import json
import os
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dags"))
os.environ.setdefault("CBR_SOURCE_MODE", "files")
os.environ.setdefault("CBR_BATCHES_DIR", str(ROOT / "data" / "batches"))
import cbr_etl as etl  # noqa: E402

SAMPLE = json.loads((ROOT / "data/batches/batch_1/daily_2024-05-13.json").read_text(encoding="utf-8"))


def dumps(d) -> str:
    return json.dumps(d, ensure_ascii=False)


# ------------------------------ валидация и хеш ------------------------------ #
def test_parse_ok():
    p = etl.parse_and_validate(dumps(SAMPLE))
    assert p.date_req == date(2024, 5, 13) and p.currencies == 5


def test_hash_ignores_service_fields():
    other = copy.deepcopy(SAMPLE)
    other["Timestamp"] = "2099-01-01T00:00:00+03:00"
    other["PreviousDate"] = "2000-01-01T00:00:00+03:00"
    assert etl.parse_and_validate(dumps(SAMPLE)).payload_hash == etl.parse_and_validate(dumps(other)).payload_hash


def test_hash_changes_on_value_change():
    other = copy.deepcopy(SAMPLE)
    other["Valute"]["USD"]["Value"] = 91.1235
    assert etl.parse_and_validate(dumps(SAMPLE)).payload_hash != etl.parse_and_validate(dumps(other)).payload_hash


def test_hash_ignores_trailing_zero():
    other = copy.deepcopy(SAMPLE)
    other["Valute"]["USD"]["Value"] = 91.12340
    assert etl.parse_and_validate(dumps(SAMPLE)).payload_hash == etl.parse_and_validate(dumps(other)).payload_hash


@pytest.mark.parametrize("mutate", [
    lambda d: d.pop("Date"),
    lambda d: d["Valute"]["USD"].pop("Nominal"),
    lambda d: d["Valute"]["USD"].update(Value=-1),
    lambda d: d["Valute"].clear(),
])
def test_parse_invalid(mutate):
    bad = copy.deepcopy(SAMPLE)
    mutate(bad)
    with pytest.raises(etl.CbrDataError):
        etl.parse_and_validate(dumps(bad))


def test_parse_not_json():
    with pytest.raises(etl.CbrDataError):
        etl.parse_and_validate("<html>502</html>")


# ------------------------------- классификация ------------------------------- #
def item(d, h, ref="f"):
    return {"date_req": d, "payload_hash": h, "ref": ref, "text": "{}"}


def test_classify_all_kinds():
    known = {"2024-05-15": {"h15"}, "2024-05-16": {"h16"}}
    items = [
        item("2024-05-14", "h14"),          # даты нет в RAW, раньше границы 16 → late
        item("2024-05-15", "h15b"),         # дата есть, хеш другой → revised
        item("2024-05-16", "h16"),          # тот же хеш → unchanged
        item("2024-05-17", "h17"),          # новая дата после границы → new
    ]
    r = etl.classify_versions(items, known, watermark=date(2024, 5, 16))
    assert r["stats"] == {"files_seen": 4, "unchanged": 1, "new_dates": 1, "late_dates": 1, "revised_dates": 1}
    assert [i["date_req"] for i in r["to_load"]] == ["2024-05-14", "2024-05-15", "2024-05-17"]


def test_classify_dedup_inside_batch():
    r = etl.classify_versions([item("2024-05-17", "h", "a"), item("2024-05-17", "h", "b")], {}, None)
    assert len(r["to_load"]) == 1 and r["stats"]["unchanged"] == 1


def test_classify_replayed_old_version_is_not_rollback():
    """Повтор старой версии (она уже в RAW) пропускается и не откатывает CLEAN назад."""
    known = {"2024-05-15": {"v1", "v2"}}
    r = etl.classify_versions([item("2024-05-15", "v1")], known, date(2024, 5, 16))
    assert r["to_load"] == [] and r["stats"]["unchanged"] == 1


def test_bad_batch_id():
    with pytest.raises(etl.CbrConfigError):
        etl.list_source_items("../etc", None)


def test_missing_batch_dir():
    with pytest.raises(etl.CbrConfigError):
        etl.list_source_items("no_such_batch", None)


# --------------------------- сценарий на Postgres --------------------------- #
needs_db = pytest.mark.skipif(
    not (all(os.environ.get(k) for k in ("PG_HOST", "PG_DB", "PG_USER", "PG_PASSWORD"))
         and os.environ.get("CBR_TEST_ALLOW_DROP") == "1"),
    reason="нужны PG_* и CBR_TEST_ALLOW_DROP=1 (тест пересоздаёт схемы)",
)


def run_batch(batch_id: str, run_id: str) -> dict:
    """Те же шаги, что в DAG, одной функцией."""
    etl.init_schemas()
    wm = etl.get_watermark()
    items = etl.list_source_items(batch_id, wm)
    plan = etl.plan_changes([etl.fetch_item(i) for i in items], wm)
    raw_inserted = etl.load_raw(plan["to_load"], batch_id)
    applied = etl.apply_pending()
    etl.verify_consistency()
    etl.save_progress(run_id, batch_id, {**plan["stats"], "raw_inserted": raw_inserted,
                                         **{k: applied[k] for k in ("clean_inserted", "clean_updated", "clean_deleted")}})
    return {**plan["stats"], "raw_inserted": raw_inserted, **applied}


def q(sql, *args):
    with etl.db_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchall()


@pytest.fixture
def clean_db():
    with etl.db_connection() as conn, conn.cursor() as cur:
        cur.execute("DROP SCHEMA IF EXISTS cbr CASCADE; DROP SCHEMA IF EXISTS cbr_raw CASCADE; "
                    "DROP SCHEMA IF EXISTS cbr_meta CASCADE;")
    yield


@needs_db
def test_incremental_scenario(clean_db):
    # --- пакет 1: первичная загрузка ---
    r1 = run_batch("batch_1", "t1")
    assert (r1["new_dates"], r1["raw_inserted"], r1["clean_inserted"]) == (3, 3, 15)
    assert q("SELECT count(*) FROM cbr.valute_course")[0][0] == 15
    assert q("SELECT watermark_date FROM cbr_meta.load_state")[0][0] == date(2024, 5, 16)

    # --- пакет 2: новая дата, опоздавшая, пересмотр, повторная выдача ---
    r2 = run_batch("batch_2", "t2")
    assert (r2["new_dates"], r2["late_dates"], r2["revised_dates"], r2["unchanged"]) == (1, 1, 1, 1)
    assert (r2["raw_inserted"], r2["clean_inserted"], r2["clean_updated"], r2["clean_deleted"]) == (3, 10, 1, 1)
    assert q("SELECT count(*) FROM cbr.valute_course")[0][0] == 24
    assert str(q("SELECT value FROM cbr.valute_course WHERE date_req='2024-05-15' AND char_code='USD'")[0][0]) == "91.0999"
    assert q("SELECT count(*) FROM cbr.valute_course WHERE date_req='2024-05-15' AND char_code='KZT'")[0][0] == 0
    assert q("SELECT watermark_date FROM cbr_meta.load_state")[0][0] == date(2024, 5, 17)

    # --- повтор пакета 2: ничего не меняется ---
    r3 = run_batch("batch_2", "t3")
    assert (r3["unchanged"], r3["raw_inserted"], r3["clean_inserted"], r3["clean_updated"], r3["clean_deleted"]) == (4, 0, 0, 0, 0)
    assert q("SELECT count(*) FROM cbr.valute_course")[0][0] == 24
    assert q("SELECT count(*) FROM cbr_raw.daily_json")[0][0] == 6

    # --- повтор пакета 1 после пакета 2: старая версия не откатывает пересмотренные данные ---
    r4 = run_batch("batch_1", "t4")
    assert (r4["raw_inserted"], r4["clean_inserted"], r4["clean_updated"], r4["clean_deleted"]) == (0, 0, 0, 0)
    assert str(q("SELECT value FROM cbr.valute_course WHERE date_req='2024-05-15' AND char_code='USD'")[0][0]) == "91.0999"

    # --- ключ уникален, журнал на месте ---
    assert q("SELECT count(*) FROM (SELECT 1 FROM cbr.valute_course GROUP BY date_req, char_code HAVING count(*)>1) d")[0][0] == 0
    assert q("SELECT count(*) FROM cbr_meta.load_log")[0][0] == 4


@needs_db
def test_unapplied_raw_is_applied_on_next_run(clean_db):
    """Сбой между load_raw и apply_clean: следующий запуск сам применяет версии, оставшиеся в RAW."""
    run_batch("batch_1", "r1")
    # имитация: пакет 2 дошёл до RAW, но до CLEAN не дошёл
    etl.init_schemas()
    wm = etl.get_watermark()
    plan = etl.plan_changes([etl.fetch_item(i) for i in etl.list_source_items("batch_2", wm)], wm)
    etl.load_raw(plan["to_load"], "batch_2")
    assert q("SELECT count(*) FROM cbr_raw.daily_json WHERE applied_at IS NULL")[0][0] == 3
    assert q("SELECT count(*) FROM cbr.valute_course")[0][0] == 15

    r = run_batch("batch_2", "r2")  # в плане всё «unchanged» (хеши уже в RAW), но apply подхватывает pending
    assert r["unchanged"] == 4 and r["raw_inserted"] == 0
    assert (r["clean_inserted"], r["clean_updated"], r["clean_deleted"]) == (10, 1, 1)
    assert q("SELECT count(*) FROM cbr.valute_course")[0][0] == 24
