"""Проверки mart.fx_scorecard. Требуют загруженный dds_fx (sql/01_load_sample.sql). Запуск: pytest -v tests"""
import os
import statistics
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import psycopg2
import pytest

ROOT = Path(__file__).resolve().parents[1]
SQL = [(ROOT / "sql" / f).read_text(encoding="utf-8")
       for f in ("10_build_fx_daily.sql", "20_build_fx_scorecard.sql")]


def _env():
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


_env()


def build(cur):
    for s in SQL:
        cur.execute(s)


@pytest.fixture()
def cur():
    conn = psycopg2.connect(host=os.getenv("PGHOST", "localhost"), port=os.getenv("POSTGRES_PORT", "5432"),
                            user=os.getenv("POSTGRES_USER", "analytics"), password=os.getenv("POSTGRES_PASSWORD", ""),
                            dbname=os.getenv("POSTGRES_DB", "shop"))
    c = conn.cursor()
    build(c)
    conn.commit()
    yield c
    conn.rollback()
    conn.close()


def raw_series(cur, code):
    """Независимый расчёт: курсы прямо из DDS, без mart.fx_daily."""
    cur.execute("""SELECT r.rate_date, r.value / c.nominal FROM dds_fx.fact_rate r
                   JOIN dds_fx.dim_currency c USING (currency_code)
                   WHERE currency_code = %s AND r.value > 0 ORDER BY 1""", (code,))
    return cur.fetchall()


def snapshot(cur):
    cur.execute("SELECT * FROM mart.fx_scorecard ORDER BY currency_code")
    return cur.fetchall()


# ---------- 1. ключ и обязательные поля ----------
def test_key_and_required_fields(cur):
    cur.execute("SELECT count(*), count(DISTINCT currency_code) FROM mart.fx_scorecard")
    n, d = cur.fetchone()
    assert n == d > 0
    cur.execute("""SELECT count(*) FROM mart.fx_scorecard WHERE as_of_date IS NULL OR last_rate_rub IS NULL
                   OR min_52w_rub IS NULL OR max_52w_rub IS NULL OR obs_30d IS NULL""")
    assert cur.fetchone()[0] == 0
    cur.execute("SELECT count(*) FROM (SELECT 1 FROM mart.fx_daily GROUP BY rate_date, currency_code HAVING count(*)>1) x")
    assert cur.fetchone()[0] == 0


# ---------- 2. сверка с независимым расчётом ----------
def test_last_rate_respects_nominal(cur):
    cur.execute("SELECT currency_code, as_of_date, last_rate_rub FROM mart.fx_scorecard")
    for code, as_of, last in cur.fetchall():
        d, v = raw_series(cur, code)[-1]
        assert d == as_of
        assert abs(last - v) < Decimal("0.000001"), f"{code}: курс не приведён к 1 единице"


def test_changes_match_python_calc(cur):
    cur.execute("""SELECT currency_code, as_of_date, last_rate_rub, chg_7d_pct, chg_30d_pct, chg_ytd_pct,
                          min_52w_rub, max_52w_rub, pos_in_range_pct, volatility_30d_pct FROM mart.fx_scorecard""")
    for code, as_of, last, c7, c30, cytd, mn, mx, pos, vol in cur.fetchall():
        s = raw_series(cur, code)

        def base(pred):
            return [v for d, v in s if pred(d)][-1]

        assert abs(c7 - round((last / base(lambda d: d <= as_of - timedelta(7)) - 1) * 100, 4)) < Decimal("0.0002")
        assert abs(c30 - round((last / base(lambda d: d <= as_of - timedelta(30)) - 1) * 100, 4)) < Decimal("0.0002")
        assert abs(cytd - round((last / base(lambda d: d.year < as_of.year) - 1) * 100, 4)) < Decimal("0.0002")
        win = [v for d, v in s if d >= as_of - timedelta(364)]
        assert (mn, mx) == (min(win), max(win))
        assert 0 <= pos <= 100 and mn <= last <= mx
        # волатильность: stddev выборки дневных % изменений за (as_of-30, as_of]
        vals = [v for _, v in s]
        pct = [(float(b) / float(a) - 1) * 100 for a, b in zip(vals, vals[1:])]
        ds = [d for d, _ in s][1:]
        w = [p for d, p in zip(ds, pct) if d > as_of - timedelta(30)]
        assert abs(float(vol) - statistics.stdev(w)) < 0.001


# ---------- 3. идемпотентность ----------
def test_rebuild_is_idempotent(cur):
    before = snapshot(cur)
    build(cur)
    build(cur)
    assert snapshot(cur) == before
    cur.execute("SELECT count(*) FROM mart.fx_daily")
    n = cur.fetchone()[0]
    build(cur)
    cur.execute("SELECT count(*) FROM mart.fx_daily")
    assert cur.fetchone()[0] == n


# ---------- 4. некорректные курсы исключаются, новый курс меняет витрину ----------
def test_bad_rates_excluded_and_new_rate_applied(cur):
    before = snapshot(cur)
    cur.execute("SELECT max(rate_date) FROM dds_fx.fact_rate")
    nxt = cur.fetchone()[0] + timedelta(days=1)
    cur.execute("INSERT INTO dds_fx.fact_rate (rate_date, currency_code, value) VALUES (%s, 'USD', 0)", (nxt,))
    build(cur)
    assert snapshot(cur) == before, "нулевой курс не должен менять витрину"
    cur.execute("UPDATE dds_fx.fact_rate SET value = 100 WHERE rate_date = %s AND currency_code = 'USD'", (nxt,))
    build(cur)
    cur.execute("SELECT as_of_date, last_rate_rub FROM mart.fx_scorecard WHERE currency_code = 'USD'")
    assert cur.fetchone() == (nxt, Decimal("100"))
