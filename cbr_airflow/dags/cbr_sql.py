"""
Весь SQL пайплайна в одном месте.

Слои:
    cbr_raw.daily_json   RAW:   накопление принятых версий исходных пакетов (append-only)
    cbr.valute_course    CLEAN: актуальный типизированный срез (инкрементальный upsert)
    cbr_meta.*           служебные таблицы: граница загрузки и журнал запусков
"""

DDL_SQL = """
CREATE SCHEMA IF NOT EXISTS cbr_raw;
CREATE SCHEMA IF NOT EXISTS cbr;
CREATE SCHEMA IF NOT EXISTS cbr_meta;

-- RAW: каждая новая версия курсов за дату хранится целиком и никогда не меняется.
-- Версия определяется парой (date_req, payload_hash), поэтому одна и та же версия записывается один раз.
CREATE TABLE IF NOT EXISTS cbr_raw.daily_json (
    raw_id       BIGSERIAL   PRIMARY KEY,
    date_req     DATE        NOT NULL,
    payload_hash TEXT        NOT NULL,
    batch_id     TEXT        NOT NULL,
    source_ref   TEXT        NOT NULL,
    payload      JSONB       NOT NULL,
    fetched_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    applied_at   TIMESTAMPTZ,              -- NULL = версия ещё не применена к CLEAN
    UNIQUE (date_req, payload_hash)
);
CREATE INDEX IF NOT EXISTS ix_daily_json_pending ON cbr_raw.daily_json (date_req) WHERE applied_at IS NULL;

-- CLEAN: одна актуальная строка на (дата, валюта)
CREATE TABLE IF NOT EXISTS cbr.valute_course (
    date_req   DATE           NOT NULL,
    char_code  VARCHAR(3)     NOT NULL,
    num_code   VARCHAR(3),
    nominal    INTEGER        NOT NULL,
    name       TEXT           NOT NULL,
    value      NUMERIC(18, 4) NOT NULL,
    loaded_at  TIMESTAMPTZ    NOT NULL DEFAULT now()
);
ALTER TABLE cbr.valute_course ADD COLUMN IF NOT EXISTS src_raw_id BIGINT;
ALTER TABLE cbr.valute_course ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

-- META: граница загрузки (watermark) и журнал запусков
CREATE TABLE IF NOT EXISTS cbr_meta.load_state (
    pipeline       TEXT PRIMARY KEY,
    watermark_date DATE        NOT NULL,
    last_batch_id  TEXT,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS cbr_meta.load_log (
    run_id         TEXT PRIMARY KEY,
    batch_id       TEXT        NOT NULL,
    finished_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    files_seen     INTEGER     NOT NULL,
    unchanged      INTEGER     NOT NULL,
    new_dates      INTEGER     NOT NULL,
    late_dates     INTEGER     NOT NULL,
    revised_dates  INTEGER     NOT NULL,
    raw_inserted   INTEGER     NOT NULL,
    clean_inserted INTEGER     NOT NULL,
    clean_updated  INTEGER     NOT NULL,
    clean_deleted  INTEGER     NOT NULL,
    watermark_date DATE
);
"""

# Без уникального индекса конструкция ON CONFLICT (date_req, char_code) не работает.
UNIQUE_INDEX_SQL = """
CREATE UNIQUE INDEX IF NOT EXISTS ux_valute_course_date_char
    ON cbr.valute_course (date_req, char_code);
"""

# ------------------------------- граница загрузки ------------------------------- #
GET_WATERMARK_SQL = "SELECT watermark_date FROM cbr_meta.load_state WHERE pipeline = %(pipeline)s"

# Граница только растёт (GREATEST): опоздавшая дата не откатывает прогресс назад.
SAVE_WATERMARK_SQL = """
INSERT INTO cbr_meta.load_state (pipeline, watermark_date, last_batch_id)
SELECT %(pipeline)s, max(date_req), %(batch_id)s FROM cbr_raw.daily_json
HAVING max(date_req) IS NOT NULL
ON CONFLICT (pipeline) DO UPDATE
SET watermark_date = GREATEST(cbr_meta.load_state.watermark_date, EXCLUDED.watermark_date),
    last_batch_id  = EXCLUDED.last_batch_id,
    updated_at     = now()
RETURNING watermark_date
"""

SAVE_LOG_SQL = """
INSERT INTO cbr_meta.load_log
    (run_id, batch_id, files_seen, unchanged, new_dates, late_dates, revised_dates,
     raw_inserted, clean_inserted, clean_updated, clean_deleted, watermark_date)
VALUES
    (%(run_id)s, %(batch_id)s, %(files_seen)s, %(unchanged)s, %(new_dates)s, %(late_dates)s, %(revised_dates)s,
     %(raw_inserted)s, %(clean_inserted)s, %(clean_updated)s, %(clean_deleted)s, %(watermark_date)s)
ON CONFLICT (run_id) DO UPDATE SET            -- ретрай задачи перезаписывает свою же строку журнала
    batch_id = EXCLUDED.batch_id, finished_at = now(), files_seen = EXCLUDED.files_seen,
    unchanged = EXCLUDED.unchanged, new_dates = EXCLUDED.new_dates, late_dates = EXCLUDED.late_dates,
    revised_dates = EXCLUDED.revised_dates, raw_inserted = EXCLUDED.raw_inserted,
    clean_inserted = EXCLUDED.clean_inserted, clean_updated = EXCLUDED.clean_updated,
    clean_deleted = EXCLUDED.clean_deleted, watermark_date = EXCLUDED.watermark_date
"""

