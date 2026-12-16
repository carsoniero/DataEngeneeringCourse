-- Карточки BI на mart.fx_scorecard (по одной строке на валюту)
-- KPI: последний курс выбранной валюты, руб.   (фильтр: currency_code)
SELECT last_rate_rub FROM mart.fx_scorecard WHERE currency_code = 'USD';
-- Сравнение валют: изменение с начала года, %
SELECT currency_code, chg_ytd_pct FROM mart.fx_scorecard ORDER BY chg_ytd_pct DESC;
-- Позиция в диапазоне 52 недель, %
SELECT currency_code, pos_in_range_pct FROM mart.fx_scorecard ORDER BY pos_in_range_pct DESC;
-- Таблица
SELECT * FROM mart.fx_scorecard ORDER BY currency_code;
-- Динамика (из fx_daily): курс и MA7, руб.   (фильтры: период, валюта)
SELECT rate_date, currency_code, rate_rub, ma7_rub FROM mart.fx_daily ORDER BY rate_date;
