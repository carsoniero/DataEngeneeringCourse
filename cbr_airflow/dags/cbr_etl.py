"""
Логика инкрементальной загрузки курсов ЦБ РФ в Postgres. Не зависит от Airflow, поэтому тестируется отдельно.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterator

import psycopg2
import psycopg2.errors
import requests

try:  # python-dotenv нужен только для локального запуска; в Docker переменные приходят из окружения
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

from cbr_sql import (
    DDL_SQL, UNIQUE_INDEX_SQL, GET_WATERMARK_SQL, SAVE_WATERMARK_SQL, SAVE_LOG_SQL, KNOWN_HASHES_SQL,
    INSERT_RAW_SQL, PENDING_SQL, UPSERT_CLEAN_SQL, DELETE_MISSING_SQL, MARK_APPLIED_SQL,
    DUPLICATE_KEYS_SQL, PENDING_COUNT_SQL, MISMATCH_SQL,
)

log = logging.getLogger(__name__)

PIPELINE = "cbr_daily_rates"
ARCHIVE_URL_TEMPLATE = "https://www.cbr-xml-daily.ru/archive/{d:%Y/%m/%d}/daily_json.js"
_BATCH_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


# --------------------------------------------------------------------------- #
# Исключения: от типа зависит, нужен ли retry
# --------------------------------------------------------------------------- #
class CbrError(Exception):
    """Базовая ошибка пайплайна."""


class CbrConfigError(CbrError):
    """Нет или неверны настройки. Повтор не поможет."""


class CbrFetchError(CbrError):
    """Сеть, HTTP или чтение файла. Может быть временной, имеет смысл повторить."""


class CbrDataError(CbrError):
    """Пакет получен, но данные невалидны. Повтор не поможет."""


class CbrDbError(CbrError):
    """Ошибка Postgres. Часто временная (соединение), поэтому ретраим."""


#загрузка переменных окружения
def _load_env_file() -> None:

    path = Path("/opt/airflow/.env")

    if not path.is_file():
        raise CbrConfigError(f"Файл окружения не найден: {path}")

    load_dotenv(path)
    

#есть два разных сценария пользования с Airflow и без него
def load_db_settings() -> dict:
    _load_env_file()
    conn_id = os.environ.get("PG_CONN_ID", "warehouse")
    try:
        from airflow.hooks.base import BaseHook
        c = BaseHook.get_connection(conn_id)
        if c.host and c.login:
            return {"host": c.host, "port": int(c.port or 5432), "dbname": c.schema or "",
                    "user": c.login, "password": c.password or ""}
    except ImportError:
        pass  # Airflow не установлен: запуск вне Airflow
    except Exception as e:  # подключение не найдено или недоступна БД метаданных
        log.info("Airflow Connection %s не найдено (%s), пробуем переменные PG_*", conn_id, type(e).__name__)

    required = ("PG_HOST", "PG_DB", "PG_USER", "PG_PASSWORD")
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise CbrConfigError(
            f"Не найдено подключение к хранилищу: нет Airflow Connection {conn_id!r} и не заданы "
            f"переменные {', '.join(missing)}."
        )
    try:
        port = int(os.environ.get("PG_PORT", "5432"))
    except ValueError as e:
        raise CbrConfigError(f"PG_PORT должен быть числом, получено: {os.environ['PG_PORT']!r}") from e
    return {"host": os.environ["PG_HOST"], "port": port, "dbname": os.environ["PG_DB"],
            "user": os.environ["PG_USER"], "password": os.environ["PG_PASSWORD"]}

#для локальной загрузки
def source_mode() -> str:
    _load_env_file()
    mode = os.environ.get("CBR_SOURCE_MODE", "files").lower()
    if mode not in ("files", "http"):
        raise CbrConfigError(f"CBR_SOURCE_MODE должен быть files или http, получено: {mode!r}")
    return mode

#для локальной загрузки
def batches_dir() -> Path:
    _load_env_file()
    default = Path(__file__).resolve().parents[1] / "data" / "batches"
    return Path(os.environ.get("CBR_BATCHES_DIR", default))



# Источник: список пакетов и получение содержимого
def list_source_items(batch_id: str, watermark: date | None, lookback_days: int = 7,
                      start_date: str | None = None, today: date | None = None) -> list[dict]:
        folder = batches_dir() / batch_id
        if not folder.is_dir():
            raise CbrConfigError(f"Каталог батча не найден: {folder}")
        return [{"ref": str(p)} for p in sorted(folder.glob("*.json"))]



def fetch_item(item: dict) -> dict:
    ref = item["ref"]

    try:
        text = Path(ref).read_text(encoding="utf-8")
    except OSError as e:
        raise CbrFetchError(
            f"Не удалось прочитать файл батча {ref}: {e}"
        ) from e

    return {"ref": ref, "text": text}


@dataclass(frozen=True)
class Parsed:
    date_req: date
    currencies: int
    payload_hash: str


_REQUIRED_FIELDS = ("CharCode", "NumCode", "Nominal", "Name", "Value")

#приходит json, он парсится, загружается в RAW в виде таблицы PostgreSQL
def parse_and_validate(text: str) -> Parsed:
    """Проверяет структуру пакета и считает хеш версии."""
    try:
        data = json.loads(text, parse_float=Decimal)
    except json.JSONDecodeError as e:
        raise CbrDataError(f"Пакет не является корректным JSON: {e}") from e
    if not isinstance(data, dict):
        raise CbrDataError("Корень пакета должен быть JSON-объектом")

    try:
        date_req = datetime.fromisoformat(data["Date"]).date()
    except (KeyError, TypeError, ValueError) as e:
        raise CbrDataError("В пакете нет корректного поля Date (ожидается ISO 8601)") from e

    valutes = data.get("Valute")
    if not isinstance(valutes, dict) or not valutes:
        raise CbrDataError("В пакете нет непустого раздела Valute")

    canon: dict[str, list] = {}
    for code, item in sorted(valutes.items()):
        missing = [f for f in _REQUIRED_FIELDS if f not in item]
        if missing:
            raise CbrDataError(f"У валюты {code} нет полей: {', '.join(missing)}")
        try:
            value = Decimal(str(item["Value"]))
            nominal = int(item["Nominal"])
        except (InvalidOperation, ValueError, TypeError) as e:
            raise CbrDataError(f"У валюты {code} некорректные Value/Nominal: {item!r}") from e
        if value <= 0 or nominal <= 0:
            raise CbrDataError(f"У валюты {code} неположительное значение: Value={value}, Nominal={nominal}")
        if item["CharCode"] != code:
            raise CbrDataError(f"Ключ {code} не совпадает с CharCode {item['CharCode']}")
        canon[code] = [str(item["NumCode"]), nominal, item["Name"], format(value.normalize(), "f")]

    # Хеш по бизнес-содержимому: Timestamp, PreviousDate и т.п. намеренно не входят,
    # иначе каждая повторная выдача выглядела бы как «изменение».
    digest = hashlib.sha256(
        json.dumps({"date": date_req.isoformat(), "valute": canon}, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return Parsed(date_req=date_req, currencies=len(valutes), payload_hash=digest)


def classify_versions(items: list[dict], known: dict[str, set[str]], watermark: date | None) -> dict:
    """
    Определяет, что нужно загрузить. items: [{'date_req', 'payload_hash', 'ref', 'text'}].
    known: {iso_date: {хеши версий, уже лежащих в RAW}}.

      unchanged — такая версия этой даты уже есть в RAW (повторная выдача или повтор батча): пропускаем;
      new       — даты ещё нет в RAW и она позже границы загрузки;
      late      — даты ещё нет в RAW, но она не позже границы (опоздавшая запись);
      revised   — дата есть, но содержимое отличается (источник пересмотрел курсы).
    """
    seen_in_batch: set[tuple[str, str]] = set()
    to_load: list[dict] = []
    stats = {"files_seen": len(items), "unchanged": 0, "new_dates": 0, "late_dates": 0, "revised_dates": 0}

    for it in sorted(items, key=lambda x: (x["date_req"], x["ref"])):
        key = (it["date_req"], it["payload_hash"])
        if key in seen_in_batch or it["payload_hash"] in known.get(it["date_req"], set()):
            stats["unchanged"] += 1
            continue
        seen_in_batch.add(key)
        if it["date_req"] not in known:
            is_late = watermark is not None and date.fromisoformat(it["date_req"]) <= watermark
            stats["late_dates" if is_late else "new_dates"] += 1
        else:
            stats["revised_dates"] += 1
        to_load.append(it)
    return {"to_load": to_load, "stats": stats}


# Работа с Postgres
@contextmanager
def db_connection() -> Iterator["psycopg2.extensions.connection"]:
    """Соединение с коммитом при успехе и откатом при любой ошибке."""
    settings = load_db_settings()
    try:
        conn = psycopg2.connect(connect_timeout=10, **settings)
    except psycopg2.Error as e:
        raise CbrDbError(
            f"Не удалось подключиться к Postgres {settings['host']}:{settings['port']}/{settings['dbname']} "
            f"под пользователем {settings['user']}. Проверьте подключение и доступность сервера: {e}"
        ) from e
    try:
        yield conn
        conn.commit()
    except psycopg2.Error as e:
        conn.rollback()
        raise CbrDbError(f"Ошибка при работе с БД, транзакция отменена: {str(e).strip()}") from e
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

#инкрементальная загрузка
#инициализация схемы
def init_schemas() -> None:
    """Схемы, таблицы и уникальный индекс. Безопасно вызывать многократно."""
    with db_connection() as conn, conn.cursor() as cur:
        cur.execute(DDL_SQL)
        try:
            cur.execute(UNIQUE_INDEX_SQL)
        except psycopg2.errors.UniqueViolation as e:
            raise CbrDbError(
                "Нельзя создать уникальный индекс (date_req, char_code): в cbr.valute_course уже есть дубли. "
                "Удалите их и перезапустите задачу."
            ) from e

#последняя обработанная дата
def get_watermark() -> date | None:
    with db_connection() as conn, conn.cursor() as cur:
        cur.execute(GET_WATERMARK_SQL, {"pipeline": PIPELINE})
        row = cur.fetchone()
    return row[0] if row else None

#по указанной дате возращает словарь
def get_known_hashes(dates: list[str]) -> dict[str, set[str]]:
    known: dict[str, set[str]] = {}
    if not dates: return known
    with db_connection() as conn, conn.cursor() as cur:
        cur.execute(KNOWN_HASHES_SQL, {"dates": [date.fromisoformat(d) for d in dates]})
        for d, h in cur.fetchall():
            known.setdefault(d.isoformat(), set()).add(h)
    return known

#проверенные пакеты, на вход подаются даты 
def plan_changes(fetched: list[dict], watermark: date | None) -> dict:
    parsed: list[dict] = []
    for f in fetched:
        if not f or f.get("text") is None: continue  # на эту дату пакета нет
        try:
            p = parse_and_validate(f["text"])
        except CbrDataError as e:
            raise CbrDataError(f"{f['ref']}: {e}") from e
        parsed.append({"date_req": p.date_req.isoformat(), "payload_hash": p.payload_hash,
                       "ref": f["ref"], "text": f["text"]})
    known = get_known_hashes(sorted({p["date_req"] for p in parsed}))
    return classify_versions(parsed, known, watermark)

#добавляет записи в таблицу RAW в PostgreSQL
def load_raw(items: list[dict], batch_id: str) -> int:
    inserted = 0
    with db_connection() as conn, conn.cursor() as cur:
        for it in items:
            cur.execute(INSERT_RAW_SQL, {
                "date_req": it["date_req"], "payload_hash": it["payload_hash"], "batch_id": batch_id,
                "source_ref": it["ref"], "payload": it["text"],
            })
            inserted += cur.rowcount
    return inserted

#RAW -> CLEAN
def apply_pending() -> dict:
    """
    """
    totals = {"clean_inserted": 0, "clean_updated": 0, "clean_deleted": 0, "dates_applied": 0}
    with db_connection() as conn, conn.cursor() as cur:
        cur.execute(PENDING_SQL)
        for date_req, raw_id in cur.fetchall():
            params = {"date_req": date_req, "raw_id": raw_id}
            cur.execute(UPSERT_CLEAN_SQL, params)
            flags = [row[0] for row in cur.fetchall()]  # строки, которые реально вставлены или изменены
            inserted = sum(1 for f in flags if f)
            totals["clean_inserted"] += inserted
            totals["clean_updated"] += len(flags) - inserted
            cur.execute(DELETE_MISSING_SQL, params)
            totals["clean_deleted"] += cur.rowcount
            cur.execute(MARK_APPLIED_SQL, params)
            totals["dates_applied"] += 1
    return totals


def verify_consistency() -> dict:
    """Контроль слоёв: нет дублей ключа, нет непримененных версий, CLEAN совпадает с последней версией RAW."""
    with db_connection() as conn, conn.cursor() as cur:
        cur.execute(DUPLICATE_KEYS_SQL)
        duplicates = cur.fetchone()[0]
        cur.execute(PENDING_COUNT_SQL)
        pending = cur.fetchone()[0]
        cur.execute(MISMATCH_SQL)
        mismatches = cur.fetchall()
    if duplicates:
        raise CbrDataError(f"В cbr.valute_course найдено {duplicates} дублирующихся ключей (date_req, char_code)")
    if pending:
        raise CbrDataError(f"В RAW остались неприменённые версии: {pending}")
    if mismatches:
        raise CbrDataError(
            "CLEAN не совпадает с RAW: " + "; ".join(
                f"{date_req}: обнаружено расхождений: {count}"
                for date_req, count in mismatches
            )
        )
    return {"duplicate_keys": duplicates, "pending_versions": pending, "mismatched_dates": 0}

#watermark - контрольная дата
def save_progress(run_id: str, batch_id: str, stats: dict) -> date | None:
    """Сдвигает границу загрузки и пишет журнал. Вызывается только после успешной проверки."""
    with db_connection() as conn, conn.cursor() as cur:
        cur.execute(SAVE_WATERMARK_SQL, {"pipeline": PIPELINE, "batch_id": batch_id})
        row = cur.fetchone()
        watermark = row[0] if row else None
        cur.execute(SAVE_LOG_SQL, {"run_id": run_id, "batch_id": batch_id, "watermark_date": watermark, **stats})
    return watermark
