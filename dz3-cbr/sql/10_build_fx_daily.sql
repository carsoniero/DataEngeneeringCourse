-- mart.fx_daily: день x валюта. Источник для fx_scorecard.
-- rate_rub = value / nominal (руб. за 1 единицу). Исключены value <= 0 и nominal <= 0.
-- Изменение считается к предыдущей ИМЕЮЩЕЙСЯ дате ряда валюты; у первой даты NULL (не 0).
CREATE SCHEMA IF NOT EXISTS mart;
CREATE TABLE IF NOT EXISTS mart.fx_daily (
    rate_date      date          NOT NULL,
    currency_code  text          NOT NULL,
    currency_name  text          NOT NULL,
    rate_rub       numeric(16,6) NOT NULL,   -- руб. за 1 ед. валюты
    prev_rate_rub  numeric(16,6),
    change_abs     numeric(16,6),            -- руб.
    change_pct     numeric(10,4),            -- %
    ma7_rub        numeric(16,6),            -- руб.; NULL, пока нет 7 дат
    PRIMARY KEY (rate_date, currency_code)
);

TRUNCATE mart.fx_daily;
INSERT INTO mart.fx_daily
WITH base AS (
    SELECT r.rate_date, r.currency_code, c.currency_name, r.value / c.nominal AS rate_rub
    FROM dds_fx.fact_rate r
    JOIN dds_fx.dim_currency c USING (currency_code)
    WHERE r.value > 0 AND c.nominal > 0
), w AS (
    SELECT b.*,
           lag(rate_rub) OVER (PARTITION BY currency_code ORDER BY rate_date) AS prev_rate_rub,
           CASE WHEN count(*) OVER s7 = 7 THEN avg(rate_rub) OVER s7 END      AS ma7_rub
    FROM base b
    WINDOW s7 AS (PARTITION BY currency_code ORDER BY rate_date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)
)
SELECT rate_date, currency_code, currency_name, rate_rub, prev_rate_rub,
       rate_rub - prev_rate_rub,
       round((rate_rub / prev_rate_rub - 1) * 100, 4),
       ma7_rub
FROM w;

SELECT count(*) AS rows, count(DISTINCT currency_code) AS currencies, min(rate_date), max(rate_date) FROM mart.fx_daily;
