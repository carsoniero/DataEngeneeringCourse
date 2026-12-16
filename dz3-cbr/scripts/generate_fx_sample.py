#!/usr/bin/env python3
"""Детерминированная выборка курсов (имитация DDS курсов ЦБ): data/sample/*.csv
Все календарные дни, случайное блуждание, seed=42. СИНТЕТИКА: реальные курсы - scripts/fetch_cbr_rates.py
(в реальных данных на выходные бывают пропуски; витрины это учитывают)."""
import csv, random
from datetime import date, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "sample"
# code, cbr_id, name, nominal, start value (руб. за nominal), дневная волатильность
CUR = [("USD", "R01235", "Доллар США", 1, 90.0, 0.006),
       ("EUR", "R01239", "Евро", 1, 98.0, 0.006),
       ("CNY", "R01375", "Китайский юань", 1, 12.5, 0.005),
       ("JPY", "R01820", "Японская иена", 100, 62.0, 0.007),
       ("KZT", "R01335", "Казахстанский тенге", 100, 19.5, 0.004)]
START, END = date(2024, 1, 1), date(2026, 12, 12)

def main():
    rnd = random.Random(42)
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "dim_currency.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["currency_code", "cbr_id", "currency_name", "nominal"])
        w.writerows([c[:4] for c in CUR])
    n = 0
    with open(OUT / "fact_rate.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["rate_date", "currency_code", "value"])
        for code, _, _, _, v0, vol in CUR:
            v, d = v0, START
            while d <= END:
                v = max(0.5, v * (1 + rnd.gauss(0.0002, vol)))
                w.writerow([d.isoformat(), code, f"{v:.4f}"]); n += 1
                d += timedelta(days=1)
    print(f"rates={n} -> {OUT}")

if __name__ == "__main__":
    main()
