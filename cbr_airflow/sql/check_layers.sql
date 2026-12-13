-- Чтение результата каждого слоя и проверки целостности.
-- Запуск: см. README, раздел «Команды чтения слоёв».

\echo '=== RAW: версии пакетов (cbr_raw.daily_json) ==='
SELECT raw_id, date_req, left(payload_hash, 8) AS hash8, batch_id,
       (applied_at IS NOT NULL) AS applied
FROM cbr_raw.daily_json
ORDER BY date_req, raw_id;

\echo '=== CLEAN: строк по датам (cbr.valute_course) ==='
SELECT date_req, count(*) AS currencies
FROM cbr.valute_course
GROUP BY date_req
ORDER BY date_req;

\echo '=== CLEAN: пример строк за 2024-05-15 ==='
SELECT date_req, char_code, nominal, value, src_raw_id
FROM cbr.valute_course
WHERE date_req = '2024-05-15'
ORDER BY char_code;

\echo '=== META: граница загрузки ==='
SELECT pipeline, watermark_date, last_batch_id FROM cbr_meta.load_state;

\echo '=== META: журнал запусков ==='
SELECT batch_id, files_seen AS seen, unchanged, new_dates AS new, late_dates AS late, revised_dates AS revised,
       raw_inserted AS raw_ins, clean_inserted AS ins, clean_updated AS upd, clean_deleted AS del
FROM cbr_meta.load_log
ORDER BY finished_at;

\echo '=== DWH: SCD2-справочник cbr_dwh.dim_currency_scd2 ==='
SELECT char_code, version_no AS v, name, nominal, valid_from, valid_to, is_current AS current, last_seen_date AS last_seen
FROM cbr_dwh.dim_currency_scd2
ORDER BY char_code, valid_from;

\echo '=== DWH: факт cbr_dwh.fct_currency_rate_daily, строк по датам ==='
SELECT date_req, count(*) AS rates FROM cbr_dwh.fct_currency_rate_daily GROUP BY date_req ORDER BY date_req;

\echo '=== DWH: point-in-time join, KZT (rate_enriched) ==='
SELECT date_req, char_code, version_no AS v, name, value
FROM cbr_dwh.rate_enriched WHERE char_code = 'KZT' ORDER BY date_req;

\echo '=== ПРОВЕРКИ ==='
SELECT
    (SELECT count(*) FROM cbr_raw.daily_json)                                      AS raw_rows,
    (SELECT count(*) FROM cbr.valute_course)                                       AS clean_rows,
    (SELECT count(*) FROM (SELECT 1 FROM cbr.valute_course
                           GROUP BY date_req, char_code HAVING count(*) > 1) d)    AS duplicate_keys,
    (SELECT count(*) FROM cbr_raw.daily_json WHERE applied_at IS NULL)             AS pending_versions;

\echo '=== ПРОВЕРКИ SCD2 (0 строк = нарушений нет) ==='
SELECT
    (SELECT count(*) FROM (SELECT 1 FROM cbr_dwh.dim_currency_scd2 GROUP BY char_code
                           HAVING count(*) FILTER (WHERE is_current) <> 1) x)          AS keys_without_single_current,
    (SELECT count(*) FROM cbr_dwh.dim_currency_scd2 a JOIN cbr_dwh.dim_currency_scd2 b
        ON a.char_code = b.char_code AND a.currency_key <> b.currency_key
       AND a.valid_from < b.valid_to AND b.valid_from < a.valid_to)                    AS overlapping_pairs,
    (SELECT count(*) FROM cbr_dwh.dim_currency_scd2)                                   AS dim_versions;

\echo '=== КОНТРОЛЬНЫЕ СУММЫ (одинаковые до и после повтора = данные не изменились) ==='
SELECT
    (SELECT md5(string_agg(raw_id || ':' || payload_hash, ',' ORDER BY raw_id)) FROM cbr_raw.daily_json)          AS raw_md5,
    (SELECT md5(string_agg(date_req || char_code || nominal || value, ',' ORDER BY date_req, char_code))
       FROM cbr.valute_course)                                                                                    AS clean_md5,
    (SELECT md5(string_agg(currency_key || valid_to, ',' ORDER BY currency_key)) FROM cbr_dwh.dim_currency_scd2)   AS dim_md5,
    (SELECT md5(string_agg(rate_key || value, ',' ORDER BY rate_key)) FROM cbr_dwh.fct_currency_rate_daily)       AS fct_md5;