# ------------------------------------ RAW ------------------------------------ #
KNOWN_HASHES_SQL = "SELECT date_req, payload_hash FROM cbr_raw.daily_json WHERE date_req = ANY(%(dates)s)"

INSERT_RAW_SQL = """
INSERT INTO cbr_raw.daily_json (date_req, payload_hash, batch_id, source_ref, payload)
VALUES (%(date_req)s, %(payload_hash)s, %(batch_id)s, %(source_ref)s, %(payload)s::jsonb)
ON CONFLICT (date_req, payload_hash) DO NOTHING
"""

# ----------------------------- RAW -> CLEAN (инкремент) ----------------------------- #
# Для каждой даты, у которой есть непримененная версия, берём самую новую (max raw_id).
PENDING_SQL = """
SELECT date_req, max(raw_id)
FROM cbr_raw.daily_json
WHERE applied_at IS NULL
GROUP BY date_req
ORDER BY date_req
"""

# UPSERT применяет изменения без дублей:
#   - новой паре (date_req, char_code) соответствует INSERT;
#   - существующая строка обновляется, только если реально изменились значения (WHERE ... IS DISTINCT FROM),
#     поэтому одинаковые данные не вызывают лишних записей;
#   - (xmax = 0) отличает вставку от обновления: в Postgres у только что вставленной строки xmax равен 0.
UPSERT_CLEAN_SQL = """
INSERT INTO cbr.valute_course AS t (date_req, char_code, num_code, nominal, name, value, src_raw_id)
SELECT r.date_req,
       v.item ->> 'CharCode',
       v.item ->> 'NumCode',
       (v.item ->> 'Nominal')::int,
       v.item ->> 'Name',
       (v.item ->> 'Value')::numeric,
       r.raw_id
FROM cbr_raw.daily_json AS r
CROSS JOIN LATERAL jsonb_each(r.payload -> 'Valute') AS v(code, item)
WHERE r.raw_id = %(raw_id)s
ON CONFLICT (date_req, char_code) DO UPDATE
SET num_code   = EXCLUDED.num_code,
    nominal    = EXCLUDED.nominal,
    name       = EXCLUDED.name,
    value      = EXCLUDED.value,
    src_raw_id = EXCLUDED.src_raw_id,
    updated_at = now()
WHERE (t.num_code, t.nominal, t.name, t.value)
      IS DISTINCT FROM (EXCLUDED.num_code, EXCLUDED.nominal, EXCLUDED.name, EXCLUDED.value)
RETURNING (xmax = 0) AS was_inserted
"""

# Удаления: валюта, которой нет в новой версии той же даты, убирается из CLEAN.
# В RAW прежняя версия остаётся, история не теряется.
DELETE_MISSING_SQL = """
DELETE FROM cbr.valute_course AS c
WHERE c.date_req = %(date_req)s
  AND NOT EXISTS (
        SELECT 1
        FROM cbr_raw.daily_json AS r,
             LATERAL jsonb_object_keys(r.payload -> 'Valute') AS k(code)
        WHERE r.raw_id = %(raw_id)s AND k.code = c.char_code)
"""

# Версии старше применённой считаем заменёнными и тоже помечаем применёнными.
MARK_APPLIED_SQL = """
UPDATE cbr_raw.daily_json
SET applied_at = now()
WHERE date_req = %(date_req)s AND applied_at IS NULL AND raw_id <= %(raw_id)s
"""

# ------------------------------------ проверки ------------------------------------ #
DUPLICATE_KEYS_SQL = """
SELECT count(*) FROM (
    SELECT 1 FROM cbr.valute_course GROUP BY date_req, char_code HAVING count(*) > 1
) d
"""

PENDING_COUNT_SQL = "SELECT count(*) FROM cbr_raw.daily_json WHERE applied_at IS NULL"

MISMATCH_SQL = """
WITH latest AS (
    SELECT DISTINCT ON (date_req)
           date_req, payload
    FROM cbr_raw.daily_json
    ORDER BY date_req, raw_id DESC
),
expected AS (
    SELECT
        l.date_req,
        v.key AS char_code,
        (v.value ->> 'Value')::numeric(18,4)  AS value,   -- было ::numeric
        (v.value ->> 'Nominal')::int          AS nominal  -- было ::numeric
    FROM latest l
    CROSS JOIN LATERAL jsonb_each(l.payload -> 'Valute') AS v
),
actual AS (
    SELECT
        date_req,
        char_code,
        value,
        nominal
    FROM cbr.valute_course
),
differences AS (
    SELECT
        COALESCE(e.date_req, a.date_req) AS date_req,
        COALESCE(e.char_code, a.char_code) AS char_code
    FROM expected e
    FULL OUTER JOIN actual a
        ON e.date_req = a.date_req
       AND e.char_code = a.char_code
    WHERE
        e.char_code IS NULL
        OR a.char_code IS NULL
        OR e.value IS DISTINCT FROM a.value
        OR e.nominal IS DISTINCT FROM a.nominal
)
SELECT
    date_req,
    count(*) AS mismatches
FROM differences
GROUP BY date_req
ORDER BY date_req;
"""
