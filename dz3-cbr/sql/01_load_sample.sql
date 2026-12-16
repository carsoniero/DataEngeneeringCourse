-- Запуск из корня репозитория. Повтор безопасен (TRUNCATE).
TRUNCATE dds_fx.fact_rate, dds_fx.dim_currency CASCADE;
\copy dds_fx.dim_currency (currency_code, cbr_id, currency_name, nominal) FROM 'data/sample/dim_currency.csv' WITH (FORMAT csv, HEADER true)
\copy dds_fx.fact_rate (rate_date, currency_code, value) FROM 'data/sample/fact_rate.csv' WITH (FORMAT csv, HEADER true)
SELECT count(*) AS rates, min(rate_date), max(rate_date), count(DISTINCT currency_code) AS currencies FROM dds_fx.fact_rate;
