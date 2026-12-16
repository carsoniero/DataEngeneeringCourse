-- =====================================================================
-- mart.fx_scorecard: зерно = валюта (1 строка на currency_code), состояние на её последнюю дату.
-- Потребитель: аналитик/казначей. Вопрос: что происходит с каждой валютой сейчас?
-- Правила:
--  * as_of_date = последняя дата курса валюты в mart.fx_daily;
--  * chg_Nd_pct = (last / курс на последнюю имеющуюся дату <= as_of - N дней - 1) * 100;
--  * chg_ytd_pct = от последнего курса предыдущего года; chg_1y_pct = от курса год назад;
--  * min/max_52w = экстремумы за окно as_of-364 .. as_of; pos_in_range_pct = (last-min)/(max-min)*100;
--  * volatility_30d_pct = stddev_samp дневных change_pct за (as_of-30, as_of], obs_30d = число наблюдений;
--  * если истории не хватает - показатель NULL (не 0).
-- Пересобирается целиком (TRUNCATE + INSERT), поэтому повтор идемпотентен.
-- =====================================================================
CREATE TABLE IF NOT EXISTS mart.fx_scorecard (
    currency_code       text PRIMARY KEY,
    currency_name       text          NOT NULL,
    as_of_date          date          NOT NULL,
    first_date          date          NOT NULL,
    last_rate_rub       numeric(16,6) NOT NULL,   -- руб. за 1 ед.
    last_change_pct     numeric(10,4),            -- % к предыдущей дате
    chg_7d_pct          numeric(10,4),            -- %
    chg_30d_pct         numeric(10,4),            -- %
    chg_ytd_pct         numeric(10,4),            -- % с начала года
    chg_1y_pct          numeric(10,4),            -- % за год
    min_52w_rub         numeric(16,6) NOT NULL,   -- руб.
    max_52w_rub         numeric(16,6) NOT NULL,   -- руб.
    pos_in_range_pct    numeric(10,2),            -- % (0 = минимум, 100 = максимум диапазона 52 нед.)
    volatility_30d_pct  numeric(10,4),            -- п.п. (ст. отклонение дневных изменений)
    obs_30d             int           NOT NULL    -- шт. наблюдений в окне 30 дней
);

TRUNCATE mart.fx_scorecard;
INSERT INTO mart.fx_scorecard
WITH last AS (
    SELECT DISTINCT ON (currency_code)
           currency_code, currency_name, rate_date AS as_of_date, rate_rub AS last_rate_rub, change_pct AS last_change_pct
    FROM mart.fx_daily
    ORDER BY currency_code, rate_date DESC
), agg AS (
    SELECT l.currency_code,
           min(d.rate_date) AS first_date,
           min(d.rate_rub) FILTER (WHERE d.rate_date >= l.as_of_date - 364) AS min_52w_rub,
           max(d.rate_rub) FILTER (WHERE d.rate_date >= l.as_of_date - 364) AS max_52w_rub,
           stddev_samp(d.change_pct) FILTER (WHERE d.rate_date > l.as_of_date - 30) AS volatility_30d_pct,
           count(*) FILTER (WHERE d.rate_date > l.as_of_date - 30)                 AS obs_30d
    FROM last l JOIN mart.fx_daily d USING (currency_code)
    GROUP BY l.currency_code
)
SELECT l.currency_code, l.currency_name, l.as_of_date, a.first_date, l.last_rate_rub, l.last_change_pct,
       round((l.last_rate_rub / b7.rate_rub   - 1) * 100, 4),
       round((l.last_rate_rub / b30.rate_rub  - 1) * 100, 4),
       round((l.last_rate_rub / bytd.rate_rub - 1) * 100, 4),
       round((l.last_rate_rub / b1y.rate_rub  - 1) * 100, 4),
       a.min_52w_rub, a.max_52w_rub,
       round((l.last_rate_rub - a.min_52w_rub) / NULLIF(a.max_52w_rub - a.min_52w_rub, 0) * 100, 2),
       round(a.volatility_30d_pct, 4),
       a.obs_30d
FROM last l
JOIN agg a USING (currency_code)
LEFT JOIN LATERAL (SELECT rate_rub FROM mart.fx_daily d WHERE d.currency_code = l.currency_code
                   AND d.rate_date <= l.as_of_date - 7 ORDER BY d.rate_date DESC LIMIT 1) b7 ON true
LEFT JOIN LATERAL (SELECT rate_rub FROM mart.fx_daily d WHERE d.currency_code = l.currency_code
                   AND d.rate_date <= l.as_of_date - 30 ORDER BY d.rate_date DESC LIMIT 1) b30 ON true
LEFT JOIN LATERAL (SELECT rate_rub FROM mart.fx_daily d WHERE d.currency_code = l.currency_code
                   AND d.rate_date < date_trunc('year', l.as_of_date)::date ORDER BY d.rate_date DESC LIMIT 1) bytd ON true
LEFT JOIN LATERAL (SELECT rate_rub FROM mart.fx_daily d WHERE d.currency_code = l.currency_code
                   AND d.rate_date <= l.as_of_date - 365 ORDER BY d.rate_date DESC LIMIT 1) b1y ON true;

SELECT count(*) AS rows, count(DISTINCT currency_code) AS distinct_keys FROM mart.fx_scorecard;
