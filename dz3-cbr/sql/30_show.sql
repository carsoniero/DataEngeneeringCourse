SELECT currency_code, as_of_date, last_rate_rub, chg_7d_pct, chg_30d_pct, chg_ytd_pct, chg_1y_pct,
       min_52w_rub, max_52w_rub, pos_in_range_pct, volatility_30d_pct, obs_30d
FROM mart.fx_scorecard ORDER BY currency_code;
